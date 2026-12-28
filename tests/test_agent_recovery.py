"""Offline evidence, ownership, revalidation and workflow wiring for #1543."""

from datetime import datetime
import importlib.util
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from scripts import agent_incidents as alerts
from scripts import agent_recovery as recovery
from test_agent_incidents import NOW, OLD, evidence
from test_agent_signatures import MEMBER, logs_for

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("recovery_runner", ROOT / ".github/codex/runner.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
REPO = alerts.REPO
TARGET = ("watchdog", 103)


def event():
    return {"action": "completed", "repository": {"full_name": REPO},
            "workflow_run": {"path": ".github/workflows/watchdog.yml", "status": "completed",
                             "head_branch": "main", "head_repository": {"full_name": REPO},
                             "run_attempt": 1, "conclusion": "failure", "event": "workflow_run", "id": 103}}


@pytest.fixture
def incident(evidence, monkeypatch):
    issues, history, runs, writes = evidence
    for name, values in runs.items():
        values[0].update(conclusion="failure", head_repository={"full_name": REPO})
        if name != "daily_ingest":
            values[0]["event"] = "workflow_run"
    pages = alerts.pages
    def read(repo, path):
        if path.startswith("pulls") or "blocked_by" in path:
            return []
        return pages(repo, path)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(recovery, "datetime", Clock)
    monkeypatch.setattr(recovery, "pages", read)
    monkeypatch.setattr(runner, "pages", read)
    logs = logs_for((MEMBER, 19), ("fre_posicao_acionaria_classe_acao", 1), ("fre_mercado_estrangeiro", 1))
    monkeypatch.setattr(recovery, "logs_for", lambda name, run: logs[name])
    return issues, history, runs, writes


@pytest.mark.parametrize("change", [
    {"head_repository": {"full_name": "other/fork"}}, {"head_branch": "topic"},
    {"status": "queued"}, {"conclusion": "cancelled"}, {"event": "workflow_dispatch"},
    {"path": ".github/workflows/fake.yml"}, {"run_attempt": 2},
])
def test_reject_untrusted_or_replayed_trigger(change):
    raw = event()
    assert recovery.event_target("workflow_run", raw) == TARGET
    raw["workflow_run"].update(change)
    assert recovery.event_target("workflow_run", raw) is None


def test_only_owner_may_request_replay_of_a_discussed_report(incident):
    issues, history, *_ = incident
    comment = dict(id=444, body="/builder-retry", event="commented", user={"login": recovery.OWNER},
                   author_association="OWNER", created_at=OLD, updated_at=OLD)
    raw = dict(action="created", repository={"full_name": REPO}, issue=issues[0], comment=comment)
    history[1].append(comment)
    issues[0]["comments"] = 1
    assert recovery.inspect(TARGET)[1] is None
    assert recovery.inspect(("owner", 1))[1] is None  # A stale command cannot start a new cycle.
    comment["created_at"] = comment["updated_at"] = issues[0]["updated_at"] = "2026-12-28T11:30:00Z"
    assert recovery.event_target("issue_comment", raw) == ("owner", 1)
    assert recovery.inspect(("owner", 1))[0] == "p1-reader"
    assert not recovery.inspect(("owner", 2))[1]
    raw["comment"] = dict(comment, author_association="NONE")
    assert not recovery.event_target("issue_comment", raw)
    raw["comment"] = dict(comment, body="/builder-retry\nrun anything")
    assert not recovery.event_target("issue_comment", raw)


@pytest.mark.parametrize("key", ["health", "watchdog", "daily_ingest"])
@pytest.mark.parametrize("change", [
    {"event": "workflow_dispatch"}, {"conclusion": "success"}, {"run_attempt": 2},
    {"status": "in_progress"}, {"head_repository": {"full_name": "other/fork"}},
])
def test_any_new_or_untrusted_outcome_vetoes(incident, key, change):
    incident[2][key][0].update(change)
    assert recovery.inspect(TARGET)[1] is None


def test_ordinary_closure_stays_schedule_only_and_outdated_events_do_nothing(incident):
    assert not alerts.cycle(NOW)
    assert not recovery.inspect(("watchdog", 1))[1]
    assert recovery.inspect(("health", 102))[0] == "p1-reader"
    assert recovery.inspect(("fallback", 300))[0] == "p1-reader"
    incident[0][1]["body"] += " unrelated"
    assert not recovery.inspect(TARGET)[1]


def test_two_reports_only_one_claim_no_log_or_comment_passthrough(incident, monkeypatch, tmp_path):
    issues, history, runs, writes = incident
    monkeypatch.chdir(tmp_path)
    prompt = Path(".github/codex/repair.md")
    prompt.parent.mkdir(parents=True)
    prompt.write_text("trusted")
    Path("event").write_text(json.dumps(event()))
    for k, v in {"GITHUB_REPOSITORY": REPO, "GITHUB_REPOSITORY_OWNER": recovery.OWNER,
                 "GITHUB_EVENT_NAME": "workflow_run", "GITHUB_EVENT_PATH": "event",
                 "GITHUB_OUTPUT": "out", "GITHUB_STEP_SUMMARY": "summary",
                 "GITHUB_RUN_ID": "44", "GITHUB_RUN_ATTEMPT": "1"}.items():
        monkeypatch.setenv(k, v)
    def api(repo, path, method="GET", data=None):
        if method == "GET":
            assert path.startswith("labels/") or path == "issues/1"
            return issues[0]
        writes.append(path)
        if path == "issues/1/assignees":
            issues[0]["assignees"] = [{"login": recovery.OWNER}]
        elif path == "issues/1/comments":
            history[1].append(dict(id=111, event="commented", body=data["body"], user={"login": alerts.BOT},
                                   created_at=OLD, updated_at=OLD))
            issues[0]["comments"] = 1
        elif path == "issues/1/labels":
            issues[0]["labels"] = [{"name": name} for name in data["labels"]]
        else:
            pytest.fail(path)
    monkeypatch.setattr(runner, "gh", api)
    monkeypatch.setattr(runner, "run", lambda *args: "base")
    monkeypatch.setattr(runner, "queue", lambda *a, **kw: pytest.fail("unrelated queue"))
    runner.prepare()
    out = dict(line.split("=", 1) for line in Path("out").read_text().splitlines())
    assert out["run"] == "true" and out["mode"] == "repair" and out["number"] == "1"
    assert writes == ["issues/1/assignees", "issues/1/comments", "issues/1/labels"]
    text = Path("prompt.md").read_text()
    assert "00000000000001" not in text and "POSTGRES_URL" not in text
    issue = json.loads(Path("context.json").read_text())["issue"]
    assert issue["related"] == 2 and '"count": 19' in issue["body"]
    runner.prepare()
    assert len(writes) == 3
    def check():
        return runner.recheck_incident(REPO, 1, out["branch"], out["incident"])
    assert check()["related"] == 2
    assert not runner.recheck_incident(REPO, 1, out["branch"], "wrong")
    runs["health"][0]["conclusion"] = "success"
    assert not check()
    runs["health"][0]["conclusion"] = "failure"
    issues[1]["labels"].append({"name": "ready-for-human"})
    assert not check()


@pytest.mark.parametrize("labels,changed", [
    ([["agent:builder"]], []), ([["agent:other"]] * 3, []),
    ([[]], [{"filename": "src/pipeline/ingest_fre_governance.py"}]),
    ([[]], [{"filename": "renamed.py", "previous_filename": "src/pipeline/ingest_fre_governance.py"}]),
])
def test_no_parallel_or_overlapping_repair(labels, changed, monkeypatch):
    pulls = [dict(number=i, labels=[{"name": x} for x in row]) for i, row in enumerate(labels)]
    monkeypatch.setattr(recovery, "pages", lambda repo, path: pulls if path == "pulls?state=open" else changed)
    assert not recovery.work_available("src/pipeline/ingest_fre_governance.py")


def test_only_complete_jobs_with_the_expected_failed_step(monkeypatch):
    data = {"total_count": 1, "jobs": [{"run_id": 101, "id": 201, "run_attempt": 1,
             "conclusion": "failure", "steps": [{"name": "Run daily update", "conclusion": "failure"}]}]}
    monkeypatch.setattr(recovery, "gh", lambda *args: data)
    calls = []
    def read(job_id):
        calls.append(job_id)
        return "job evidence"
    monkeypatch.setattr(recovery, "_job_log", read)
    assert recovery.logs_for("daily_ingest", {"id": 101}) == "job evidence"
    assert not recovery.logs_for("health", {"id": 101})
    data["total_count"] += 1
    assert not recovery.logs_for("daily_ingest", {"id": 101})
    assert calls == [201]


@pytest.fixture
def signed_log(monkeypatch):
    calls = []
    def open_url(request, timeout):
        calls.append((request.full_url, request.get_header("Authorization")))
        if len(calls) == 1:
            raise recovery.HTTPError(request.full_url, 302, "Found", {"Location": client.url}, BytesIO())
        assert len(calls) == 2
        return client.response
    client = SimpleNamespace()
    client.open = open_url
    client.url = "https://logs.blob.core.windows.net/job?signed"
    client.response = BytesIO(b"0123456789abc")
    client.response.status = 200
    client.response.headers = {}
    client.calls = calls
    monkeypatch.setenv("GH_TOKEN", "sample")
    monkeypatch.setattr(recovery, "build_opener", lambda handler: client)
    return client


@pytest.mark.parametrize("limit, expected", [(10, None), (13, "0123456789abc")])
def test_log_uses_one_unprivileged_bounded_download(signed_log, monkeypatch, limit, expected):
    monkeypatch.setattr(recovery, "MAX_LOG_BYTES", limit)
    reads = []
    read = signed_log.response.read
    signed_log.response.read = lambda n: reads.append(n) or read(n)
    assert recovery._job_log(201) == expected
    assert signed_log.calls == [(f"https://api.github.com/repos/{REPO}/actions/jobs/201/logs", "Bearer sample"),
                                (signed_log.url, None)]
    assert reads == [limit + 1]
    assert recovery._NoRedirect().redirect_request() is None


@pytest.mark.parametrize("declared, accepted", [("13", True), ("14", False), ("12", False), ("?", False)])
def test_reject_inconsistent_job_log_length(signed_log, declared, accepted):
    signed_log.response.headers["Content-Length"] = declared
    assert bool(recovery._job_log(201)) is accepted


@pytest.mark.parametrize("url", ["http://logs.blob.core.windows.net/job", "https://unexpected.invalid/job",
                                  "https://abc.blob.core.windows.net.invalid", "https://a@b.blob.core.windows.net",
                                  "https://xyz.actions.githubusercontent.com:8443/job", ""])
def test_untrusted_redirect_never_requested(signed_log, url):
    signed_log.url = url
    assert recovery._job_log(201) is None
    assert len(signed_log.calls) == 1


def test_failed_download_abstains_without_logging_signed_url(incident, monkeypatch, capsys):
    def fail(*args):
        raise recovery.HTTPError("signed_private_url", 403, "Forbidden", {}, BytesIO())
    monkeypatch.setattr(recovery, "logs_for", fail)
    assert recovery.inspect(TARGET) == ("job evidence unavailable", None)
    assert "signed_private_url" not in str(capsys.readouterr())


def test_workflow_only_uses_main_and_never_uses_upstream_artifacts():
    y = yaml.safe_load((ROOT / ".github/workflows/codex.yml").read_text())
    assert y[True]["workflow_run"]["branches"] == ["main"]
    # Workflow-level serialization must not let a skipped event evict a manual request.
    assert y["concurrency"] == {"group": "codex-issue-worker", "queue": "max", "cancel-in-progress": False}
    prepare = y["jobs"]["prepare"]
    assert "vars.CODEX_BUILDER_ENABLED" in prepare["if"]
    assert prepare["permissions"]["actions"] == "read"
    assert prepare["steps"][0]["with"]["ref"] == "${{ github.event.repository.default_branch }}"
    assert "download-artifact" not in str(prepare)
    assert "INCIDENT" in y["jobs"]["publish"]["steps"][-1]["env"]


def test_verified_aggregate_ticket_can_publish_one_guarded_draft(monkeypatch, incident, tmp_path):
    """Exercise the actual publication path without inventing a user-authored title."""
    ticket = recovery.inspect(TARGET)[1]
    issue = ticket["issue"]
    assert "title" not in issue
    monkeypatch.chdir(tmp_path)
    result = Path("result")
    result.mkdir()
    (result / "changes.patch").write_text("offline fixture")
    (result / "response.md").write_text("untrusted model response")
    for key, value in dict(GITHUB_REPOSITORY=REPO, GITHUB_REPOSITORY_OWNER=recovery.OWNER, ISSUE_NUMBER="1", MODE="repair", BRANCH="codex/test",
                           MODEL_RESULT="success", BASE_SHA="base", DEFAULT_BRANCH="main",
                           GITHUB_RUN_ID="41", INCIDENT=ticket["digest"]).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(runner, "owns", lambda *args: True)
    monkeypatch.setattr(runner, "recheck_incident", lambda *args: issue)
    monkeypatch.setattr(runner, "pages", lambda *args: [])
    calls = []
    def github(repo, path, method="GET", data=None):
        if method == "POST":
            calls.append((path, data))
        if path == "pulls":
            return {"number": 77, "html_url": "https://example.org/pr"}
        return incident[0][0]
    monkeypatch.setattr(runner, "gh", github)
    def git(*args):
        if "--name-only" in args:
            paths = ["tests/test_diagnostic.py", "docs/planning/changelog.d/entry.md"]
            if "--diff-filter=A" not in args:
                paths.append("src/pipeline/ingest_fre_governance.py")
            return "\0".join(paths) + "\0"
        if "show" in args:
            return "def test_example(): assert outcome == 1"
        return ""
    monkeypatch.setattr(runner, "run", git)
    runner.publish()
    (pr,) = [data for path, data in calls if path == "pulls"]
    assert pr["title"] == "Builder repair for issue #1"
    assert pr["draft"] and "Refs #1" in pr["body"] and "#2" in pr["body"]
    assert "Closes" not in pr["body"] and "untrusted" not in pr["body"]
    assert ("issues/77/labels", {"labels": ["agent:builder", "bug", "P1-next"]}) in calls
    assert ("actions/workflows/test.yml/dispatches", {"ref": "codex/test"}) in calls


def test_immediate_followups_can_share_the_ingest_completion_second(incident):
    runs = incident[2]
    for key in ("watchdog", "health"):
        runs[key][0]["created_at"] = runs["daily_ingest"][0]["updated_at"]
    assert recovery.inspect(TARGET)[0] == "p1-reader"
    runs["watchdog"][0]["created_at"] = "2026-12-28T05:59:59Z"
    assert not recovery.inspect(TARGET)[1]
    runs["watchdog"][0].update(created_at=runs["daily_ingest"][0]["updated_at"], event="schedule")
    assert not recovery.inspect(TARGET)[1]


@pytest.mark.parametrize("who,posted,competing,cleanup", [
    (alerts.BOT, False, False, True), ("human", False, False, False),
    (alerts.BOT, True, False, False), (alerts.BOT, False, True, False),
])
def test_reconcile_ambiguous_claim_without_touching_another_user(monkeypatch, who, posted, competing, cleanup):
    assignment = {"event": "assigned", "actor": {"login": who}, "assignee": {"login": recovery.OWNER}}
    comments = []
    if posted:
        comments.append({"user": {"login": alerts.BOT}, "body": "our claim"})
    if competing:
        comments.append({"user": {"login": "other"}, "body": "Claimed by: another"})
    actions = []
    def api(repo, path, method="GET", data=None):
        if path.endswith("/comments"):
            raise RuntimeError("lost response")
        if method == "DELETE":
            actions.append("unassigned")
        return {"assignees": [{"login": recovery.OWNER}], "comments": len(comments)}
    monkeypatch.setattr(runner, "gh", api)
    monkeypatch.setattr(runner, "pages", lambda repo, path:
                        [assignment, *comments] if path.endswith("/timeline") else comments)
    if posted:
        runner.claim_incident(REPO, 1, "our claim")
    else:
        with pytest.raises(RuntimeError, match="confirm"):
            runner.claim_incident(REPO, 1, "our claim")
    assert bool(actions) == cleanup


def test_only_a_complete_machine_assignment_rollback_allows_a_fresh_attempt(incident):
    issue, history = incident[0][0], incident[1][1]
    first = dict(event="assigned", actor={"login": alerts.BOT},
                 assignee={"login": recovery.OWNER}, created_at=OLD)
    history.append(first)
    assert not alerts.unattended(issue)
    history.append(dict(first, event="unassigned"))
    assert alerts.unattended(issue)
    history[-1]["actor"] = {"login": recovery.OWNER}
    assert not alerts.unattended(issue)

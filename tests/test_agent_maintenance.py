"""Maintenance selects bounded repairs and never promotes an incident or feature."""
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest
import yaml

from scripts import agent_queue as q

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("maintenance_runner", ROOT / ".github/codex/runner.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
CODE = "src/parsers/streaming.py"
TEST = "tests/test_new_reader.py"
LOG = "docs/planning/changelog.d/2026-12-28_codex-repair.md"


def repair(number=1, priority="P1-next", **overrides):
    return {"title": "Fix dropped rows", "number": number, "author_association": "OWNER",
            "body": f"Edit `{CODE}`.\n## Done\nRetain the complete line and add a test.",
            "created_at": "2026-12-01", "state": "open",
            "labels": [{"name": v} for v in ("bug", "ready-for-agent", priority)], **overrides}


def test_paths_do_not_treat_source_urls_ratios_and_plain_prose_as_code():
    row = repair(body="https://example.org/src/parsers/not_code.py and 30/90-day and WAL/temporary")
    assert q.issue_paths(row) == []
    row = repair(body=f"[reader](https://github.com/PedroDnT/SILO-BZ/blob/main/{CODE}#L1)")
    assert q.issue_paths(row) == [CODE]
    assert q.skip_reason(row, changed=[CODE]) == "files overlap an open PR"


@pytest.mark.parametrize("changes", [
    {"priority": "P2-later"}, {"assignees": [{"login": "owner"}]},
    {"labels": [{"name": name} for name in ("ready-for-agent", "P1-next")]},
    {"author_association": "NONE"}, {"body": CODE}, {"body": f"{CODE}\n## Done\n "},
    {"body": f"{CODE}\n## Done\n\n## Risks\nAnything"},
    {"body": f"{CODE}, .github/workflows/test.yml\n## Done\nTest"},
    {"body": f"{CODE}, src/store/schema.sql\n## Done\nTest"},
    {"body": "src/parsers/missing.py\n## Done\nRegression"},
    {"body": "src/parsers/*.py\n## Done\nRegression"},
    {"body": "src/parsers/../store/pg_client.py\n## Done\nRegression"},
])
def test_repair_rejects_unbounded_or_untrusted_changes(changes):
    assert q.skip_reason(repair(**changes), repair=True)


def test_repairs_prioritize_critical_and_preserve_dependency_and_pr_locks(monkeypatch):
    rows = [repair(1), repair(3, "P0-critical"), repair(2), repair(4), repair(5, "P2-later")]
    def pages(repo, path):
        if path.startswith("issues?"):
            return rows
        if path == "issues/2/dependencies/blocked_by":
            return [{"number": 9, "state": "open"}]
        if path == "issues/4/timeline":
            return [{"source": {"issue": {"state": "open", "pull_request": {"url": "open"}}}}]
        return []
    monkeypatch.setattr(q, "pages", pages)
    selected = q.queue("repo", repair=True)
    assert [i["number"] for i in selected["eligible"]] == [3, 1]
    assert [i["number"] for i in selected["skipped"]] == [2, 4, 5]
    assert q.skip_reason(repair(), changed=[CODE], repair=True)
    assert q.skip_reason(repair(), builder=True)
    monkeypatch.setattr(q, "pages", lambda *a: [{"labels": [{"name": "agent:builder"}]}])
    assert not q.queue("repo", repair=True)["eligible"]


def test_schedule_cannot_fall_through_to_expansion_or_claim_an_empty_queue(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "event").write_text(json.dumps({"inputs": {"scope": "expansion"}}))
    for key, value in {"GITHUB_REPOSITORY": "repo", "GITHUB_EVENT_NAME": "schedule",
                       "GITHUB_EVENT_PATH": "event", "GITHUB_OUTPUT": "out",
                       "GITHUB_STEP_SUMMARY": "summary"}.items():
        monkeypatch.setenv(key, value)
    scopes = []
    def fake_queue(repo, **options):
        scopes.append(options)
        return {"eligible": [], "skipped": []}
    def fake_gh(repo, endpoint):
        assert endpoint == "labels/agent:builder"
    monkeypatch.setattr(runner, "queue", fake_queue)
    monkeypatch.setattr(runner, "gh", fake_gh)
    runner.prepare()
    assert scopes == [{"repair": True}]
    assert (tmp_path / "out").read_text().splitlines() == ["run=false", "mode=repair"]
    assert not (tmp_path / "prompt.md").exists()


def test_publisher_enforces_real_git_diff_including_test_and_changelog(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    def git(*args):
        subprocess.run(["git", *args], check=True, capture_output=True)
    git("init")
    def stage(name, text="x"):
        file = Path(name)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        git("add", name)
    stage(CODE)
    git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-m", "base")
    stage(CODE, "fixed")
    stage(LOG)
    with pytest.raises(RuntimeError):
        runner.validate_repair(repair(), [CODE, LOG])
    stage(TEST, "   ")
    with pytest.raises(RuntimeError, match="empty"):
        runner.validate_repair(repair(), [CODE, LOG, TEST])
    stage(TEST, "def test_reader(): assert read() == 2")
    runner.validate_patch()
    runner.validate_repair(repair(), [CODE, LOG, TEST])
    for extra in ("src/parsers/other.py", "src/store/schema.sql", "scripts/deploy.py", ".github/x"):
        with pytest.raises(RuntimeError):
            runner.validate_repair(repair(), [CODE, LOG, TEST, extra])


def test_maintenance_is_a_separate_serialized_workflow_without_model_or_database():
    raw = (ROOT / ".github/workflows/maintenance.yml").read_text()
    spec = yaml.safe_load(raw)
    assert spec[True] == {"schedule": [{"cron": "15 13,20 * * *"}], "workflow_dispatch": {}}
    job = spec["jobs"]["reconcile"]
    assert "refs/heads/main" in job["if"] and "PedroDnT/SILO-BZ" in job["if"]
    assert job["permissions"] == {"issues": "write", "contents": "read",
                                  "pull-requests": "read", "actions": "read"}
    assert spec["concurrency"]["cancel-in-progress"] is False
    assert job["steps"][1]["env"]["APPLY"] == "${{ github.event_name == 'schedule' }}"
    assert "secrets." not in raw and "codex-action" not in raw
    assert "--repair --summary" in raw
    for step in job["steps"]:
        if "run" in step:
            subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
    model = yaml.safe_load((ROOT / ".github/workflows/codex.yml").read_text())
    assert model[True]["workflow_dispatch"]["inputs"]["scope"]["default"] == "repair"
    assert model[True]["schedule"] == [{"cron": "0 13 * * 3"}]
    assert "network_access = false" in str(model["jobs"]["model"])
    for step in model["jobs"]["model"]["steps"]:
        if step.get("name") == "Collect Builder patch":
            assert step["if"] == "needs.prepare.outputs.mode != 'respond'"

def test_no_patch_waits_for_maintainer_evidence_and_ignores_forged_marker():
    marker = dict(event="commented", user={"login": "github-actions[bot]"},
                  created_at="2026-12-01", body=q.WAIT_MARKER + " pending")
    reply = dict(event="commented", author_association="OWNER", created_at="2026-12-02",
                 body="Added a minimal synthetic reproduction")
    assert not q.waiting_for_evidence([dict(marker, user={"login": "other"})])
    assert q.waiting_for_evidence([marker])
    assert q.waiting_for_evidence([marker, dict(reply, author_association="NONE")])
    assert not q.waiting_for_evidence([marker, reply])


@pytest.mark.parametrize("output,notice", [
    ("10,10,0,0,0,0,0,0", ""),
    ("10,9,0,1,0,0,0,0", "Review revision chronology"),
    ("10,0,0,0,0,0,0,0", "No compared pairs"),
    ("invalid-private-record", "unknown"),
    (None, "unknown"),
])
def test_scheduled_audit_only_emits_aggregate_counts(tmp_path, output, notice):
    health = yaml.safe_load((ROOT / ".github/workflows/health.yml").read_text())
    step = next(s for s in health["jobs"]["health"]["steps"] if s.get("name") == "Weekly revision audit")
    assert "github.event_name == 'schedule'" in step["if"]
    assert "SET default_transaction_read_only = on" in step["run"]
    assert "SET statement_timeout = '20s'" in step["run"]
    script = 'date() { echo 1; }\npsql() { ' + (f'echo {output}' if output else 'return 1') + '; }\n'
    summary = tmp_path / "summary"
    result = subprocess.run(["bash", "-c", script + step["run"]], capture_output=True, check=True,
                            env={"POSTGRES_URL": "fake", "GITHUB_STEP_SUMMARY": str(summary)}, text=True)
    assert notice in result.stdout and ("::warning::" in result.stdout) == bool(notice)
    assert "invalid-private-record" not in summary.read_text() + result.stdout


@pytest.mark.parametrize("case,ok", [
    ("import os\nfrom reader import value\ndef test_value(): assert 'PATCH_PATH' not in os.environ and value == 2", True),
    ("", False),
    ("# a test in name only", False),
    ("def test_always(): assert True", False),
    ("import pytest\ndef test_skip(): pytest.skip()", False),
    ("from reader import value\ndef test_unfixed(): assert value == 3", False),
    ("from reader import value\nif value == 1:\n def test_old(): assert False\n"
     "else:\n def test_unrelated(): assert True", False),
])
def test_verification_requires_the_same_failing_regression_to_pass(tmp_path, case, ok):
    workflow = yaml.safe_load((ROOT / ".github/workflows/codex.yml").read_text())
    model = workflow["jobs"]["verify"]
    step = next(s for s in model["steps"] if s.get("name") == "Verify the repair against its unmodified base")
    assert step["if"] == "needs.prepare.outputs.mode == 'repair'"
    assert "verify_repair.py" not in str(workflow["jobs"]["publish"])
    repo = tmp_path / "fixture"
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo)
    git("init")
    verifier = Path(".github/codex/verify_repair.py")
    (repo / verifier).parent.mkdir(parents=True)
    (repo / verifier).write_bytes((ROOT / verifier).read_bytes())
    (repo / "reader.py").write_text("value = 1\n")
    git("add", ".")
    git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-m", "initial")
    (repo / "reader.py").write_text("value = 2\n")
    (repo / "tests").mkdir()
    (repo / TEST).write_text(case)
    git("add", "--intent-to-add", "--", ".")
    patch = tmp_path / "out.patch"
    patch.write_bytes(git("diff", "--binary", "HEAD"))
    import os
    result = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], cwd=repo,
                            env={**os.environ, "BASE_SHA": git("rev-parse", "HEAD").decode().strip(),
                                 "PATCH_PATH": str(patch)}, text=True, capture_output=True)
    assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
    assert git("worktree", "list", "--porcelain").count(b"worktree ") == 1


@pytest.mark.parametrize("planned,created", [
    ("new_reports/monthly.sql", "new_reports/monthly.sql"),
    ("new_readers/parser", "new_readers/parser/source.py"),
    ("new_data/*.csv", "new_data/rows.csv"),
    ("FUTURE.md", "FUTURE.md"),
])
def test_overlap_with_unmerged_new_paths_even_when_an_existing_reader_is_named(planned, created):
    row = repair(body=f"Change {CODE} and {planned}.\n## Done\nRead all rows")
    assert q.skip_reason(row, changed=[created], repair=True) == "files overlap an open PR"
    assert q.skip_reason(row, changed=[created]) == "files overlap an open PR"
    external = repair(body=f"Change {CODE}, see https://example.org/{planned}.\n## Done\nRead all rows")
    assert q.skip_reason(external, changed=[created], repair=True) is None


@pytest.mark.parametrize("workflow,producer,consumer", [
    ("codex_review", "model", "publish"), ("codex", "prepare", "model"),
    ("codex", "model", "publish"), ("codex", "model", "verify"),
])
def test_retries_consume_only_the_exact_producer_artifact(workflow, producer, consumer):
    jobs = yaml.safe_load((ROOT / f".github/workflows/{workflow}.yml").read_text())["jobs"]
    upload = next(s for s in jobs[producer]["steps"] if "upload-artifact@" in s.get("uses", ""))
    download = next(s for s in jobs[consumer]["steps"] if "download-artifact@" in s.get("uses", ""))
    name = upload["with"]["name"]
    assert name.endswith("-${{ github.run_attempt }}")
    assert jobs[producer]["outputs"]["artifact"] == name
    assert download["with"]["name"] == "${{ needs." + producer + ".outputs.artifact }}"


@pytest.mark.parametrize("head,ok", [("reviewed", True), ("changed", False), ("", False)])
def test_review_checks_current_revision_before_commenting(tmp_path, head, ok):
    jobs = yaml.safe_load((ROOT / ".github/workflows/codex_review.yml").read_text())["jobs"]
    assert jobs["model"]["outputs"]["head"] == "${{ steps.pr.outputs.head }}"
    step = jobs["publish"]["steps"][-1]
    assert step["env"]["REVIEWED_HEAD"] == "${{ needs.model.outputs.head }}"
    (tmp_path / "result").mkdir()
    (tmp_path / "result/review.md").write_text("Verdict: OK")
    stub = 'gh() { if [ "$2" = "-X" ]; then touch sent; else echo "$CURRENT"; fi; }\n'
    result = subprocess.run(["bash", "-eo", "pipefail", "-c", stub + step["run"]],
                            cwd=tmp_path, capture_output=True, text=True,
                            env={"MODEL_RESULT": "success", "REVIEWED_HEAD": "reviewed", "CURRENT": head})
    assert (result.returncode == 0) == (tmp_path / "sent").exists() == ok
    if ok:
        assert "Revision: reviewed" in (tmp_path / "comment.md").read_text()


def test_untrusted_verification_cannot_replace_the_published_patch():
    jobs = yaml.safe_load((ROOT / ".github/workflows/codex.yml").read_text())["jobs"]
    verify, publish = jobs["verify"], jobs["publish"]
    assert verify["permissions"] == {"contents": "read"}
    assert verify["steps"][0]["with"]["persist-credentials"] is False
    assert "GH_TOKEN" not in str(verify) and "upload-artifact@" not in str(verify)
    assert "verify" in publish["needs"]
    assert "needs.verify.result == 'success'" in publish["steps"][-1]["env"]["MODEL_RESULT"]
    assert "needs.verify.result == 'success'" in publish["steps"][-2]["if"]
    assert "pytest" not in str(publish)
    steps = [s["run"] for s in verify["steps"] if "run" in s]
    for script in steps:
        subprocess.run(["bash", "-n"], input=script, check=True, text=True)
    assert 'git apply --index "$patch"' in steps[-3]
    assert "verify_repair.py" in steps[-2]
    assert "pytest tests/" in steps[-1]


@pytest.mark.parametrize("job", ["model", "verify"])
def test_builder_has_ci_test_tools_before_running_any_proposal(job):
    workflows = ROOT / ".github/workflows"
    ci = yaml.safe_load((workflows / "test.yml").read_text())["jobs"]["pytest"]["steps"]
    steps = yaml.safe_load((workflows / "codex.yml").read_text())["jobs"][job]["steps"]
    names = ["Install PDF tools", "Set up Node.js 22", "Install dependencies", "Verify test tools are available"]
    boundary = next(i for i, s in enumerate(steps) if "openai/codex-action@" in s.get("uses", "")
                    or "git apply --index" in s.get("run", ""))
    for name in names:
        reference = next(s for s in ci if s.get("name") == name)
        matches = [s for s in steps[:boundary] if s.get("name") == name]
        assert matches == [dict(reference, **({"if": "needs.prepare.outputs.mode != 'respond'"} if job == "model" else {}))]

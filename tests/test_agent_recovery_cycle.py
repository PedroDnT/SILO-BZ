"""The same workflow can run analytics without collecting anything."""

import pytest

from scripts import agent_incidents as alerts, agent_recovery as recovery
from test_agent_incidents import NOW, evidence
from test_agent_recovery import TARGET, incident


@pytest.fixture
def dispatch(incident, monkeypatch):
    runs = incident[2]
    extra = {**runs["daily_ingest"][0], "id": 201, "event": "workflow_dispatch",
             "created_at": "2026-12-28T11:00:00Z", "updated_at": "2026-12-28T11:05:00Z",
             "conclusion": "success"}
    runs["daily_ingest"].insert(0, extra)
    job = dict(run_id=201, run_attempt=1, name="Ingest CVM data",
               steps=[{"name": name, "conclusion": "skipped"}
                      for name in ["Probe dados.cvm.gov.br", "Run daily update"]])
    data = {"total_count": 1, "jobs": [job]}
    original = alerts.gh
    def api(repo, endpoint):
        if endpoint == "actions/runs/201/jobs?per_page=100":
            return data
        return original(repo, endpoint)
    monkeypatch.setattr(alerts, "gh", api)
    return extra, job, data


def test_analytics_neither_recovers_nor_supplies_evidence(dispatch, incident):
    assert alerts.cycle(NOW) == {}
    ticket = recovery.inspect(TARGET)[1]
    assert ticket["issue"]["runs"] == {"daily_ingest": 101, "watchdog": 103, "health": 102}
    dispatch[0].update(status="in_progress", conclusion=None)
    assert recovery.inspect(TARGET)[1] == ticket
    incident[2]["health"][0]["conclusion"] = "success"
    assert recovery.inspect(TARGET)[1] is None


@pytest.mark.parametrize("change", ["probe", "actual", "pending", "missing", "duplicate", "wrong-job",
                                   "rerun", "fork", "cancelled", "failed", "incomplete", "queued"])
def test_actual_uncertain_or_incomplete_dispatch_still_vetoes(dispatch, change):
    run, job, data = dispatch
    if change == "probe":
        job["steps"][0]["conclusion"] = "success"
    if change in ("actual", "pending"):
        job["steps"][1]["conclusion"] = "success" if change == "actual" else None
    if change == "missing":
        job["steps"].pop()
    if change == "duplicate":
        job["steps"].append(job["steps"][-1])
    if change == "wrong-job":
        job["run_id"] += 1
    if change == "rerun":
        run["run_attempt"] += 1
    if change == "fork":
        run["head_repository"] = {"full_name": "other/fork"}
    if change in ("cancelled", "failed"):
        run["conclusion"] = "cancelled" if change == "cancelled" else "failure"
    if change == "incomplete":
        data["total_count"] += 1
    if change == "queued":
        run.update(status="queued", conclusion=None)
    assert recovery.inspect(TARGET)[1] is None


def authorize(incident):
    issues, history, *_ = incident
    stamp = "2026-12-28T11:30:00Z"
    cmd = dict(id=300, event="commented", body=recovery.REPLAY, user={"login": recovery.OWNER},
               author_association="OWNER", created_at=stamp, updated_at=stamp)
    history[1].append(cmd)
    issues[0].update(comments=1, updated_at=stamp)
    return cmd


def test_deferred_owner_request_survives_only_automatic_health_notices(incident):
    issues, history, runs, _ = incident
    authorize(incident)
    runs["watchdog"][0]["status"] = "in_progress"
    assert recovery.inspect(TARGET)[1] is None
    runs["watchdog"][0]["status"] = "completed"
    stamp = "2026-12-28T11:40:00Z"
    history[2].append(dict(id=301, event="commented", user={"login": alerts.BOT}, created_at=stamp,
                           updated_at=stamp, body="DB Health failed again: " + alerts.RUNS + "102"))
    issues[1].update(comments=1, updated_at=stamp)
    assert recovery.inspect(TARGET)[0] == "p1-reader"
    history[2][-1]["user"] = {"login": "human"}
    assert recovery.inspect(TARGET)[1] is None


@pytest.mark.parametrize("change", ["old", "edited", "wrong", "later", "claim", "closed", "body", "health_edit"])
def test_owner_request_does_not_grant_standing_permission(incident, change):
    issues, history, *_ = incident
    cmd = authorize(incident)
    if change == "old":
        cmd["created_at"] = cmd["updated_at"] = issues[0]["updated_at"] = "2026-12-27T12:00:00Z"
    if change == "edited":
        cmd["created_at"] = "2026-12-28T11:29:00Z"
    if change == "wrong":
        cmd["user"] = {"login": "third-party"}
    if change in ("later", "health_edit"):
        issues[int(change == "health_edit")]["updated_at"] = "2026-12-28T11:31:00Z"
    if change == "claim":
        history[1].insert(0, {**cmd, "body": "Claimed by: another", "id": 299})
        issues[0]["comments"] += 1
    if change == "closed":
        issues[0]["state"] = "closed"
    if change == "body":
        cmd["body"] += " please"
    assert recovery.inspect(TARGET)[1] is None


def test_one_second_issue_timestamp_lag_needs_the_actual_comment_last(incident):
    issues, timeline, *_ = incident
    authorize(incident)
    issues[0]["updated_at"] = "2026-12-28T11:30:01Z"
    assert recovery.inspect(TARGET)[0] == "p1-reader"
    timeline[1].append(dict(event="unassigned", created_at=issues[0]["updated_at"]))
    assert not recovery._pending_request({"daily_ingest": (issues[0], timeline[1][:1], timeline[1]),
                       "health": (issues[1], [], [])}, incident[2]["daily_ingest"][0])


def test_new_health_reminder_cannot_hide_human_edit(incident):
    issues, history, *_ = incident
    authorize(incident)
    stamp = "2026-12-28T11:45:00Z"
    history[2].extend([
        dict(id=9, event="commented", user={"login": "human"}, body="stop",
             created_at="2026-12-28T11:00:00Z", updated_at="2026-12-28T11:39:00Z"),
        dict(id=10, event="commented", user={"login": alerts.BOT}, body="DB Health failed again: " + alerts.RUNS + "102",
             created_at=stamp, updated_at=stamp)])
    issues[1].update(comments=2, updated_at=stamp)
    assert recovery.inspect(TARGET)[1] is None
    assert recovery.inspect(("owner", 1))[1] is None

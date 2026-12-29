"""Replay the real notify-failure templates with synthetic GitHub evidence."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys

import pytest

from scripts import agent_incidents as monitor

NOW = datetime(2026, 12, 28, 13, tzinfo=UTC)
OLD = "2026-12-27T10:30:00Z"
BOT = {"login": monitor.BOT}


@pytest.fixture
def evidence(monkeypatch):
    issues, events, runs, writes = [], {1: [], 2: []}, {}, []
    for n, (name, hour) in enumerate([("daily_ingest", "06:00"), ("health", "10:30"),
                                      ("watchdog", "10:40")], 1):
        path = f".github/workflows/{name}.yml"
        start = f"2026-12-28T{hour}:00Z"
        runs[name] = [{"id": 100 + n, "path": path, "head_branch": "main", "run_attempt": 1,
                       "event": "schedule", "status": "completed", "conclusion": "success",
                       "created_at": start, "updated_at": start}]
        if name == "watchdog":
            continue
        source = (Path(__file__).resolve().parents[1] / path).read_text().split("notify-failure:")[-1]
        lines = source.split("body=$(printf ")[-1].splitlines()[1:3]
        body = "\n\n".join(line.split('"')[1] for line in lines).replace("$RUN_URL", monitor.RUNS + str(100 + n))
        issues.append(dict(number=n, title=source.split('title="')[1].split('"')[0], body=body,
                           state="open", user=BOT, assignees=[], labels=[], milestone=None,
                           locked=False, comments=0, created_at=OLD, updated_at=OLD))

    def fake_pages(repo, path):
        assert repo == monitor.REPO
        if path.startswith("issues?"):
            return issues
        return events[int(path.split("/")[1])]

    def fake_gh(repo, path, method="GET", data=None):
        assert repo == monitor.REPO
        if method == "GET":
            if path.startswith("actions/runs/"):
                rid = int(path.split("/")[2])
                return {"jobs": [{"run_id": rid, "id": 500 + rid, "conclusion": "failure",
                                  "steps": runs[{101: "daily_ingest", 102: "health", 103: "watchdog"}[rid]][0].get("steps", [])}]}
            assert "branch=main" in path
            return {"workflow_runs": runs[path.split("/")[2].split(".")[0]]}
        writes.append((path, method, data))

    monkeypatch.setattr(monitor, "pages", fake_pages)
    monkeypatch.setattr(monitor, "gh", fake_gh)
    return issues, events, runs, writes


def comment(body, user=BOT):
    return dict(event="commented", body=body, user=user, created_at=OLD, updated_at=OLD)


def test_both_unattended_trackers_recover_only_after_a_later_good_day(evidence):
    issues, events, runs, writes = evidence
    issues[1]["comments"] = 1
    events[2].append(comment("DB Health failed again: " + monitor.RUNS + "50"))
    assert monitor.plan(NOW) == [{"issue": i, "action": "close", "runs": [101, 102, 103]} for i in (1, 2)]
    issues[1]["updated_at"] = runs["daily_ingest"][0]["created_at"]
    assert [a["issue"] for a in monitor.plan(NOW)] == [1]
    assert monitor.plan(NOW + timedelta(days=1)) is None
    assert writes == []


@pytest.mark.parametrize("change", [
    {"user": {"login": "owner"}}, {"assignees": [BOT]}, {"labels": [{"name": "ready-for-human"}]},
    {"body": "edited"}, {"updated_at": "2026-12-27T10:32:00Z"}, {"locked": True}, {"pull_request": {"url": "pr"}}, {"comments": 1},
    {"title": "DB Health is failing too"}, {"state": "closed"},
])
def test_ambiguous_or_human_owned_trackers_are_untouched(evidence, change):
    issues = evidence[0]
    issues.pop()
    issues[0].update(change)
    assert not monitor.plan(NOW)


@pytest.mark.parametrize("event", [
    comment("decision", {"login": "owner"}), comment("unrecognised"), {"event": "cross-referenced"},
    {"event": "reopened", "created_at": OLD}, {"event": "assigned", "created_at": OLD},
])
def test_timeline_intervention_stops_automation(evidence, event):
    issues, events, *_ = evidence
    issues.pop()
    events[1].append(event)
    issues[0]["comments"] = int(event["event"] == "commented")
    assert not monitor.plan(NOW)


@pytest.mark.parametrize("change", [
    {"head_branch": "other"}, {"path": ".github/workflows/other.yml"}, {"run_attempt": 2},
    {"event": "workflow_dispatch"}, {"event": "pull_request"}, {"conclusion": "cancelled"},
    {"status": "in_progress"}, {"status": "queued"}, {"conclusion": "failure"},
    {"created_at": "2026-12-28T05:30:00Z"}, {"updated_at": "2026-12-28T17:00:00Z"},
])
def test_never_use_an_older_green_result(evidence, change):
    runs = evidence[2]
    runs["health"].append({**runs["health"][0], "id": 400, **change})
    if "created_at" in change:
        runs["health"].pop(0)
    assert not monitor.plan(NOW)


def test_watchdog_conflict_or_missing_evidence_prevents_closure(evidence):
    runs = evidence[2]
    runs["watchdog"][0]["conclusion"] = "failure"
    assert not monitor.plan(NOW)
    runs["watchdog"].clear()
    assert not monitor.plan(NOW)


def test_one_technical_handoff_for_both_signals_no_second_post(evidence):
    issues, events, runs, writes = evidence
    for workflow in runs.values():
        workflow[0]["conclusion"] = "failure"
    item, = monitor.plan(NOW)
    assert item["action"] == "triage" and item["issue"] == 1
    for n in (101, 102, 103):
        assert monitor.RUNS + str(n) in item["body"]
    assert "No recognized failed step" in item["body"]
    events[2].append(comment(item["body"].replace("Recovery failed.", "Other rendering.")))
    issues[1]["comments"] = 1
    assert not monitor.plan(NOW)
    for workflow in runs.values():
        workflow[0]["conclusion"] = "success"
    assert len(monitor.plan(NOW)) == 2
    assert not writes


def test_no_comment_on_stale_or_ambiguous_tracker(evidence):
    issues, _, runs, _ = evidence
    for workflow in runs.values():
        workflow[0]["conclusion"] = "failure"
    issues.append(issues[0].copy())
    assert not monitor.plan(NOW)
    issues.pop()
    for workflow in runs.values():
        workflow[0]["id"] += 1
    assert not monitor.plan(NOW)


def test_dry_run_apply_and_late_intervention(evidence, monkeypatch):
    writes = evidence[3]
    plan = monitor.plan(NOW)
    monkeypatch.setattr(monitor, "plan", lambda now: plan)
    monkeypatch.setattr(sys, "argv", ["agent_incidents"])
    monitor.main()
    assert not writes
    monkeypatch.setattr(sys, "argv", ["agent_incidents", "--apply"])
    monitor.main()
    assert writes == [(f"issues/{i}", "PATCH", {"state": "closed", "state_reason": "completed"})
                      for i in (1, 2)]
    writes.clear()
    calls = iter([plan, []])
    monkeypatch.setattr(monitor, "plan", lambda now: next(calls))
    with pytest.raises(RuntimeError, match="changed"):
        monitor.main()
    assert not writes


def test_technical_details_are_allowlisted_linked_and_skip_owner_handled_pairs(evidence):
    issues, _, runs, _ = evidence
    for name, step in zip(runs, ("Run daily update", "Health checks", "Run daily ingest (recovery)")):
        runs[name][0].update(conclusion="failure", steps=[
            {"name": step, "conclusion": "failure"}, {"name": "untrusted text", "conclusion": "failure"},
            {"name": "Apply schema + migrations", "conclusion": "success"}])
    body = monitor.plan(NOW)[0]["body"]
    assert "untrusted text" not in body and "Schema application" not in body
    for rid in (101, 102, 103):
        assert f"{monitor.RUNS}{rid}/job/{500 + rid}" in body
    for _, test in monitor.STEPS.values():
        assert (Path(__file__).resolve().parents[1] / f"tests/test_{test}.py").is_file()
    assert "test_run_daily_failures.py" in body and "test_health_workflow.py" in body
    issues[1]["assignees"] = [{"login": "owner"}]
    assert not monitor.plan(NOW)


def test_explicit_abstention_in_summary_when_runs_are_missing(evidence, monkeypatch, capsys):
    evidence[2]["watchdog"].clear()
    monkeypatch.setattr(sys, "argv", ["agent_incidents", "--apply"])
    monitor.main()
    assert "abstained" in capsys.readouterr().out
    assert not evidence[3]

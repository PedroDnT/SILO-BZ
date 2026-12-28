"""Reconcile unattended failure trackers after the daily fallback checks. Dry by default."""

import argparse
from datetime import UTC, datetime, timedelta, timezone
import hashlib
import json
import re
import subprocess

from scripts.agent_queue import gh, pages

REPO = "PedroDnT/SILO-BZ"
RUNS = f"https://github.com/{REPO}/actions/runs/"
BOT = "github-actions[bot]"
BRT = timezone(timedelta(hours=-3))
# Exact notify-failure bodies, with the one run URL replaced by $RUN_URL.
# Changing a template deliberately puts its old issues outside automatic handling.
TRACKERS = {
    "Daily ingest is failing": ("daily_ingest", "Scheduled daily ingest failed again",
                                "fcbe14d74c6c0e39671980e17c2b0f2caa56e97819c06853f8eed5bb1c63923a"),
    "DB Health is failing": ("health", "DB Health failed again",
                             "4b700b6faaeb51bbc5a871bbfce95010526d0a0b6f07fd4f512ed683df9d37f2"),
}
MARK = "<!-- silo-incident:triage -->"


def _non_ingest_dispatch(run):
    """A dashboard refresh uses daily_ingest.yml but explicitly skips collection."""
    if (run["event"] != "workflow_dispatch" or run["head_branch"] != "main"
            or run["path"] != ".github/workflows/daily_ingest.yml" or run["run_attempt"] != 1
            or (run.get("head_repository") or {}).get("full_name") != REPO
            or (run["status"], run["conclusion"]) not in {("in_progress", None), ("completed", "success")}):
        return False
    data = gh(REPO, f"actions/runs/{run['id']}/jobs?per_page=100")
    jobs = [j for j in data["jobs"] if j["name"] == "Ingest CVM data"]
    if data["total_count"] != len(data["jobs"]) or len(jobs) != 1:
        return False
    job, = jobs
    return (job["run_id"] == run["id"] and job["run_attempt"] == 1
            and all([step["conclusion"] for step in job["steps"] if step["name"] == name] == ["skipped"]
                    for name in ("Probe dados.cvm.gov.br", "Run daily update")))


def cycle(now, *, followups=False):
    """Keep closure scheduled-only. For diagnosis also accept automatic post-ingest checks."""
    runs = {}
    for name in ("daily_ingest", "health", "watchdog"):
        recent = gh(REPO, f"actions/workflows/{name}.yml/runs?branch=main&per_page=20")["workflow_runs"]
        if followups and name == "daily_ingest" and len(recent) > 1:
            # Ignore only a proven non-collector for diagnosis. Never use this
            # exception to close alerts or disregard a newer health/recovery run.
            recent = sorted(recent, key=lambda r: (r["created_at"], r["id"]), reverse=True)
            if _non_ingest_dispatch(recent[0]):
                recent = recent[1:]
        if not recent or any(r["status"] != "completed" for r in recent):
            return {}
        run = max(recent, key=lambda r: (r["created_at"], r["id"]))
        allowed = {"schedule", "workflow_run"} if followups and runs else {"schedule"}
        if (run["path"] != f".github/workflows/{name}.yml" or run["head_branch"] != "main"
                or run["event"] not in allowed or run["conclusion"] not in ("success", "failure")
                or run["run_attempt"] != 1 or any(r["updated_at"] > run["updated_at"] for r in recent)):
            return {}
        start, end = (datetime.fromisoformat(run[k]) for k in ("created_at", "updated_at"))
        if not (start <= end <= now and start.astimezone(BRT).date() == now.astimezone(BRT).date()):
            return {}
        if runs:
            daily = runs["daily_ingest"]
            # GitHub truncates timestamps to seconds. Only a later automatic
            # child run may share the second in which its parent finished.
            child = followups and run["event"] == "workflow_run" and run["id"] > daily["id"]
            if run["created_at"] < daily["updated_at"] or (
                    run["created_at"] == daily["updated_at"] and not child):
                return {}
        runs[name] = run
    return runs


def original_report(issue):
    if (issue.get("pull_request") or issue["user"]["login"] != BOT or issue["state"] != "open"
            or issue["locked"] or issue["milestone"] or issue["title"] not in TRACKERS):
        return False
    _, _, expected = TRACKERS[issue["title"]]
    body = re.sub(re.escape(RUNS) + r"[1-9]\d*", "$RUN_URL", issue["body"] or "")
    return "$RUN_URL" not in (issue["body"] or "") and hashlib.sha256(body.encode()).hexdigest() == expected


def unattended(issue):
    """Accept only untouched reports and unedited bot follow-ups. A human touch stops us."""
    if (not original_report(issue) or issue["assignees"]
            or any(label["name"] != "needs-triage" for label in issue["labels"])):
        return False
    _, repeat, _ = TRACKERS[issue["title"]]
    comments = 0
    pending_assignment = False
    last_update = issue["created_at"]
    for event in pages(REPO, f"issues/{issue['number']}/timeline"):
        if not event.get("created_at"):
            return False
        last_update = max(last_update, event["created_at"])
        if (event["event"] in {"assigned", "unassigned"}
                and (event.get("actor") or {}).get("login") == BOT
                and (event.get("assignee") or {}).get("login") == REPO.split("/")[0]):
            if pending_assignment == (event["event"] == "assigned"):
                return False
            pending_assignment = not pending_assignment
            continue
        if pending_assignment:
            return False
        if (event["event"] == "labeled" and (event.get("actor") or {}).get("login") == BOT
                and event["label"]["name"] == "needs-triage"):
            continue
        if (event["event"] != "commented" or (event.get("user") or {}).get("login") != BOT
                or event["created_at"] != event["updated_at"]):
            return False
        if not (event["body"].startswith(MARK + "\n") or re.fullmatch(
                re.escape(f"{repeat}: {RUNS}") + r"[1-9]\d*", event["body"])):
            return False
        comments += 1
    return not pending_assignment and comments == issue["comments"] and last_update == issue["updated_at"]


# Step names can include matrix values. Emit only fixed captions and test names.
STEPS = {
    "Run daily update": ("Daily update", "run_daily_failures"),
    "Run daily ingest (recovery)": ("Daily recovery", "run_daily_failures"),
    "Health checks": ("Warehouse checks", "health_workflow"),
    "Check ingest staleness": ("Freshness check", "check_staleness"),
    "Public API reachable as anon": ("Anonymous API probe", "smoke_api_v2"),
    "Apply schema + migrations": ("Schema application", "apply_schema"),
    "Land FNET distribution notices": ("Distribution notices", "fnet_distribution"),
    "Diff restated FIDC informes": ("Filing revisions", "fnet_diff"),
}


def diagnosis(runs):
    lines = []
    for name, run in runs.items():
        if run["conclusion"] != "failure":
            continue
        rid = run["id"]
        try:
            jobs = gh(REPO, f"actions/runs/{rid}/jobs?per_page=100").get("jobs") or []
        except subprocess.CalledProcessError:
            jobs = []  # Report missing evidence below, never log an API error body.
        failed = []
        for job in jobs:
            if (job.get("run_id") != rid or job.get("conclusion") != "failure"
                    or type(job.get("id")) is not int):
                continue
            for step in job.get("steps") or []:
                known = STEPS.get(step.get("name"))
                if known and step.get("conclusion") == "failure":
                    caption, test = known
                    failed.append(f"- [{caption}]({RUNS}{rid}/job/{job['id']}) → `tests/test_{test}.py`")
        lines.extend(failed[:3] or [f"- {name} failed. No recognized failed step was available."])
    return "\n".join(lines)


def plan(now):
    runs = cycle(now)
    if not runs:
        return None
    pending = pages(REPO, "issues?state=open&creator=github-actions%5Bbot%5D")
    alerts = [i for i in pending if i["title"] in TRACKERS and i["user"]["login"] == BOT]
    if len({i["title"] for i in alerts}) != len(alerts):
        return []  # Ambiguous duplicate trackers
    automatic = [i for i in alerts if unattended(i)]
    if all(r["conclusion"] == "success" for r in runs.values()):
        return [{"issue": i["number"], "action": "close", "runs": [r["id"] for r in runs.values()]}
                for i in automatic if i["updated_at"] < runs["daily_ingest"]["created_at"]]
    if runs["watchdog"]["conclusion"] != "failure" or automatic != alerts:
        return []
    # At most one technical handoff per failed recovery, even if both trackers are open.
    evidence = " · ".join(f"[{k} {r['conclusion']}]({RUNS}{r['id']})" for k, r in runs.items())
    key = f"{MARK}\n<!-- cycle:{runs['daily_ingest']['id']} -->"
    target = None
    for i in sorted(alerts, key=lambda row: row["number"]):
        run = runs[TRACKERS[i["title"]][0]]
        comments = [c["body"] for c in pages(REPO, f"issues/{i['number']}/comments")]
        if any(text.startswith(key) for text in comments):
            return []
        # Never attach a new failure to a tracker the notifier did not actually update.
        if (target is None and run["conclusion"] == "failure"
                and any(text.split("\n", 1)[0].endswith(f" {RUNS}{run['id']}") for text in [i["body"], *comments])):
            target = i["number"]
    if target is None:
        return []
    body = (f"{key}\nRecovery failed. {evidence}\n\n{diagnosis(runs)}\n\n"
            "Reproduce the affected slice offline before proposing a repair. "
            "Keep historical writes and changes to data rules on hold.")
    return [{"issue": target, "action": "triage", "body": body}]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    actions = plan(datetime.now(UTC))
    status = "abstained: incomplete or stale scheduled evidence" if actions is None else "checked"
    print(json.dumps({"apply": args.apply, "status": status, "plan": actions or []}))
    if args.apply:
        for action in actions or []:
            if action not in (plan(datetime.now(UTC)) or []):
                raise RuntimeError("Incident or run evidence changed during reconciliation")
            path = f"issues/{action['issue']}"
            if action["action"] == "close":
                gh(REPO, path, "PATCH", {"state": "closed", "state_reason": "completed"})
            else:
                gh(REPO, path + "/comments", "POST", {"body": action["body"]})


if __name__ == "__main__":
    main()

"""Turn corroborated, recurring reader failures into one bounded Builder proposal.

No permissions come from issue text, the logs or a label. A failed automatic
recovery can request diagnosis, never a production action or a merge.
"""
from datetime import UTC, datetime
import hashlib
import json
from http.client import HTTPException
import os
import subprocess
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scripts.agent_incidents import BOT, REPO, RUNS, TRACKERS, cycle, original_report, unattended
from scripts.agent_queue import gh, overlaps, pages, repair_files
from scripts.agent_signatures import classify

REPLAY = "/builder-retry"
ROUTES = {
    ".github/workflows/watchdog.yml": "watchdog",
    ".github/workflows/health.yml": "health",
    ".github/workflows/maintenance.yml": "fallback",
}
STEPS = {"daily_ingest": "Run daily update", "health": "Health checks",
         "watchdog": "Run daily ingest (recovery)"}
OWNER = REPO.split("/")[0]
MARKER = "<!-- silo-recovery:"
MAX_LOG_BYTES = 8 * 1024 * 1024


def event_target(event_name, event):
    """Return (workflow key, run id) or (owner replay, issue number)."""
    if event.get("repository", {}).get("full_name") != REPO:
        return None
    if event_name == "issue_comment":
        comment, issue = event["comment"], event["issue"]
        if (event["action"] == "created" and comment.get("body") == REPLAY
                and comment["user"]["login"] == OWNER and comment["author_association"] == "OWNER"
                and "pull_request" not in issue and issue["title"] == "Daily ingest is failing"):
            return "owner", issue["number"]
        return None
    if event_name != "workflow_run":
        return None
    run = event["workflow_run"]
    key = ROUTES.get(run["path"])
    fallback = key == "fallback"
    if (key and event["action"] == "completed" and run["status"] == "completed"
            and run["head_branch"] == "main" and (run.get("head_repository") or {}).get("full_name") == REPO
            and run["run_attempt"] == 1 and run["conclusion"] == ("success" if fallback else "failure")
            and (run["event"] == "schedule" or (not fallback and run["event"] == "workflow_run"))):
        return key, run["id"]
    return None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _job_log(job_id):
    """Only the fixed GitHub API URL receives credentials. Follow one signed redirect."""
    opener = build_opener(_NoRedirect())
    request = Request(f"https://api.github.com/repos/{REPO}/actions/jobs/{job_id}/logs")
    request.add_unredirected_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
    try:
        with opener.open(request, timeout=20):
            return None  # GitHub serves this endpoint through a 302, never inline.
    except HTTPError as response:
        with response:
            if response.code != 302 or not (url := response.headers.get("Location")):
                return None
    target = urlsplit(url)
    if (target.scheme != "https" or target.username is not None or target.port not in (None, 443)
            or not (target.hostname or "").endswith((".blob.core.windows.net", ".actions.githubusercontent.com"))):
        return None
    # No automatic redirects, credential forwarding, CLI formatting or unbounded buffering.
    with opener.open(Request(url), timeout=50) as response:
        if response.status != 200:
            return None
        raw = response.read(MAX_LOG_BYTES + 1)
        declared = response.headers.get("Content-Length")
        if declared is not None and declared.strip() != str(len(raw)):
            return None  # A bounded read can end early without raising IncompleteRead.
    return raw.decode("utf-8-sig", "replace") if 0 < len(raw) <= MAX_LOG_BYTES else None


def logs_for(name, run):
    """Read only the expected failed job. Do not propagate or archive raw output."""
    data = gh(REPO, f"actions/runs/{run['id']}/jobs?per_page=100")
    jobs = data["jobs"]
    failures = [j for j in jobs if j["conclusion"] not in ("success", "skipped")]
    if data["total_count"] != len(jobs) or len(failures) != 1:
        return None
    job, = failures
    failed = [s["name"] for s in job["steps"] if s["conclusion"] == "failure"]
    if (job["run_id"] != run["id"] or job["run_attempt"] != 1 or job["conclusion"] != "failure"
            or failed != [STEPS[name]] or type(job["id"]) is not int):
        return None
    return _job_log(job["id"])


def _pending_request(pair, daily):
    """Carry an unclaimed owner command through a delayed check of this daily run only."""
    if set(pair) != {"daily_ingest", "health"}:
        return False
    issue, comments, history = pair["daily_ingest"]
    if not comments:
        return False
    cmd = comments[-1]
    stamp = cmd["created_at"]
    if not (cmd["body"] == REPLAY and cmd["user"]["login"] == OWNER
            and cmd.get("author_association") == "OWNER" and daily["updated_at"] < stamp
            and stamp == cmd["updated_at"] and history and history[-1].get("event") == "commented"
            and history[-1].get("id") == cmd["id"] and _same_update(issue["updated_at"], stamp)):
        return False
    health, notices, timeline = pair["health"]
    if any(c["updated_at"] >= stamp for c in comments[:-1]):
        return False
    if any(c["updated_at"] >= stamp and c["created_at"] != c["updated_at"] for c in notices):
        return False
    # Only an unedited, automatic health refresh can follow the command.
    latest = stamp
    for event in timeline:
        if not event.get("created_at"):
            return False
        if event["created_at"] < stamp:
            continue
        if (event["event"] != "commented" or (event.get("user") or {}).get("login") != BOT
                or event["created_at"] != event["updated_at"]
                or not event["body"].startswith("DB Health failed again: " + RUNS)):
            return False
        latest = max(latest, event["created_at"])
    return health["updated_at"] < stamp or (latest > stamp and _same_update(health["updated_at"], latest))


def _same_update(updated, comment):
    # GitHub may persist the parent issue one second after the timeline event.
    return 0 <= (datetime.fromisoformat(updated) - datetime.fromisoformat(comment)).total_seconds() <= 1


def current_reports(runs, *, owner=False, claimed=None):
    """Match original templates and run URLs, including a bot's repeated notification."""
    reports, pair = {}, {}
    discussed = False
    for issue in pages(REPO, "issues?state=open&creator=github-actions%5Bbot%5D"):
        if issue["title"] not in TRACKERS:
            continue
        role, repeat, _ = TRACKERS[issue["title"]]
        number = issue["number"]
        assigned = [OWNER] if claimed and role == "daily_ingest" else []
        labels = sorted(l["name"] for l in issue["labels"])
        if (role in reports or not original_report(issue)
                or [a["login"] for a in issue["assignees"]] != assigned
                or set(labels) - {"needs-triage", "P1-next", "bug"}):
            return None
        if not claimed and not owner and not unattended(issue):
            discussed = True
        if any(x["state"] == "open" for x in pages(REPO, f"issues/{number}/dependencies/blocked_by")):
            return None
        history = pages(REPO, f"issues/{number}/timeline")
        if any((e.get("source") or {}).get("issue", {}).get("pull_request")
               and e["source"]["issue"]["state"] == "open" for e in history):
            return None
        comments = pages(REPO, f"issues/{number}/comments")
        if len(comments) != issue["comments"]:
            return None
        # Ignore only the one expected machine claim when recomputing the input digest.
        if claimed and role == "daily_ingest":
            if (not comments or comments[-1]["user"]["login"] != BOT
                    or comments[-1]["body"] != claimed or comments[-1]["created_at"] != comments[-1]["updated_at"]):
                return None
            comments.pop()
        if any("Claimed by:" in c["body"] or MARKER in c["body"] for c in comments):
            return None
        url = RUNS + str(runs[role]["id"])
        if not (issue["body"].splitlines()[0].endswith(" " + url) or any(
                c["user"]["login"] == BOT and c["body"] == f"{repeat}: {url}"
                and c["created_at"] == c["updated_at"] for c in comments)):
            return None
        if role == "daily_ingest":
            if claimed and not {"bug", "P1-next"}.issubset(labels):
                return None
            labels = sorted(set(labels) | {"bug", "P1-next"})
        pair[role] = issue, comments, history
        reports[role] = {"number": number, "labels": labels,
                         "comments": [(c["id"], c["updated_at"]) for c in comments]}
    if (discussed or (owner and not claimed)) and not _pending_request(pair, runs["daily_ingest"]):
        return None
    return reports if len(reports) == 2 else None


def work_available(path):
    pulls = pages(REPO, "pulls?state=open")
    labels = [{x["name"] for x in p["labels"]} for p in pulls]
    if (any("agent:builder" in names for names in labels)
            or sum(any(n.startswith("agent:") for n in names) for names in labels) >= 3):
        return False
    return not any(overlaps([path], [f["filename"], f.get("previous_filename", f["filename"])])
                   for p in pulls for f in pages(REPO, f"pulls/{p['number']}/files"))


def inspect(target, *, claimed=None):
    """Return a stable digest of the evidence. A change before publication invalidates it."""
    runs = cycle(datetime.now(UTC), followups=True)
    role, source = target
    if not runs or any(r["conclusion"] != "failure" or (r.get("head_repository") or {}).get("full_name") != REPO
                       for r in runs.values()) or (role in STEPS and runs[role]["id"] != source):
        return "incomplete, superseded or recovered cycle", None
    reports = current_reports(runs, owner=role == "owner", claimed=claimed)
    if not reports or (role == "owner" and reports["daily_ingest"]["number"] != source):
        return "reports missing, already handled or blocked", None
    try:
        logs = {name: logs_for(name, runs[name]) for name in STEPS}
    except (subprocess.SubprocessError, OSError, HTTPException, ValueError):
        return "job evidence unavailable", None
    if not all(logs.values()):
        return "unverified or mixed failed jobs", None
    reason, facts = classify(logs)
    if reason != "p1-reader":
        return reason, None
    if not work_available(facts["file"]):
        return "existing work or agent budget", None
    ids = {k: r["id"] for k, r in runs.items()}
    fingerprint = hashlib.sha256(json.dumps([reports, ids, facts], sort_keys=True).encode()).hexdigest()
    number, related = reports["daily_ingest"]["number"], reports["health"]["number"]
    # Use only the checked-in route and normalized counts. Never forward a report,
    # issue title, conversation, raw job log or user-supplied path to the model.
    body = (f"Reader `{facts['file']}`. Repeated observations " + json.dumps(facts["slices"], sort_keys=True)
            + "\n## Done\nReproduce offline. Preserve all stored rows and the existing error gate. "
              "Use synthetic data. Missing evidence is not proof of withdrawal or supersession.")
    issue = {"number": number, "body": body, "related": related, "runs": ids}
    if repair_files(issue) != {facts["file"]}:
        return "reader unavailable", None
    return reason, {"digest": fingerprint, "issue": issue}


def claim_message(ticket, branch):
    issue = ticket["issue"]
    return (f"{MARKER}{ticket['digest']} -->\n"
            f"P1 · persistent reader failure. One offline Builder investigation with #{issue['related']}. "
            f"[Recovery]({RUNS}{issue['runs']['watchdog']}). No live changes or automatic closure.\n"
            f"Claimed by: codex · branch {branch}")

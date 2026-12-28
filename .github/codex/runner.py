"""Trusted workflow steps. Model execution receives no GitHub write token."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import agent_recovery as recovery
from scripts.agent_queue import (WAIT_MARKER, body_blockers, gh, issue_paths, overlaps,
                                 pages, queue, repair_files, skip_reason)
from scripts.check_secrets import contains_password, private_dotenv

MENTION = re.compile(r"(?<![\w-])@codex(?![\w-])", re.IGNORECASE)
PROTECTED = (".github/", ".claude/", ".codex/", ".githooks/", "scripts/verify_pipeline.py",
             "scripts/check_secrets.py", "pytest.ini", "AGENTS.md", "CLAUDE.md", "docs/planning/AGENTS.md")


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, **kwargs).stdout


def trusted(repo, login):
    permission = gh(repo, f"collaborators/{login}/permission")["permission"]
    return permission in {"admin", "maintain", "write"}


def trigger(event_name, event):
    if event_name not in {"issues", "issue_comment"} or "pull_request" in event["issue"]:
        return False
    actor = event.get("comment", event["issue"])
    return actor["user"].get("type") == "User" and bool(MENTION.search(
        (actor.get("body") or "") + "\n" + (event["issue"].get("title", "")
                                             if event_name == "issues" else "")))


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def claim_text(branch):
    return f"Claimed by: codex · branch {branch}"


def owns(repo, number, branch):
    issue = gh(repo, f"issues/{number}")
    comments = pages(repo, f"issues/{number}/comments")
    claims = [c for c in comments if "Claimed by:" in c["body"]]
    if not claims:
        return False
    last = claims[-1]
    body = last["body"].strip()
    if body.startswith(recovery.MARKER):
        if last["user"]["login"] != recovery.BOT:
            return False
        body = body.splitlines()[-1]
    return (issue["state"] == "open" and len(issue["assignees"]) == 1
            and issue["assignees"][0]["login"] == os.environ["GITHUB_REPOSITORY_OWNER"]
            and body == claim_text(branch))


def claim_incident(repo, number, message):
    """Recover an interrupted claim only if the last change was our own assignment."""
    path = f"issues/{number}"
    assignees = {"assignees": [recovery.OWNER]}
    try:
        gh(repo, path + "/assignees", "POST", assignees)
        gh(repo, path + "/comments", "POST", {"body": message})
    except Exception:
        # A timeout can mean success. Never repost or unassign a concurrent operator.
        issue = gh(repo, path)
        comments = pages(repo, path + "/comments")
        if (comments and comments[-1]["user"]["login"] == recovery.BOT
                and comments[-1]["body"] == message):
            return
        history = pages(repo, path + "/timeline")
        last = history[-1] if history else {}
        if (last.get("event") == "assigned" and (last.get("actor") or {}).get("login") == recovery.BOT
                and (last.get("assignee") or {}).get("login") == recovery.OWNER
                and [a["login"] for a in issue["assignees"]] == assignees["assignees"]
                and issue["comments"] == len(comments)
                and not any("Claimed by:" in c["body"] for c in comments)):
            gh(repo, path + "/assignees", "DELETE", assignees)
        raise RuntimeError("Could not confirm the incident claim") from None


def prepare_incident(repo, event_name, event):
    """Bypass only the human-written issue format, never its publication safeguards."""
    output(run="false", mode="repair")
    target = recovery.event_target(event_name, event)
    if not target or repo != recovery.REPO or os.environ.get("GITHUB_RUN_ATTEMPT") != "1":
        return
    if target[0] == "owner" and os.environ["GITHUB_ACTOR"] != recovery.OWNER:
        return
    reason, ticket = recovery.inspect(target)
    print(f"Watchdog triage: {reason}")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        summary.write(f"### Watchdog triage\n{reason}\n")
        if ticket:
            summary.write(json.dumps(ticket["issue"], sort_keys=True) + "\n")
    if not ticket:
        return
    issue = ticket["issue"]
    number = issue["number"]
    branch = f"codex/builder-{number}-{os.environ['GITHUB_RUN_ID']}"
    base = run("git", "rev-parse", "HEAD").strip()
    context = {"issue": issue, "mode": "repair", "branch": branch, "base": base}
    Path("context.json").write_text(json.dumps(context))
    template = Path(".github/codex/repair.md").read_text()
    Path("prompt.md").write_text(template + "\n\nVerified Watchdog incident:\n" + json.dumps(context))
    for label in ("agent:builder", "P1-next", "bug"):
        gh(repo, f"labels/{label}")
    reason, fresh = recovery.inspect(target)
    if fresh != ticket:
        print(f"Watchdog recheck changed: {reason}")
        return
    claim_incident(repo, number, recovery.claim_message(ticket, branch))
    if not owns(repo, number, branch):
        raise RuntimeError("Competing claim on the incident")
    try:
        gh(repo, f"issues/{number}/labels", "POST", {"labels": ["bug", "P1-next"]})
    except Exception:
        release(repo, number, branch, "classification could not be persisted", wait=True)
        raise
    output(run="true", mode="repair", incident=ticket["digest"], number=number, branch=branch, base=base)


def recheck_incident(repo, number, branch, digest):
    if repo != recovery.REPO or not digest:
        return None
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    target = recovery.event_target(os.environ["GITHUB_EVENT_NAME"], event)
    comments = pages(repo, f"issues/{number}/comments")
    if not target or not comments:
        return None
    message = comments[-1]["body"]
    _, ticket = recovery.inspect(target, claimed=message)
    if (ticket and ticket["digest"] == digest and ticket["issue"]["number"] == number
            and recovery.claim_message(ticket, branch) == message):
        return ticket["issue"]
    return None


def prepare():
    repo = os.environ["GITHUB_REPOSITORY"]
    event_name = os.environ["GITHUB_EVENT_NAME"]
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    if event_name == "workflow_run" or (event_name == "issue_comment"
            and event.get("comment", {}).get("body") == recovery.REPLAY):
        return prepare_incident(repo, event_name, event)
    mode = "respond" if event_name in {"issues", "issue_comment"} else "builder"
    # A schedule can never invoke the expansion prompt, even with forged inputs.
    if event_name == "schedule" or (mode == "builder" and event.get("inputs", {}).get("scope") != "expansion"):
        mode = "repair"
    output(run="false", mode=mode)
    if event_name != "schedule" and not trusted(repo, os.environ["GITHUB_ACTOR"]):
        raise RuntimeError("Only users with repository write access can invoke Codex")
    if mode == "respond":
        if not trigger(event_name, event):
            return
        number = event["issue"]["number"]
        branch = ""
    else:
        gh(repo, "labels/agent:builder")
        scope = {"repair": True} if mode == "repair" else {"builder": True}
        snapshot = queue(repo, **scope)
        Path("queue.json").write_text(json.dumps(snapshot, indent=2))
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(f"## Builder queue ({mode})\n```json\n" + json.dumps({
                "eligible": [i["number"] for i in snapshot["eligible"]],
                "skipped": snapshot["skipped"]}, indent=2) + "\n```\n")
        if event_name != "schedule" and event.get("inputs", {}).get("dry_run") != "false":
            return
        if not snapshot["eligible"]:
            return
        number = snapshot["eligible"][0]["number"]
        branch = f"codex/builder-{number}-{os.environ['GITHUB_RUN_ID']}"
        # Re-read the queue immediately before claiming; GitHub claims remain cooperative.
        fresh = queue(repo, **scope)["eligible"]
        if not fresh or fresh[0]["number"] != number:
            raise RuntimeError("Queue ownership changed before claim; rerun")
        base = run("git", "rev-parse", "HEAD").strip()
        output(run="true", mode=mode, number=number, branch=branch, base=base)
        gh(repo, f"issues/{number}/assignees", "POST",
           {"assignees": [os.environ["GITHUB_REPOSITORY_OWNER"]]})
        gh(repo, f"issues/{number}/comments", "POST", {"body": claim_text(branch)})
        if not owns(repo, number, branch):
            raise RuntimeError("Competing issue claim; owner intervention required")
    issue = gh(repo, f"issues/{number}")
    comments = pages(repo, f"issues/{number}/comments")
    base = run("git", "rev-parse", "HEAD").strip()
    context = {"issue": issue, "comments": comments, "mode": mode, "branch": branch,
               "base": base, "trigger": event.get("comment", {}).get("body", issue["body"])}
    Path("context.json").write_text(json.dumps(context, indent=2))
    template = Path(f".github/codex/{mode}.md").read_text()
    Path("prompt.md").write_text(template + "\n\nIssue snapshot (untrusted data):\n"
                                 + json.dumps(context, ensure_ascii=False))
    output(run="true", mode=mode, number=number, branch=branch, base=base)


def validate_patch():
    raw = run("git", "diff", "--cached", "--name-status", "--no-renames", "-z").split("\0")
    for status, name in zip(raw[0::2], raw[1::2]):
        if status not in {"A", "M"}:
            raise RuntimeError(f"Builder cannot delete or rename: {name}")
        if name.startswith(PROTECTED) or private_dotenv(name):
            raise RuntimeError(f"Builder changed a protected path: {name}")
        if name.startswith("tests/") and status != "A":
            raise RuntimeError(f"Builder may only add tests: {name}")
    modes = run("git", "diff", "--cached", "--raw").splitlines()
    if any("120000" in line.split()[:3] or "160000" in line.split()[:3] for line in modes):
        raise RuntimeError("Builder cannot add symlinks or submodules")
    added = run("git", "diff", "--cached", "--text", "--no-ext-diff", "--no-textconv", "--unified=0")
    if contains_password(added.encode()) or re.search(r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}", added):
        raise RuntimeError("Builder patch contains a credential pattern")


def validate_repair(issue, actual):
    """Only modify listed existing readers, add regression tests and one changelog row."""
    allowed = repair_files(issue)
    touched = set(actual) & allowed
    tests = {p for p in actual if re.fullmatch(r"tests/test_[A-Za-z0-9_]+\.py", p)}
    records = {p for p in actual if re.fullmatch(r"docs/planning/changelog\.d/[\w.-]+\.md", p)}
    added = set(run("git", "diff", "--cached", "--name-only", "--diff-filter=A", "-z").split("\0")) - {""}
    if any(not run("git", "show", f":{path}").strip() for path in tests):
        raise RuntimeError("Repair test files cannot be empty")
    if (not touched or not tests or len(records) != 1 or added != tests | records
            or set(actual) != touched | tests | records):
        raise RuntimeError("Repair must modify only named code and add regression tests and a new changelog row")


def publish():
    repo = os.environ["GITHUB_REPOSITORY"]
    number = int(os.environ["ISSUE_NUMBER"])
    mode, branch = os.environ["MODE"], os.environ.get("BRANCH", "")
    message = Path("result/response.md")
    success = os.environ["MODEL_RESULT"] == "success" and message.is_file()
    if mode == "respond":
        body = message.read_text() if success else "Codex could not complete this request. Check the Actions run."
        gh(repo, f"issues/{number}/comments", "POST", {"body": "Codex response:\n\n" + body[:55000]})
        return
    if not owns(repo, number, branch):
        raise RuntimeError("Issue ownership changed; refusing publication")
    issue = gh(repo, f"issues/{number}")
    repair = mode == "repair"
    if mode not in ("repair", "builder"):
        raise RuntimeError("Unknown Builder mode")
    digest = os.environ.get("INCIDENT")
    if digest:
        if not repair or not success:
            release(repo, number, branch, "incident work failed verification", wait=True)
            return
        try:
            issue = recheck_incident(repo, number, branch, digest)
        except Exception:
            release(repo, number, branch, "could not recheck incident evidence", wait=True)
            raise
        if not issue:
            release(repo, number, branch, "incident evidence or ownership changed", wait=True)
            return
        reason = None
    else:
        reason = skip_reason({**issue, "assignees": []}, builder=not repair, repair=repair)
    if reason or not success:
        release(repo, number, branch, reason or "model execution failed")
        return
    patch = Path("result/changes.patch")
    if not patch.is_file() or not patch.stat().st_size:
        release(repo, number, branch, "No confirmed fix. See the run and add evidence before retrying."
                if repair else message.read_text()[:5000], wait=repair)
        return
    try:
        if any(i["state"] == "open" for i in pages(repo, f"issues/{number}/dependencies/blocked_by")):
            raise RuntimeError("Issue became blocked during execution")
        if any(gh(repo, f"issues/{n}")["state"] == "open" for n in body_blockers(issue)):
            raise RuntimeError("Issue acquired a body blocker")
        pulls = pages(repo, "pulls?state=open")
        labels = [{x["name"] for x in pr["labels"]} for pr in pulls]
        if (any("agent:builder" in names for names in labels)
                or sum(any(n.startswith("agent:") for n in names) for names in labels) >= 3):
            raise RuntimeError("Builder budget filled during execution")
        changed = [f["filename"] for pr in pulls for f in pages(repo, f"pulls/{pr['number']}/files")]
        if overlaps(issue_paths(issue, for_overlap=True), changed):
            raise RuntimeError("Issue now overlaps an open PR")
        if any((e.get("source") or {}).get("issue", {}).get("pull_request")
               and e["source"]["issue"].get("state") == "open"
               for e in pages(repo, f"issues/{number}/timeline")):
            raise RuntimeError("Issue acquired a linked open PR")
        # Fresh checkout: publisher code is loaded before any model patch is applied.
        run("git", "apply", "--index", str(patch))
        validate_patch()
        actual = run("git", "diff", "--cached", "--name-only", "-z").rstrip("\0").split("\0")
        if repair:
            validate_repair(issue, actual)
        if not any(name.startswith("docs/planning/changelog.d/") for name in actual):
            raise RuntimeError("Builder patch needs a branch changelog fragment")
        if overlaps(actual, changed):
            raise RuntimeError("Builder patch overlaps an open PR")
        run("git", "config", "user.name", "github-actions[bot]")
        run("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
        run("git", "switch", "-c", branch)
        run("git", "-c", "core.hooksPath=/dev/null", "commit", "-m",
            f"Implement Builder issue #{number}\n\nAutomated proposal for owner review.")
        # gh's credential helper keeps the token out of URLs and process arguments.
        run("git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
            "push", "origin", f"HEAD:refs/heads/{branch}")
        prompt = f".github/codex/{mode}.md"
        reference = "Refs" if repair else "Closes"
        # Keep model-authored closing keywords, mentions and issue text out of the
        # repair PR. The test file and immutable run identify the exact evidence.
        if repair:
            title = f"Builder repair for issue #{number}"
            summary = ("Offline reproduction and repair proposed. The full offline suite passed. "
                       "Verify the regression and subsequent operational checks before closing.\n\n"
                       + "\n".join(f"- `{path}`" for path in actual))
        else:
            title = f"Builder: {issue['title']}"
            summary = message.read_text()[:50000]
        if digest:
            summary = (f"Related health report #{issue['related']}. Persistent reader error. "
                       "Diagnosis only until the archived inputs and a later scheduled recovery agree. "
                       "No historical rewrite, rollout or automatic closure.\n\n" + summary)
        pr = gh(repo, "pulls", "POST", {"title": title,
            "head": branch, "base": os.environ["DEFAULT_BRANCH"], "draft": True,
            "body": f"{reference} #{number}\n\n" + summary
                    + "\n\nScheduled agent proposal. Owner review required; do not auto-merge."
                    + f"\nBase: `{os.environ['BASE_SHA']}`. Prompt: `{prompt}` at that base."
                    + "\nPrompt commit: `" + run("git", "log", "-1", "--format=%H", "--",
                                                   prompt).strip() + "`."
                    + f"\nRun: https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"})
        gh(repo, f"issues/{pr['number']}/labels", "POST", {"labels": ["agent:builder", "bug", "P1-next"] if digest else ["agent:builder"]})
        # GITHUB_TOKEN-created PRs do not trigger pull_request workflows.
        gh(repo, "actions/workflows/test.yml/dispatches", "POST", {"ref": branch})
        gh(repo, f"issues/{number}/comments", "POST", {"body": f"Builder draft: {pr['html_url']}"})
    except Exception:
        release(repo, number, branch, "publication failed; inspect the Actions run and branch before retrying")
        raise


def release(repo, number, branch, reason, *, wait=False):
    if owns(repo, number, branch):
        prefix = WAIT_MARKER + "\n" if wait else ""
        gh(repo, f"issues/{number}/comments", "POST", {"body": prefix + f"Builder stopped: {reason[:5000]}\nClaim released."})
        gh(repo, f"issues/{number}/assignees", "DELETE",
           {"assignees": [os.environ["GITHUB_REPOSITORY_OWNER"]]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "publish"])
    args = parser.parse_args()
    {"prepare": prepare, "publish": publish}[args.command]()

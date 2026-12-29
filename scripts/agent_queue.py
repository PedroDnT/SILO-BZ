"""Read the cooperative issue queue; never apply triage or priority labels."""

from __future__ import annotations

import argparse
import fnmatch
import json
from pathlib import Path
import re
import subprocess

BLOCKING_LABELS = {"needs-triage", "needs-info", "ready-for-human", "wontfix", "epic", "P3-parked"}
PRIORITY = {"P0-critical": 0, "P1-next": 1, "P2-later": 2}
PATH = re.compile(r"(?<![\w/])(?:[\w.-]+/)+[\w.*-]+(?:\.[\w*-]+)?")
# `Blocked by: #n` in the body is the documented fallback for the dependency API
# (docs/agents/issue-tracker.md). Only that line counts; `Part of #n` does not.
BLOCKED_BY = re.compile(r"blocked by\**\s*:", re.IGNORECASE)


def gh(repo, endpoint, method="GET", data=None):
    args = ["gh", "api", f"repos/{repo}/{endpoint}", "-X", method]
    if data is not None:
        args += ["--input", "-"]
    result = subprocess.run(args, input=json.dumps(data) if data is not None else None,
                            text=True, capture_output=True, check=True)
    return json.loads(result.stdout) if result.stdout.strip() else None


def pages(repo, endpoint):
    result = []
    for page in range(1, 1001):
        separator = "&" if "?" in endpoint else "?"
        batch = gh(repo, f"{endpoint}{separator}per_page=100&page={page}")
        result.extend(batch)
        if len(batch) < 100:
            return result
    raise RuntimeError("GitHub pagination exceeded 1000 pages")


ROOT = Path(__file__).resolve().parents[1]
REPAIR_DIRS = ("src/parsers/", "src/fetchers/", "src/pipeline/")
FIX = re.compile(r"(?im)^#{1,4}\s+(?:done|acceptance(?: criteria)?|crit[eé]rios de aceita[çc][aã]o)[ \t]*\r?\n\s*(?!#)\S")
PRIORITIES = {"P0-critical", "P1-next"}


def issue_paths(issue, *, for_overlap=False):
    # Compare proposed paths against open PRs even when neither the path nor
    # its parent has landed on main. Only scope selection needs a known root.
    # Strip URLs before matching. Keep explicit repo links, including links to
    # directories. A public data URL or a ratio like 30/90 is not a work path.
    body = issue.get("body") or ""
    body = re.sub(r"https://github\.com/PedroDnT/SILO-BZ/(?:tree|blob)/(?:main|[0-9a-f]{7,40})/"
                  r"([^\s?#)<>`]+)[^\s)<>`]*", r" \1 ", body)
    body = re.sub(r"\b(?:https?|ftp)://[^\s)\]>`]+", " ", body)
    paths = {match.rstrip(".") for match in PATH.findall(body)
             if not {"", ".", ".."}.intersection(match.split("/"))
             and all(len(part.encode()) <= 255 for part in match.split("/"))
             and (for_overlap or (ROOT / match.split("/")[0]).is_dir())
             and not match.startswith(".git/")}
    paths.update(name for name in (match.rstrip(".") for match in
                                  re.findall(r"(?<![\w/])[\w-]+\.[\w.-]+", body))
                 if len(name.encode()) <= 255 and (for_overlap or Path(name).is_file()))
    return sorted(paths)


def repair_files(issue):
    return {p for p in issue_paths(issue) if p.startswith(REPAIR_DIRS) and p.endswith(".py")
            and "*" not in p and len(p.encode()) < 4096 and (ROOT / p).is_file() and not (ROOT / p).is_symlink()}


def repair_reason(issue, labels, paths):
    if "bug" not in labels or len(labels & PRIORITIES) != 1:
        return "repairs require bug and one P0-critical or P1-next"
    if issue.get("author_association") not in {"OWNER", "MEMBER", "COLLABORATOR"}:
        return "repair scope needs a trusted issue author"
    files = repair_files(issue)
    if not 1 <= len(files) <= 3 or any(p not in files and not p.startswith(("tests/", "docs/"))
                                      for p in paths):
        return "specify one to three existing Python parser, fetcher or pipeline files only"
    if not FIX.search(issue.get("body") or ""):
        return "add a nonempty Done or Acceptance criteria section"
    return None


def body_blockers(issue):
    """Issue numbers named on the body's `Blocked by:` line(s)."""
    return sorted({int(n) for line in (issue.get("body") or "").splitlines()
                   if BLOCKED_BY.search(line) for n in re.findall(r"#(\d+)", line)})


def overlaps(planned, changed):
    return any(fnmatch.fnmatchcase(other, path) or other.startswith(path.rstrip("/") + "/")
               or path.startswith(other.rstrip("/") + "/")
               for path in planned for other in changed)


def skip_reason(issue, *, blocked=(), linked_pr=False, changed=(), builder=False, repair=False):
    labels = {label["name"] for label in issue.get("labels", [])}
    if "ready-for-agent" not in labels:
        return "not ready-for-agent"
    if labels & BLOCKING_LABELS:
        return "conflicting triage label or epic"
    if len(labels & PRIORITY.keys()) > 1:
        return "multiple priority labels"
    if issue.get("assignees"):
        return "assigned"
    if blocked:
        numbers = sorted(blocked) if isinstance(blocked, (list, tuple, set)) else []
        return "blocked by an open issue" + "".join(f" #{n}" for n in numbers)
    if linked_pr:
        return "already referenced by an open PR"
    if changed and overlaps(issue_paths(issue, for_overlap=True), changed):
        return "files overlap an open PR"
    paths = issue_paths(issue)
    if not paths:
        return "no repository paths in issue body"
    if repair:
        return repair_reason(issue, labels, paths)
    if builder:
        text = issue.get("title", "") + "\n" + (issue.get("body") or "")
        if not re.search(r"\b(dataset|endpoint)\b", text, re.IGNORECASE) or not any(
                p.startswith(("src/fetchers/", "src/parsers/field_maps/", "src/store/analytical/"))
                for p in paths):
            return "outside Builder dataset/API scope"
    return None


WAIT_MARKER = "<!-- builder:awaiting-evidence -->"


def waiting_for_evidence(timeline):
    # Do not keep spending the weekly slot on an unchanged repair request.
    events = [e for e in timeline if e.get("event") == "commented"]
    markers = [e["created_at"] for e in events if (e.get("user") or {}).get("login") == "github-actions[bot]"
               and (e.get("body") or "").startswith(WAIT_MARKER)]
    if not markers:
        return False
    return not any(e.get("author_association") in {"OWNER", "MEMBER", "COLLABORATOR"}
                   and e["created_at"] > max(markers) and (e.get("body") or "").strip()
                   for e in events)


def queue(repo, *, builder=False, repair=False):
    pulls = pages(repo, "pulls?state=open")
    if builder or repair:
        agent_prs = [pr for pr in pulls if any(label["name"].startswith("agent:")
                                             for label in pr.get("labels", []))]
        if len(agent_prs) >= 3 or any(any(label["name"] == "agent:builder"
                                        for label in pr.get("labels", [])) for pr in pulls):
            return {"eligible": [], "skipped": [{"number": None,
                    "reason": "agent PR budget full or an existing Builder PR needs review/repair"}]}
    changed = [f["filename"] for pr in pulls
               for f in pages(repo, f"pulls/{pr['number']}/files")]
    issues = pages(repo, "issues?state=open&labels=ready-for-agent&sort=created&direction=asc")
    eligible, skipped = [], []
    def order(row):
        priority = min((PRIORITY.get(label["name"], 3) for label in row.get("labels", [])), default=3)
        return priority, row["created_at"], row["number"]
    for issue in sorted(issues, key=order):
        if "pull_request" in issue:
            continue
        reason = skip_reason(issue, changed=changed, builder=builder, repair=repair)
        if reason is None:
            # Either source blocks: the dependency API, or a `Blocked by: #n` body line
            # naming an issue that is still open (#1084).
            blocked = {i["number"] for i in pages(
                repo, f"issues/{issue['number']}/dependencies/blocked_by") if i["state"] == "open"}
            blocked.update(n for n in body_blockers(issue)
                           if gh(repo, f"issues/{n}")["state"] == "open")
            timeline = pages(repo, f"issues/{issue['number']}/timeline")
            linked = any((event.get("source") or {}).get("issue", {}).get("pull_request")
                         and event["source"]["issue"].get("state") == "open"
                         for event in timeline)
            reason = skip_reason(issue, blocked=blocked, linked_pr=linked,
                                 changed=changed, builder=builder, repair=repair)
            if repair and not reason and waiting_for_evidence(timeline):
                reason = "waiting for a maintainer comment after an inconclusive repair"
        if reason:
            skipped.append({"number": issue["number"], "reason": reason})
        else:
            eligible.append(issue)
    return {"eligible": eligible, "skipped": skipped}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default="PedroDnT/SILO-BZ")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--builder", action="store_true", help="manual dataset/API queue")
    scope.add_argument("--repair", action="store_true", help="scheduled maintenance queue")
    parser.add_argument("--summary", action="store_true", help="omit all free text and issue bodies")
    args = parser.parse_args()
    result = queue(args.repo, builder=args.builder, repair=args.repair)
    if args.summary:
        result["eligible"] = [issue["number"] for issue in result["eligible"]]
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

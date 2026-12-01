---
name: ship
description: Ship the current SILO-BZ branch. Run the tests, write the docs, push, open a ready PR, wait for the Codex review on risky paths, fix red CI (3 rounds at most) and turn on auto-merge unless a gate file changed. Use when the work on a branch is done, or when the owner says "ship it".
---

The one place that says how a branch becomes a merged PR. `/orchestrate`
subagents run it too. Rules: root `AGENTS.md`. GitHub is REST only
(`gh api repos/PedroDnT/SILO-BZ/...`).

Inputs, from the caller or the session: the issue `<n>` (if any), the branch, and
an origin label (`agent:orchestrator` for an orchestrate subagent, none otherwise).

## Steps

1. **Check the branch.** It is not `main`. Its PR is not merged
   (`gh api 'repos/PedroDnT/SILO-BZ/pulls?state=all&head=PedroDnT:<branch>'`).
   Commit the work. Do not push yet.
2. **Tests.** Run `.venv/bin/python -m pytest tests/ -q` (in a worktree, first
   `ln -s /home/user/SILO-BZ/.venv .venv`). They must be green before a push.
3. **Docs.** Add the changelog fragment
   `docs/planning/changelog.d/<date>_<branch with / as ->.md`, one row, with any
   `|` escaped as `\|`. Edit the `docs/architecture/` page that the pre-push hook
   names, or add a `No-architecture-change: <reason>` trailer.
4. **Push and open the PR**, ready for review, never a draft:
   `gh api -X POST repos/PedroDnT/SILO-BZ/pulls -f head=<branch> -f base=main -f title=... -f body=...`.
   Body: what changed, `Closes #<n>` if the PR does the whole issue, else
   `Refs #<n>`, the verification, any provenance block the caller gives, and the
   attribution lines your environment specifies. Then assign `PedroDnT`.
5. **Label it** with the origin label, if there is one:
   `gh api -X POST repos/PedroDnT/SILO-BZ/issues/<pr>/labels -f 'labels[]=<label>'`.
6. **Gate files.** Run
   `git diff --name-only origin/main... | python3 scripts/gate_files.py`.
   Any output means the owner merges by hand: say so in the PR body and never turn
   on auto-merge.
7. **Codex review.** Wait 60 s, then look for the check run `codex review` on the
   head commit (`gh api repos/PedroDnT/SILO-BZ/commits/<sha>/check-runs`). No such
   check means the PR touches no risky path: go to step 8. Otherwise wait for it
   to finish, then read the PR comment that starts with `<!-- codex-review -->`.
   - `Verdict: OK`: go on.
   - `Verdict: BLOCKING`: fix each `[P0]` and `[P1]` finding that is right, and
     push. Ask once for a new review:
     `gh api -X POST repos/PedroDnT/SILO-BZ/actions/workflows/codex_review.yml/dispatches -f ref=main -f 'inputs[pr]=<pr>'`.
     A finding you think is wrong gets a reply comment that says why. If the
     second review still blocks, comment on the PR what is left, keep auto-merge
     off, and stop.
   - The review failed to run: say so in the hand-back, and go on.
8. **CI.** Wait for the check runs on the head commit. Red: fix and push, at most
   3 rounds. After the third red, comment on the issue (or the PR) what failed and
   why, leave the PR open, and stop.
9. **Auto-merge.** Only when CI is green, the Codex verdict is OK or no review
   ran, and step 6 found no gate file:
   `gh api -X PUT repos/PedroDnT/SILO-BZ/pulls/<pr>/ccr/auto_merge -f merge_method=squash`.
   HTTP 422 "Pull request is in clean status" means every check already passed, so
   GitHub has nothing to wait for (#1264). Do not merge. Comment on the PR
   "Green, auto-merge refused (clean status): owner merges." and hand back
   "green: owner merges".
10. **Hand back:** PR number, CI result, Codex verdict, fix rounds, auto-merge on,
    "gate files: owner merges" or "green: owner merges", and anything you found and
    left alone.

Never merge a PR yourself, deploy, or write to the database.

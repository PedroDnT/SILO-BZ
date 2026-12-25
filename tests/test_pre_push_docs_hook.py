"""The pre-push docs check: every merge carries its own planning and README update.

`docs/planning/CHANGELOG.md` is "one row per merged branch", and until
2026-09-26 that was a convention only. Four of the thirty PRs merged before
this file (#292, #302, #303, #304) carried no row, and README.md changed in five
of the thirty while the facts it states kept moving. PRs here auto-merge on
green, so the last moment to put the docs in is before the push that publishes
the branch. That is where `.claude/hooks/pre-push-docs.sh` sits: a PreToolUse
hook on `git push` in `.claude/settings.json`.

Its contract, pinned below:

* no CHANGELOG row on the branch -> the push is denied, every time, until the
  row lands or a commit carries a `No-changelog: <reason>` trailer;
* a row main had at the merge base missing from HEAD, word for word -> the
  push is denied, every time, until the row is back or a commit carries a
  `Changelog-removes: <reason>` trailer. On 2026-09-26 GitHub's update of
  #322's branch from main dropped #324's and #325's rows, and the PR merged
  green. `.github/workflows/test.yml` runs the same comparison on pull
  requests, for the merges this hook never sees;
* README.md untouched -> the push is denied ONCE per branch with a staleness
  checklist (README, planning index, OPEN_ITEMS); the next push goes through,
  so the check costs one round trip, never a loop;
* a change to the files one of the four docs/architecture/ pages describes ->
  the push is denied, every time, until that page is edited in place or a
  commit carries a `No-architecture-change: <reason>` trailer; an edited page
  over its size cap is denied until it is trimmed;
* the push is judged in the directory it runs in, which a leading `cd <dir>`
  or `git -C <dir>` names (#1109), parsed by the same helper as the
  merged-branch check, `.claude/hooks/lib/git-push.sh`;
* anything it cannot judge (not a push, a branch delete, `main`, nothing
  changed, another repository) passes. The hook guards docs; it must never be
  what blocks an unrelated command. A skip it did not expect is shown to the
  user, not swallowed.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude/hooks/pre-push-docs.sh"
SETTINGS = ROOT / ".claude/settings.json"
WORKFLOW = ROOT / ".github/workflows/test.yml"

pytestmark = pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("bash", "git", "jq")),
    reason="needs bash, git and jq",
)

BRANCH = "claude/some-feature"
HEADER = "| Date | Branch | Change |\n| --- | --- | --- |\n"
ROW = HEADER + f"| 2026-09-26 | {BRANCH} | **A change.** Why it matters. |\n"
# Two rows another branch lands on main first, as #324 and #325 did.
THEIRS = ["| 2026-09-26 | claude/other | **Catalog v40: a new endpoint.** Why. |",
          "| 2026-09-26 | claude/other | **Slice 1 is built.** Why. |"]
RESTORED = ROW + "".join(f"{row}\n" for row in THEIRS)
README = {"README.md": "# SILO\nA new fact.\n"}  # keeps the README check out of the way
# A git hook running this suite would leak GIT_DIR / GIT_INDEX_FILE into the
# scratch repositories below.
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
        cwd=repo, env={**ENV, **(env or {})}, check=True, capture_output=True, text=True,
    ).stdout


def commit(repo: Path, files: dict[str, str], message: str = "change",
           date: str | None = None) -> None:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    dated = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else None
    git(repo, "commit", "-q", "-m", message, env=dated)


def make_repo(path: Path) -> Path:
    """A clone whose origin/main is its first commit, on a fresh branch."""
    git(path, "init", "-q", "-b", "main")
    commit(path, {
        "README.md": "# SILO\n",
        "docs/planning/CHANGELOG.md": HEADER,
        "docs/planning/README.md": "# Planning\n",
        "docs/planning/AGENTS.md": "# Agents\n",
        "src/app.py": "x = 1\n",
    }, "initial")
    git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(path, "checkout", "-q", "-b", BRANCH)
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


def run_hook(repo: Path, command: str = f"git push -u origin {BRANCH}",
             project: Path | None = None, hook: Path = HOOK,
             cwd: Path | None = None) -> dict | None:
    """Run the hook as Claude Code does. None means the push goes through.
    `cwd` is the payload's starting directory, `repo` by default."""
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
               "tool_input": {"command": command}, "cwd": str(cwd or repo)}
    env = {**ENV, "CLAUDE_PROJECT_DIR": str(project or repo)}
    out = subprocess.run(["bash", str(hook)], input=json.dumps(payload), env=env,
                         check=True, capture_output=True, text=True)
    return json.loads(out.stdout) if out.stdout.strip() else None


def advance_main(repo: Path, changelog: str) -> None:
    """Another branch merges first: main gains rows this branch does not have."""
    git(repo, "checkout", "-q", "main")
    commit(repo, {"docs/planning/CHANGELOG.md": changelog}, "another branch merges")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", BRANCH)


def merge_main_keeping_our_changelog(repo: Path) -> None:
    """#322's shape: the branch has its row, main gains two, and the merge of
    main into the branch keeps the branch's side of the CHANGELOG conflict."""
    commit(repo, {"src/app.py": "x = 2\n", "docs/planning/CHANGELOG.md": ROW, **README})
    advance_main(repo, HEADER + "".join(f"{row}\n" for row in THEIRS))
    git(repo, "merge", "-q", "--no-edit", "-X", "ours", "main")


def denied(result: dict | None) -> str:
    assert result is not None, "expected the push to be held"
    decision = result["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    return decision["permissionDecisionReason"]


def test_a_branch_without_a_changelog_row_is_held_until_it_has_one(repo):
    commit(repo, {"src/app.py": "x = 2\n"})
    first = denied(run_hook(repo))
    assert "No CHANGELOG row" in first and f"| {BRANCH} |" in first
    # Required, not merely suggested: the next push is held again.
    assert "No CHANGELOG row" in denied(run_hook(repo))
    commit(repo, {"docs/planning/CHANGELOG.md": ROW})
    assert run_hook(repo) is None


def test_the_readme_check_is_asked_once_per_branch(repo):
    commit(repo, {"src/app.py": "x = 2\n", "docs/planning/CHANGELOG.md": ROW})
    reason = denied(run_hook(repo))
    assert "No CHANGELOG row" not in reason
    for doc in ("README.md", "docs/planning/README.md", "docs/planning/OPEN_ITEMS.md"):
        assert doc in reason
    assert run_hook(repo) is None


def test_a_branch_that_updates_the_readme_is_not_asked(repo):
    commit(repo, {"src/app.py": "x = 2\n", "docs/planning/CHANGELOG.md": ROW,
                  "README.md": "# SILO\nA new fact.\n"})
    assert run_hook(repo) is None


def test_a_no_changelog_trailer_stands_in_for_the_row(repo):
    commit(repo, {"docs/planning/COMPETITIVE_GAPS.md": "gaps\n"},
           "Update the landscape\n\nNo-changelog: the Scout edits COMPETITIVE_GAPS.md only")
    assert "No CHANGELOG row" not in denied(run_hook(repo))
    assert run_hook(repo) is None


def test_a_merge_that_drops_rows_main_had_is_held_until_they_are_back(repo):
    merge_main_keeping_our_changelog(repo)
    reason = denied(run_hook(repo))
    assert "CHANGELOG rows dropped" in reason and "no longer has 2 row(s)" in reason
    assert all(row in reason for row in THEIRS)
    assert f"| {BRANCH} |" not in reason  # its own row is not the missing one
    # Required, not merely suggested: the next push is held again.
    assert "CHANGELOG rows dropped" in denied(run_hook(repo))
    commit(repo, {"docs/planning/CHANGELOG.md": RESTORED})
    assert run_hook(repo) is None


def test_the_dropped_rows_are_named_briefly(repo):
    long_rows = [f"| 2026-09-2{i} | claude/b{i} | **Row {i}.** {'why ' * 60}|"
                 for i in range(9, 2, -1)]
    advance_main(repo, HEADER + "".join(f"{row}\n" for row in long_rows))
    git(repo, "merge", "-q", "--ff-only", "main")
    commit(repo, {"docs/planning/CHANGELOG.md": ROW, **README})
    reason = denied(run_hook(repo))
    assert "no longer has 7 row(s)" in reason and "…and 2 more" in reason
    named = [line for line in reason.splitlines() if line.startswith("| 20")]
    assert named == [row[:200] + "…" for row in long_rows[:5]]


def test_a_branch_behind_main_is_not_blamed_for_rows_it_never_had(repo):
    """The comparison is with the merge base, not origin/main's tip. Every merge
    adds a row to main, so comparing with the tip would hold every push from a
    branch that is behind main, and send it off to merge main, the very step
    that drops rows."""
    commit(repo, {"src/app.py": "x = 2\n", "docs/planning/CHANGELOG.md": ROW, **README})
    advance_main(repo, HEADER + "".join(f"{row}\n" for row in THEIRS))
    assert run_hook(repo) is None


def test_a_changelog_removes_trailer_lets_a_deliberate_removal_through(repo):
    """#318 removed a stale duplicate row on purpose. A trailer says so."""
    advance_main(repo, HEADER + "".join(f"{row}\n" for row in THEIRS))
    git(repo, "merge", "-q", "--ff-only", "main")
    commit(repo, {"docs/planning/CHANGELOG.md": ROW + f"{THEIRS[0]}\n", **README})
    assert THEIRS[1] in denied(run_hook(repo))
    commit(repo, {"src/app.py": "x = 2\n"},
           "Say why the row goes\n\nChangelog-removes: a stale duplicate of a later row")
    assert run_hook(repo) is None


@pytest.mark.parametrize("trailer", ["Changelog-removes:", "Changelog-removes:   ",
                                     "No-changelog: docs only"])
def test_an_empty_trailer_or_no_changelog_does_not_excuse_a_dropped_row(repo, trailer):
    advance_main(repo, HEADER + "".join(f"{row}\n" for row in THEIRS))
    git(repo, "merge", "-q", "--ff-only", "main")
    commit(repo, {"docs/planning/CHANGELOG.md": ROW + f"{THEIRS[0]}\n", **README},
           f"Drop a row\n\n{trailer}")
    assert THEIRS[1] in denied(run_hook(repo))


def test_a_trailer_on_a_main_commit_does_not_excuse_this_branch(repo):
    """Only this branch's own commits speak for it. #318's trailer is on main now."""
    git(repo, "checkout", "-q", "main")
    commit(repo, {"docs/planning/CHANGELOG.md": HEADER + "".join(f"{row}\n" for row in THEIRS)},
           "Main's cleanup\n\nChangelog-removes: a stale duplicate")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", BRANCH)
    git(repo, "merge", "-q", "--ff-only", "main")
    commit(repo, {"docs/planning/CHANGELOG.md": ROW + f"{THEIRS[0]}\n", **README})
    assert THEIRS[1] in denied(run_hook(repo))


def test_every_merge_base_counts_in_a_criss_cross_history(repo):
    """Main merges the branch (a PR) while the branch merges an older main and
    keeps its own side, dropping main's row. HEAD and origin/main then have two
    merge bases, and `git merge-base` names only the newer one, which never had
    main's row. The dates fix which one it names."""
    mains = "| 2026-09-25 | claude/other | **Main's row.** Why. |\n"
    ours = f"| 2026-09-26 | {BRANCH} | **The branch's row.** Why. |\n"
    git(repo, "checkout", "-q", "main")
    commit(repo, {"docs/planning/CHANGELOG.md": HEADER + mains}, "main's row",
           date="2026-09-25T10:00:00")
    old_main = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", BRANCH)
    commit(repo, {"docs/planning/CHANGELOG.md": HEADER + ours, **README}, "the branch's row",
           date="2026-09-25T11:00:00")
    pr_head = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "main")  # the PR merges, and main keeps both rows
    git(repo, "merge", "-q", "--no-edit", "-X", "ours", pr_head)
    commit(repo, {"docs/planning/CHANGELOG.md": HEADER + ours + mains}, "keep both rows")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", BRANCH)  # the branch merges the older main, keeping its side
    git(repo, "merge", "-q", "--no-edit", "-X", "ours", old_main)
    commit(repo, {"docs/planning/CHANGELOG.md":
                  HEADER + f"| 2026-09-26 | {BRANCH} | **More work.** Why. |\n" + ours,
                  "README.md": "# SILO\nAnother fact.\n"})
    assert git(repo, "merge-base", "HEAD", "origin/main").strip() == pr_head
    reason = denied(run_hook(repo))
    assert "CHANGELOG rows dropped" in reason and mains.strip() in reason


def test_a_no_changelog_trailer_on_a_main_commit_does_not_excuse_this_branch(repo):
    """The same criss-cross shape: the branch's first PR merged, then the branch
    merged an older main whose commit carries `No-changelog:`. With the named
    merge base, `$base..HEAD` holds that main commit; its trailer is main's."""
    git(repo, "checkout", "-q", "main")
    commit(repo, {"src/other.py": "y = 1\n"}, "main's work\n\nNo-changelog: main's own reason",
           date="2026-09-25T10:00:00")
    old_main = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", BRANCH)
    commit(repo, {"src/app.py": "x = 2\n", "docs/planning/CHANGELOG.md": ROW, **README},
           "the branch's first PR", date="2026-09-25T11:00:00")
    pr_head = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "main")  # the first PR merges
    git(repo, "merge", "-q", "--no-edit", pr_head)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", BRANCH)  # the branch merges the older main and keeps working
    git(repo, "merge", "-q", "--no-edit", old_main)
    commit(repo, {"src/app.py": "x = 3\n", "README.md": "# SILO\nAnother fact.\n"})
    assert git(repo, "merge-base", "HEAD", "origin/main").strip() == pr_head
    assert "No CHANGELOG row" in denied(run_hook(repo))


COMPARISON ="dropped=$(grep -vxFf <(rows HEAD) <(base_rows))"


def test_the_dropped_row_test_fails_without_the_comparison(repo, tmp_path_factory):
    """Mutation check: with the comparison disabled, the merge that drops rows
    goes through. The deny pinned above comes from the comparison, not from
    anything else the hook checks."""
    source = HOOK.read_text(encoding="utf-8")
    assert source.count(COMPARISON) == 1, "the comparison changed; update COMPARISON"
    hooks = tmp_path_factory.mktemp("mutant")
    shutil.copytree(HOOK.parent / "lib", hooks / "lib")  # the shared push parser
    mutant = hooks / "pre-push-docs.sh"
    mutant.write_text(source.replace(COMPARISON, 'dropped=""'), encoding="utf-8")
    merge_main_keeping_our_changelog(repo)
    assert run_hook(repo, hook=mutant) is None
    assert "CHANGELOG rows dropped" in denied(run_hook(repo))


CI_STEP = "No CHANGELOG row dropped against the base branch"


def ci_step() -> dict:
    yaml = pytest.importorskip("yaml")
    spec = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return next(step for step in spec["jobs"]["pytest"]["steps"]
                if step.get("name") == CI_STEP)


def run_ci_step(repo: Path, runner: Path,
                fetch_from: Path | None = None) -> subprocess.CompletedProcess:
    """Run the test.yml step where actions/checkout leaves a pull request:
    detached on GitHub's merge of the branch into main, one commit deep."""
    git(repo, "checkout", "-q", "-b", "pull-merge", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", BRANCH)
    git(repo, "update-ref", "refs/pull/1/merge", "HEAD")
    git(repo, "checkout", "-q", BRANCH)
    git(runner, "init", "-q")
    git(runner, "remote", "add", "origin", repo.as_uri())
    git(runner, "fetch", "-q", "--no-tags", "--depth=1", "origin",
        "+refs/pull/1/merge:refs/remotes/pull/1/merge")
    git(runner, "checkout", "-q", "--detach", "refs/remotes/pull/1/merge")
    if fetch_from:
        git(runner, "remote", "set-url", "origin", fetch_from.as_uri())
    return subprocess.run(["bash", "-e", "-c", ci_step()["run"]], cwd=runner,
                          env={**ENV, "BASE_REF": "main"}, capture_output=True, text=True)


def test_ci_runs_the_comparison_on_pull_requests():
    """A PR's pytest job, so it gates whatever already gates that job."""
    step = ci_step()
    assert step["if"] == "github.event_name == 'pull_request'"
    assert step["env"] == {"BASE_REF": "${{ github.base_ref }}"}


@pytest.mark.parametrize("trailer", [None, "Changelog-removes:", "No-changelog: docs only"])
def test_ci_fails_a_pull_request_that_drops_rows_main_had(repo, tmp_path_factory, trailer):
    merge_main_keeping_our_changelog(repo)
    if trailer:
        commit(repo, {"src/app.py": "x = 3\n"}, f"Drop two rows\n\n{trailer}")
    result = run_ci_step(repo, tmp_path_factory.mktemp("runner"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "::error file=docs/planning/CHANGELOG.md::2 CHANGELOG row(s)" in result.stdout
    assert all(row in result.stdout for row in THEIRS)


def test_ci_fails_when_it_cannot_fetch_the_base(repo, tmp_path_factory):
    """A comparison that could not run is a failure, never a pass."""
    merge_main_keeping_our_changelog(repo)
    runner = tmp_path_factory.mktemp("runner")
    result = run_ci_step(repo, runner, fetch_from=runner / "no-such-remote")
    assert result.returncode != 0 and "Every CHANGELOG row" not in result.stdout


@pytest.mark.parametrize("fix", ["restore the rows", "Changelog-removes trailer"])
def test_ci_passes_once_the_rows_are_back_or_the_removal_is_declared(
        repo, tmp_path_factory, fix):
    merge_main_keeping_our_changelog(repo)
    if fix == "restore the rows":
        commit(repo, {"docs/planning/CHANGELOG.md": RESTORED})
    else:
        commit(repo, {"src/app.py": "x = 3\n"},
               "Drop two rows\n\nChangelog-removes: superseded by a later row")
    result = run_ci_step(repo, tmp_path_factory.mktemp("runner"))
    assert result.returncode == 0, result.stdout + result.stderr


def test_an_edited_planning_doc_points_at_its_index_row(repo):
    commit(repo, {"docs/planning/AGENTS.md": "# Agents\nchanged\n",
                  "docs/planning/CHANGELOG.md": ROW})
    assert "This branch edits AGENTS.md" in denied(run_hook(repo))


def test_a_push_inside_a_compound_command_is_checked(repo):
    commit(repo, {"src/app.py": "x = 2\n"})
    reason = denied(run_hook(repo, f"pytest -q && git push -u origin {BRANCH}"))
    assert "No CHANGELOG row" in reason


def worktree_of(repo: Path, tmp_path_factory) -> Path:
    """The orchestrator's shape (#1109): the primary checkout back on `main`,
    the branch checked out in a worktree that the push names."""
    wt = tmp_path_factory.mktemp("wt") / "branch"
    git(repo, "checkout", "-q", "main")
    git(repo, "worktree", "add", "-q", str(wt), BRANCH)
    return wt


@pytest.mark.parametrize("form", ["cd {wt} && git push -u origin {branch}",
                                  "git -C {wt} push -u origin {branch}",
                                  "cd {wt}; git push"])
def test_a_push_from_another_directory_is_checked_there(repo, tmp_path_factory, form):
    """Until #1109 the hook read the branch from the payload `cwd` only, so a
    worktree push written as `cd <wt> && git push` or `git -C <wt> push` from
    a session on `main` went through with no changelog row."""
    commit(repo, {"src/app.py": "x = 2\n"})
    wt = worktree_of(repo, tmp_path_factory)
    command = form.format(wt=wt, branch=BRANCH)
    assert "No CHANGELOG row" in denied(run_hook(repo, command))
    commit(wt, {"docs/planning/CHANGELOG.md": ROW, **README})
    assert run_hook(repo, command) is None


def test_a_relative_cd_is_resolved_against_the_payload_cwd(repo, tmp_path_factory):
    commit(repo, {"src/app.py": "x = 2\n"})
    wt = worktree_of(repo, tmp_path_factory)
    reason = denied(run_hook(repo, "cd branch && git push", cwd=wt.parent))
    assert "No CHANGELOG row" in reason


def test_a_push_from_the_main_checkout_still_passes(repo, tmp_path_factory):
    wt = worktree_of(repo, tmp_path_factory)
    commit(wt, {"src/app.py": "x = 2\n"})
    assert run_hook(wt, f"cd {repo} && git push origin main") is None


def test_a_directory_it_cannot_enter_is_shown_as_a_skip(repo):
    commit(repo, {"src/app.py": "x = 2\n"})
    for command in ('cd "$WT" && git push', "git -C /no/such/dir push"):
        assert run_hook(repo, command) == {
            "systemMessage": "docs check skipped: cannot tell which directory the push runs in"}


def test_a_heredoc_that_mentions_a_push_is_not_one(repo):
    commit(repo, {"src/app.py": "x = 2\n"})
    command = "gh issue create --body-file - <<'EOF'\ngit push -u origin x\nEOF\n"
    assert run_hook(repo, command) is None


def test_follow_tags_still_publishes_the_branch(repo):
    commit(repo, {"src/app.py": "x = 2\n"})
    assert "No CHANGELOG row" in denied(run_hook(repo, "git push --follow-tags"))


@pytest.mark.parametrize("command", [
    "git status",
    "git log --grep push",
    f"git push origin --delete {BRANCH}",
    f"git push origin :{BRANCH}",
    "git push --tags",
])
def test_commands_that_publish_no_branch_content_pass(repo, command):
    commit(repo, {"src/app.py": "x = 2\n"})
    assert run_hook(repo, command) is None


def test_main_and_an_unchanged_branch_pass(repo):
    assert run_hook(repo) is None
    git(repo, "checkout", "-q", "main")
    commit(repo, {"src/app.py": "x = 2\n"})
    assert run_hook(repo, "git push origin main") is None


def test_a_push_in_another_repository_passes(repo, tmp_path_factory):
    other = make_repo(tmp_path_factory.mktemp("other"))
    commit(other, {"src/app.py": "x = 2\n"})
    assert run_hook(other, project=repo) is None


def test_a_skip_it_did_not_expect_is_shown_not_swallowed(repo):
    commit(repo, {"src/app.py": "x = 2\n"})
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    result = run_hook(repo)
    assert result == {"systemMessage": "docs check skipped: no origin/main in this clone"}


def test_the_hook_is_wired_to_git_push():
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    handlers = [handler for group in settings["hooks"]["PreToolUse"]
                if group["matcher"] == "Bash" for handler in group["hooks"]]
    wired = [h for h in handlers if "pre-push-docs.sh" in h["command"]]
    assert len(wired) == 1 and wired[0]["if"] == "Bash(git push *)"


def test_no_edit_hook_runs_prettier():
    """Prettier pads every row of a markdown table to the widest cell. It
    rewrote whole tables on every edit and pushed DECISIONS.md over its size
    cap, so the owner removed the hook (#944)."""
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    commands = [handler["command"] for group in settings["hooks"]["PostToolUse"]
                for handler in group["hooks"]]
    assert not [c for c in commands if "prettier" in c]


# The four architecture pages (docs/architecture/) describe structure. A change
# to the files a page owns must edit that page in place, and an edited page must
# stay short. The map is narrow on purpose: a new dataset, or a workflow tweak
# that touches no schedule, concurrency or job order, is not held.
READY = {"docs/planning/CHANGELOG.md": ROW, **README}  # keeps the other checks quiet
WORKFLOW_FILE = ".github/workflows/daily_ingest.yml"


def land_on_main(repo: Path, files: dict[str, str]) -> None:
    """The files exist on main already, so the branch only edits them."""
    commit(repo, files, "already on main")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_a_change_to_a_pages_files_is_held_until_the_page_is_edited(repo):
    commit(repo, {"src/pipeline/run_daily.py": "x = 2\n", **READY})
    reason = denied(run_hook(repo))
    assert "docs/architecture/DATA_FLOW.md is not updated" in reason
    assert "src/pipeline/run_daily.py" in reason and "no dated entry" in reason
    # Required, not merely suggested: the next push is held again.
    assert "DATA_FLOW.md is not updated" in denied(run_hook(repo))
    commit(repo, {"docs/architecture/DATA_FLOW.md": "# Data flow\nOne stage fewer.\n"})
    assert run_hook(repo) is None


def test_editing_one_page_does_not_excuse_another(repo):
    commit(repo, {"src/pipeline/run_daily.py": "x = 2\n", "vercel.json": "{}\n",
                  "docs/architecture/DATA_FLOW.md": "# Data flow\n", **READY})
    reason = denied(run_hook(repo))
    assert "OPERATIONS.md is not updated" in reason and "DATA_FLOW.md is not" not in reason


@pytest.mark.parametrize("path", ["src/app.py", "src/fetchers/new_fetcher.py",
                                  "src/parsers/field_maps/new_map.py",
                                  "tests/test_x.py", "dashboard/pages/fi.md"])
def test_a_change_no_page_describes_is_not_held(repo, path):
    commit(repo, {path: "x = 2\n", **READY})
    assert run_hook(repo) is None


def test_a_workflow_tweak_that_leaves_the_schedule_alone_is_not_held(repo):
    land_on_main(repo, {WORKFLOW_FILE: "on:\n  schedule:\n    - cron: '0 6 * * *'\njobs:\n  a:\n    steps:\n      - run: echo 1\n"})
    commit(repo, {WORKFLOW_FILE: "on:\n  schedule:\n    - cron: '0 6 * * *'\njobs:\n  a:\n    steps:\n      - run: echo 2\n", **READY})
    assert run_hook(repo) is None


@pytest.mark.parametrize("edit", ["cron: '0 7 * * *'", "concurrency:", "needs: [b]", "if: always()"])
def test_a_workflow_change_to_the_schedule_or_job_order_is_held(repo, edit):
    land_on_main(repo, {WORKFLOW_FILE: "jobs:\n  a:\n    steps:\n      - run: echo 1\n"})
    commit(repo, {WORKFLOW_FILE: f"jobs:\n  a:\n    {edit}\n    steps:\n      - run: echo 1\n", **READY})
    assert "OPERATIONS.md is not updated" in denied(run_hook(repo))


def test_a_new_workflow_is_held(repo):
    commit(repo, {WORKFLOW_FILE: "jobs: {}\n", **READY})
    assert "OPERATIONS.md is not updated" in denied(run_hook(repo))


def test_a_new_materialized_view_is_held_but_a_plain_view_is_not(repo):
    commit(repo, {"src/store/analytical/29_x.sql": "CREATE OR REPLACE VIEW v AS SELECT 1;\n", **READY})
    assert run_hook(repo) is None
    commit(repo, {"src/store/analytical/30_y.sql": "CREATE MATERIALIZED VIEW m AS SELECT 1;\n"})
    assert "DATA_FLOW.md is not updated" in denied(run_hook(repo))


def test_a_migration_that_adds_a_table_is_held(repo):
    commit(repo, {"src/store/migrations/76_x.sql":
                  "CREATE TABLE IF NOT EXISTS rj_x (id int);\n", **READY})
    reason = denied(run_hook(repo))
    assert "DATA_FLOW.md is not updated" in reason and "(a new table)" in reason
    commit(repo, {"docs/architecture/DATA_FLOW.md": "# Data flow\nrj_x lands.\n"})
    assert run_hook(repo) is None


@pytest.mark.parametrize("sql", [
    "ALTER TABLE t ADD COLUMN c int;\n",
    "-- Mirrored in schema.sql (CREATE TABLE body plus the same ALTER).\n",
    "CREATE TABLE IF NOT EXISTS t_2027 PARTITION OF t FOR VALUES FROM (1) TO (2);\n",
])
def test_a_migration_that_adds_no_table_is_not_held(repo, sql):
    commit(repo, {"src/store/migrations/76_x.sql": sql, **READY})
    assert run_hook(repo) is None


def test_a_new_table_outside_the_migrations_is_not_held(repo):
    commit(repo, {"src/store/analytical/31_z.sql": "CREATE TABLE z (id int);\n", **READY})
    assert run_hook(repo) is None


@pytest.mark.parametrize("path,page", [
    ("src/store/pg_client.py", "SYSTEM"), ("supabase/functions/silo-mcp-v2/tools.ts", "SYSTEM"),
    ("serve/app.py", "DATA_FLOW"), ("scripts/apply_analytical.sh", "DATA_FLOW"),
    ("vercel.json", "OPERATIONS"), ("scripts/promote_dashboard.sh", "OPERATIONS"),
    ("docs/adr/0002-x.md", "DECISIONS"),
    ("src/portfolio/engine.py", "SYSTEM"), ("deploy/cloudflare/worker/src/index.ts", "SYSTEM"),
])
def test_each_page_owns_its_files(repo, path, page):
    commit(repo, {path: "x\n", **READY})
    assert f"docs/architecture/{page}.md is not updated" in denied(run_hook(repo))


def test_a_no_architecture_change_trailer_stands_in_for_the_edit(repo):
    commit(repo, {"src/pipeline/run_daily.py": "x = 2\n", **READY},
           "tidy\n\nNo-architecture-change: only a log line moved")
    assert run_hook(repo) is None


def test_an_empty_trailer_does_not_excuse_the_edit(repo):
    commit(repo, {"src/pipeline/run_daily.py": "x = 2\n", **READY},
           "tidy\n\nNo-architecture-change:")
    assert "DATA_FLOW.md is not updated" in denied(run_hook(repo))


def test_a_page_over_its_cap_is_held_until_it_is_trimmed(repo):
    commit(repo, {"docs/architecture/SYSTEM.md": "# System\n" + "x" * 4200 + "\n", **READY})
    reason = denied(run_hook(repo))
    assert "SYSTEM.md is" in reason and "cap is 4096" in reason
    commit(repo, {"docs/architecture/SYSTEM.md": "# System\n" + "x" * 500 + "\n"})
    assert run_hook(repo) is None


def test_decisions_has_a_larger_cap_because_it_is_a_table(repo):
    commit(repo, {"docs/architecture/DECISIONS.md": "# D\n" + "x" * 4600 + "\n", **READY})
    assert run_hook(repo) is None


def test_the_shipped_pages_are_under_their_caps():
    for page, cap in (("SYSTEM", 4096), ("DATA_FLOW", 4096), ("OPERATIONS", 4096), ("DECISIONS", 5120)):
        assert (ROOT / f"docs/architecture/{page}.md").stat().st_size <= cap, page


def test_a_top_level_concurrency_key_at_column_zero_is_held(repo):
    land_on_main(repo, {WORKFLOW_FILE: "jobs: {}\n"})
    commit(repo, {WORKFLOW_FILE: "concurrency:\n  group: g\njobs: {}\n", **READY})
    assert "OPERATIONS.md is not updated" in denied(run_hook(repo))


def test_a_pure_move_of_a_pages_file_is_not_held(repo):
    land_on_main(repo, {"docs/security/enable_rls.sql": "-- rls\n"})
    git(repo, "mv", "docs/security/enable_rls.sql", "docs/enable_rls.sql")
    commit(repo, dict(READY), "move")
    assert run_hook(repo) is None


# `docs/planning/CHANGELOG.md` keeps the newest rows; the older ones are rolled,
# unchanged, into frozen files under `docs/archive/changelog/` (scripts/roll_changelog.py).
# "Every row main had is still here, word for word" therefore reads every one of
# those files: moving a row between them is not a drop, and deleting or rewording
# one is, wherever it sat.
ARCHIVE = "docs/archive/changelog/2026-09-26_to_2026-09-26.md"


def start_from_main_with(repo: Path, files: dict[str, str]) -> None:
    """Main already has `files`; the branch is cut from that commit."""
    git(repo, "checkout", "-q", "main")
    commit(repo, files, "main has these")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "-B", BRANCH, "main")


def archived(*rows: str) -> str:
    return HEADER + "".join(f"{row}\n" for row in rows)


def test_rows_moved_into_the_archive_are_not_dropped(repo):
    start_from_main_with(repo, {"docs/planning/CHANGELOG.md": archived(*THEIRS)})
    commit(repo, {"docs/planning/CHANGELOG.md": ROW, ARCHIVE: archived(*THEIRS), **README})
    assert run_hook(repo) is None


@pytest.mark.parametrize("edit", ["delete", "reword"])
def test_a_row_lost_or_reworded_inside_the_archive_is_held(repo, edit):
    start_from_main_with(repo, {"docs/planning/CHANGELOG.md": HEADER, ARCHIVE: archived(*THEIRS)})
    kept = [THEIRS[0], THEIRS[1].replace("Slice 1", "Slice one")] if edit == "reword" else [THEIRS[0]]
    commit(repo, {"docs/planning/CHANGELOG.md": ROW, ARCHIVE: archived(*kept), **README})
    reason = denied(run_hook(repo))
    assert "CHANGELOG rows dropped" in reason and THEIRS[1] in reason


def test_an_archived_row_moved_back_into_the_changelog_is_not_dropped(repo):
    start_from_main_with(repo, {"docs/planning/CHANGELOG.md": HEADER, ARCHIVE: archived(*THEIRS)})
    commit(repo, {"docs/planning/CHANGELOG.md": ROW + "".join(f"{r}\n" for r in THEIRS),
                  ARCHIVE: HEADER, **README})
    assert run_hook(repo) is None


def test_ci_passes_when_rows_are_rolled_into_the_archive(repo, tmp_path_factory):
    start_from_main_with(repo, {"docs/planning/CHANGELOG.md": archived(*THEIRS)})
    commit(repo, {"docs/planning/CHANGELOG.md": ROW, ARCHIVE: archived(*THEIRS)})
    result = run_ci_step(repo, tmp_path_factory.mktemp("runner"))
    assert result.returncode == 0, result.stdout + result.stderr


def test_ci_fails_when_an_archived_row_is_deleted(repo, tmp_path_factory):
    start_from_main_with(repo, {"docs/planning/CHANGELOG.md": HEADER, ARCHIVE: archived(*THEIRS)})
    commit(repo, {"docs/planning/CHANGELOG.md": ROW, ARCHIVE: archived(THEIRS[0])})
    result = run_ci_step(repo, tmp_path_factory.mktemp("runner"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert THEIRS[1] in result.stdout


# Since #587 a branch's row is its own file under docs/planning/changelog.d/, so
# two open branches never edit the same lines; scripts/roll_changelog.py folds the
# fragments into CHANGELOG.md. The hook and the CI step read the fragments with
# the table and its archive, as one changelog.
FRAGMENT = f"docs/planning/changelog.d/2026-09-26_{BRANCH.replace('/', '-')}.md"
OWN_ROW = f"| 2026-09-26 | {BRANCH} | **A change.** Why it matters. |\n"


def test_a_fragment_is_the_branchs_changelog_row(repo):
    commit(repo, {"src/app.py": "x = 2\n"})
    reason = denied(run_hook(repo))
    assert "No CHANGELOG row" in reason and "docs/planning/changelog.d/" in reason
    assert f"_{BRANCH.replace('/', '-')}.md" in reason
    commit(repo, {FRAGMENT: OWN_ROW, **README})
    assert run_hook(repo) is None


def test_rows_folded_from_fragments_into_the_table_are_not_dropped(repo):
    start_from_main_with(repo, {f"docs/planning/changelog.d/2026-09-26_claude-other.md":
                                "".join(f"{row}\n" for row in THEIRS)})
    git(repo, "rm", "-q", "docs/planning/changelog.d/2026-09-26_claude-other.md")
    commit(repo, {"docs/planning/CHANGELOG.md": archived(*THEIRS), FRAGMENT: OWN_ROW, **README})
    assert run_hook(repo) is None


def test_a_fragment_main_had_that_is_deleted_is_held(repo):
    other = "docs/planning/changelog.d/2026-09-26_claude-other.md"
    start_from_main_with(repo, {other: "".join(f"{row}\n" for row in THEIRS)})
    git(repo, "rm", "-q", other)
    commit(repo, {FRAGMENT: OWN_ROW, **README})
    reason = denied(run_hook(repo))
    assert "CHANGELOG rows dropped" in reason and all(row in reason for row in THEIRS)


def test_ci_reads_the_fragments_too(repo, tmp_path_factory):
    other = "docs/planning/changelog.d/2026-09-26_claude-other.md"
    start_from_main_with(repo, {other: "".join(f"{row}\n" for row in THEIRS)})
    git(repo, "rm", "-q", other)
    commit(repo, {FRAGMENT: OWN_ROW})
    result = run_ci_step(repo, tmp_path_factory.mktemp("runner"))
    assert result.returncode == 1, result.stdout + result.stderr
    assert all(row in result.stdout for row in THEIRS)


def test_two_branches_fragments_merge_without_a_conflict(repo):
    """The point of #587: two open branches each add a row, and neither merge conflicts."""
    git(repo, "checkout", "-q", "-b", "claude/second", "main")
    commit(repo, {"docs/planning/changelog.d/2026-09-26_claude-second.md":
                  "| 2026-09-26 | claude/second | **Another change.** Why. |\n"})
    git(repo, "checkout", "-q", BRANCH)
    commit(repo, {FRAGMENT: OWN_ROW})
    git(repo, "-c", "merge.conflictstyle=merge", "merge", "-q", "--no-edit", "claude/second")
    assert (repo / FRAGMENT).exists()
    assert (repo / "docs/planning/changelog.d/2026-09-26_claude-second.md").exists()

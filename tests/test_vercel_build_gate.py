"""The Vercel build gate: skip builds a commit cannot change, refresh on a hook.

A dashboard build fires ~90 queries at production Supabase and takes 25-45
minutes. Vercel builds every commit, so a tests-only commit paid that price for
a byte-identical site. On 2026-08-26 four builds overlapped: shared source
queries slowed 5x, two hit BUILD_EXCEEDED_MAXIMUM_TIME, and their concurrent
scans of cvm_fi_perfil blocked the schema apply's ALTER TABLE until the server
killed it — so migration 14 and everything after it never ran. Three of those
four builds were for commits that never touched dashboard/.

Vercel's ignoreCommand contract is inverted: exit 0 SKIPS, exit 1 BUILDS.
Getting that backwards silently stops publishing the site, so it is pinned here.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/vercel_should_build.sh"
VERCEL_JSON = ROOT / "vercel.json"

SKIP, BUILD = 0, 1

yaml = pytest.importorskip("yaml")
pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("bash") is None,
    reason="needs git and bash",
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A throwaway repo with the real gate script installed."""
    r = tmp_path / "repo"
    (r / "scripts").mkdir(parents=True)
    (r / "dashboard").mkdir()
    _git(r.parent, "init", "-q", str(r))
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    shutil.copy(SCRIPT, r / "scripts/vercel_should_build.sh")
    (r / "vercel.json").write_text("{}\n")
    (r / "dashboard/page.md").write_text("v1\n")
    (r / "README.md").write_text("v1\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "base")
    return r


def _gate(repo: Path, **env: str) -> subprocess.CompletedProcess:
    """Run the gate. Keyword args become environment variables, so a test can
    supply the VERCEL_* values Vercel injects into the Ignored Build Step."""
    return subprocess.run(
        ["bash", "scripts/vercel_should_build.sh"],
        cwd=repo, capture_output=True, text=True,
        env={**os.environ, **env} if env else None,
    )


def _commit(repo: Path, rel: str, body: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.name == SCRIPT.name:
        # Never clobber the gate itself — the test would then execute garbage.
        # Appending a comment is a real content change to the same path.
        path.write_text(path.read_text() + f"\n# {body.strip()}\n")
    else:
        path.write_text(body)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", f"touch {rel}")


@pytest.mark.parametrize(
    "path",
    ["dashboard/page.md", "dashboard/sources/supabase/x.sql",
     "dashboard/static/signin.html", "vercel.json",
     "scripts/vercel_should_build.sh"],
)
def test_builds_when_a_watched_path_changes(repo: Path, path: str):
    _commit(repo, path, "changed\n")
    result = _gate(repo)
    assert result.returncode == BUILD, (
        f"{path} affects the published site; exit {result.returncode} would SKIP "
        f"it.\n{result.stdout}"
    )


@pytest.mark.parametrize(
    "path",
    ["README.md", "tests/test_x.py", "src/pipeline/x.py",
     ".github/workflows/x.yml", "docs/reference/API.md", "api-docs/quickstart.mdx"],
)
def test_skips_when_nothing_the_site_uses_changed(repo: Path, path: str):
    _commit(repo, path, "changed\n")
    result = _gate(repo)
    assert result.returncode == SKIP, (
        f"{path} cannot change the built site, so rebuilding costs ~30min of "
        f"Supabase queries for an identical result.\n{result.stdout}"
    )


def test_a_mixed_commit_builds(repo: Path):
    """Touching dashboard/ AND unrelated files must still build."""
    (repo / "dashboard/page.md").write_text("v2\n")
    (repo / "README.md").write_text("v2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "mixed")
    assert _gate(repo).returncode == BUILD


def test_fails_open_without_a_parent_commit(tmp_path: Path):
    """Vercel shallow-clones. No HEAD^ means build — never silently skip."""
    r = tmp_path / "shallow"
    (r / "scripts").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(r))
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    shutil.copy(SCRIPT, r / "scripts/vercel_should_build.sh")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "only commit")
    result = _gate(r)
    assert result.returncode == BUILD, (
        "with no parent to diff against the gate must fail OPEN; a wrong skip "
        "silently ships a stale site"
    )


def test_a_merge_commit_diffs_the_whole_pull_request(repo: Path):
    """A merge that is not a merge of main is still diffed against HEAD^.

    HEAD^ on the merge of a pull request is the FIRST parent — the trunk before
    it — so the diff is the entire pull request, not its tip commit. Two earlier attempts to replace this with VERCEL_GIT_PREVIOUS_SHA
    were dead code: the SHA is absent from Vercel's shallow clone and fetching
    it is refused on the build runner.
    """
    trunk = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo,
        capture_output=True, text=True,
    ).stdout.strip()
    _git(repo, "checkout", "-q", "-b", "feature")
    _commit(repo, "dashboard/page.md", "a dashboard change\n")
    _commit(repo, "README.md", "an unrelated commit on top of it\n")
    _git(repo, "checkout", "-q", trunk)
    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge pull request #1", "feature")

    head_parents = subprocess.run(
        ["git", "log", "-1", "--format=%p"], cwd=repo, capture_output=True, text=True,
    ).stdout.split()
    assert len(head_parents) == 2, "precondition: this must be a merge commit"

    result = _gate(repo)
    assert result.returncode == BUILD, (
        "the PR touched dashboard/, so the merge must rebuild even though its "
        f"tip commit only changed README.\n{result.stdout}"
    )


# --- main merged into a pull request branch (#1579) ------------------------

UPDATE_BRANCH = "Merge branch 'main' into feature"


def _out(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()


def _branch_that_merges(
    repo: Path, *, branch_files: tuple[str, ...], subject: str = UPDATE_BRANCH,
    other_subject: str = "Improve a page (#12)", committer: str = "noreply@github.com",
    other_file: str = "dashboard/from_main.md",
) -> None:
    """Leave HEAD on `feature`, whose tip merges `main`, which moved meanwhile.

    One commit per entry of ``branch_files`` comes before the merge. The commit
    of main is written the way GitHub writes a merged pull request.
    """
    _git(repo, "branch", "-M", "main")
    _git(repo, "checkout", "-q", "-b", "feature")
    for rel in branch_files:
        _commit(repo, rel, f"branch change to {rel}\n")
    _git(repo, "checkout", "-q", "main")
    path = repo / other_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("changed on main\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", f"user.email={committer}", "commit", "-qm", other_subject)
    _git(repo, "checkout", "-q", "feature")
    _git(repo, "merge", "-q", "--no-ff", "-m", subject, "main")


def _shallow(repo: Path, depth: int) -> Path:
    """Clone `feature` the way the build runner does: shallow, one branch."""
    dest = repo.parent / f"clone-{depth}"
    _git(repo.parent, "clone", "-q", "--depth", str(depth), "--branch", "feature",
         f"file://{repo}", str(dest))
    assert _out(dest, "rev-parse", "--is-shallow-repository") == "true"
    return dest


@pytest.mark.parametrize("subject", [
    UPDATE_BRANCH,
    "Merge branch 'main'",
    "Merge remote-tracking branch 'origin/main' into claude/1-x",
    "Merge origin/main into feature",
    "Merge main",
])
@pytest.mark.parametrize(
    "main_subject", ["Improve a page (#12)", "Merge pull request #12 from o/branch"])
def test_merging_main_skips_when_the_pull_request_leaves_the_site_alone(
        repo: Path, subject: str, main_subject: str):
    """#1505 and #1551: 0 watched files in the PR, 4 from main, 45 min each."""
    _branch_that_merges(repo, branch_files=("README.md",), subject=subject,
                        other_subject=main_subject)
    assert _out(repo, "diff", "--name-only", "HEAD^", "HEAD") == "dashboard/from_main.md"
    result = _gate(repo, VERCEL_ENV="preview")
    assert result.returncode == SKIP, result.stdout


@pytest.mark.parametrize("main_file", ["dashboard/from_main.md", "docs/from_main.md"])
def test_merging_main_builds_when_an_earlier_commit_changed_the_site(
        repo: Path, main_file: str):
    """The tip only merges main, but the pull request does change the site."""
    _branch_that_merges(repo, branch_files=("dashboard/page.md", "README.md"),
                        other_file=main_file)
    result = _gate(repo, VERCEL_ENV="preview")
    assert result.returncode == BUILD, result.stdout
    assert "dashboard/page.md" in result.stdout


def test_merging_main_builds_when_the_merge_itself_edits_the_site(repo: Path):
    _branch_that_merges(repo, branch_files=("README.md",))
    (repo / "dashboard/page.md").write_text("conflict resolution\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--amend", "--no-edit")
    assert _gate(repo).returncode == BUILD


@pytest.mark.parametrize("depth", [2, 10])
@pytest.mark.parametrize("branch_file,expected",
                         [("README.md", SKIP), ("dashboard/page.md", BUILD)])
def test_merging_main_is_decided_inside_a_shallow_clone(
        repo: Path, depth: int, branch_file: str, expected: int):
    """Depth 2 cuts the merge base off, and there is no origin/main to ask."""
    for n in range(12):
        _commit(repo, "docs/history.md", f"{n}\n")
    _branch_that_merges(repo, branch_files=(branch_file, "docs/x.md"))
    clone = _shallow(repo, depth)
    result = _gate(clone, VERCEL_ENV="preview")
    assert result.returncode == expected, result.stdout


def test_merging_main_builds_when_the_clone_holds_no_parent(repo: Path):
    _branch_that_merges(repo, branch_files=("README.md",))
    result = _gate(_shallow(repo, 1), VERCEL_ENV="preview")
    assert result.returncode == BUILD, result.stdout
    assert "not in this clone" in result.stdout


@pytest.mark.parametrize("over", [
    {"subject": "Merge branch 'other' into feature"},
    {"subject": "Merge branch 'main-2' into feature"},
    {"subject": "Merge main and other into feature"},
    {"subject": "Merge branch 'main' of https://example.com/fork into feature"},
    {"other_subject": "Work in progress on the page"},
    {"committer": "dev@example.com"},
])
def test_a_merge_not_proven_to_be_of_main_builds(repo: Path, over: dict):
    """The second parent may be another feature branch, whose dashboard change
    this pull request also ships. A diff against it would hide that change."""
    _branch_that_merges(repo, branch_files=("README.md",), **over)
    assert _gate(repo).returncode == BUILD


def test_an_unproven_merge_builds_for_an_earlier_commit_of_the_branch(repo: Path):
    """Main merged under a subject of its own: HEAD^ alone would show nothing."""
    _branch_that_merges(repo, branch_files=("dashboard/page.md",),
                        subject="Sync with trunk", other_file="docs/x.md")
    assert _out(repo, "diff", "--name-only", "HEAD^", "HEAD") == "docs/x.md"
    assert _gate(repo).returncode == BUILD


def test_an_octopus_merge_checks_every_parent(repo: Path):
    _git(repo, "branch", "-M", "main")
    for name, rel in (("one", "docs/1.md"), ("two", "dashboard/2.md")):
        _git(repo, "checkout", "-q", "-b", name, "main")
        _commit(repo, rel, "x\n")
    _git(repo, "checkout", "-q", "-b", "feature", "main")
    _commit(repo, "README.md", "x\n")
    _git(repo, "merge", "-q", "-m", UPDATE_BRANCH, "one", "two")
    assert len(_out(repo, "log", "-1", "--format=%p").split()) == 3
    assert _gate(repo).returncode == BUILD


def test_production_builds_a_merge_of_main_too(repo: Path):
    _branch_that_merges(repo, branch_files=("README.md",))
    assert _gate(repo, VERCEL_ENV="production").returncode == BUILD


def test_the_decision_log_names_the_vercel_variables(repo: Path):
    """A deploy hook fires on an unchanged commit, so every path-diff rule
    skips it — measured on 2026-08-29, when the hook returned 201 and the
    deployment went straight to CANCELED. Vercel documents no deploy-hook flag,
    so the log is the evidence for writing that rule later. Losing it would
    mean guessing.
    """
    _commit(repo, "README.md", "docs only\n")
    out = _gate(repo).stdout
    for var in ("VERCEL_GIT_COMMIT_SHA", "VERCEL_GIT_PREVIOUS_SHA",
                "VERCEL_GIT_COMMIT_REF", "VERCEL_ENV"):
        assert var in out, f"{var} missing from the decision log:\n{out}"


@pytest.mark.parametrize("path", ["README.md", "docs/reference/API.md", "tests/test_x.py"])
def test_production_always_builds_even_with_nothing_to_diff(repo: Path, path: str):
    """The deploy hook could never refresh the site, and this is the fix.

    A hook fires on a commit that did not change — that is the point of it — so
    every path-diff rule skipped it. Measured 2026-08-29 01:40 UTC: the hook
    returned 201, created deployment dpl_DosS5xPKtYoroMGREr6XyaV4yYPq on
    main@9664535, the gate found no dashboard change, and the deployment went
    straight to CANCELED. The site had never once been refreshed by it.

    Keying on VERCEL_ENV rather than on what triggered the build is what lets
    it through: a hook on the production branch produces a production
    deployment. Publishing a stale site to save 20 minutes is the wrong trade.
    """
    _commit(repo, path, "a commit that touches nothing the site uses\n")
    assert _gate(repo).returncode == SKIP, (
        "precondition: without VERCEL_ENV this is exactly the skip that "
        "cancelled the hook deployment"
    )
    result = _gate(repo, VERCEL_ENV="production")
    assert result.returncode == BUILD, (
        f"production is the published site and must never be skipped.\n{result.stdout}"
    )


def test_previews_stay_path_filtered(repo: Path):
    """Previews are not the published site, so the old economics still hold.

    This is also where the 2026-08-26 damage came from: four CONCURRENT preview
    builds, three for commits that never touched dashboard/, whose scans of
    cvm_fi_perfil blocked the schema apply until the server killed it.
    """
    _commit(repo, "README.md", "docs only\n")
    assert _gate(repo, VERCEL_ENV="preview").returncode == SKIP

    _commit(repo, "dashboard/page.md", "a real change\n")
    assert _gate(repo, VERCEL_ENV="preview").returncode == BUILD


def test_dependabot_previews_skip_even_when_the_lockfile_changed(repo: Path):
    """PR #230: qs lockfile bump, GitHub tests green, merge blocked by Vercel.

    dashboard/package-lock.json is watched, so a Dependabot preview still ran
    `evidence sources` for 45 minutes and died BUILD_EXCEEDED_MAXIMUM_TIME.
    The published site does not change until the merge commit, which is
    VERCEL_ENV=production and still always builds.
    """
    _commit(repo, "dashboard/package-lock.json", "{}\n")
    preview = _gate(
        repo,
        VERCEL_ENV="preview",
        VERCEL_GIT_COMMIT_REF="dependabot/npm_and_yarn/dashboard/npm_and_yarn-049d63b98d",
    )
    assert preview.returncode == SKIP, preview.stdout
    production = _gate(
        repo,
        VERCEL_ENV="production",
        VERCEL_GIT_COMMIT_REF="dependabot/npm_and_yarn/dashboard/npm_and_yarn-049d63b98d",
    )
    assert production.returncode == BUILD, production.stdout


def test_vercel_json_wires_the_gate():
    cfg = json.loads(VERCEL_JSON.read_text())
    assert "ignoreCommand" in cfg, "the gate does nothing unless vercel.json calls it"
    assert "vercel_should_build.sh" in cfg["ignoreCommand"]
    # The build itself must still be the real one.
    assert "npm run sources" in cfg["buildCommand"]


def test_merging_to_main_does_not_create_a_production_deployment():
    """The site rebuilds once a day, from the ingest hook — not once per merge.

    The gate above cannot prevent this and should not try: it decides whether a
    deployment that ALREADY EXISTS builds, and production must always build (see
    test_production_always_builds_even_with_nothing_to_diff — that rule is what
    lets the nightly hook refresh the snapshot at all). The waste is a layer
    higher, in deployments Vercel creates from git pushes.

    Measured 2026-09-17: six merges to main landed inside fifteen minutes and
    queued fourteen deployments at once. Each production build runs ~90 queries
    against production Supabase for 18-45 minutes, and the merges included a
    five-line CLAUDE.md edit. The 2026-08-26 incident is the same shape one
    layer down: concurrent builds slowed shared queries 5x and blocked an
    ALTER TABLE until the server killed it.

    Deployments from a push to main are therefore disabled in vercel.json.
    Nothing else changes: the 06:00 UTC deploy hook still POSTs and still
    produces a production deployment (a hook is an API trigger, not a git
    event), and the gate still builds it. To publish a dashboard change before
    the next nightly run, dispatch daily_ingest with rebuild_dashboard=true, or
    `vercel redeploy` the current production deployment.
    """
    cfg = json.loads(VERCEL_JSON.read_text())
    enabled = cfg.get("git", {}).get("deploymentEnabled")
    assert enabled is not None, (
        "vercel.json must disable git-triggered deployments on main, or every "
        "merge pays a full Evidence build against production Supabase"
    )
    assert enabled.get("main") is False, f"main must not auto-deploy: {enabled}"
    # Only main. Previews are how a dashboard change is reviewed before it
    # ships, and they are already path-filtered by the gate.
    assert [b for b, on in enabled.items() if on is False] == ["main"], (
        f"only main should be disabled, got {enabled}"
    )


def test_daily_ingest_rebuilds_dashboard_after_scheduled_runs():
    """The snapshot refreshes after every successful scheduled ingest (2026-09-14).

    Until then the hook was dispatch-only opt-in and the published site stayed
    as old as the last merge that touched dashboard/. Manual dispatches keep
    the opt-in: a re-run or an experiment must not publish by accident, and a
    failed run must never publish a half-written warehouse.
    """
    text = (ROOT / ".github/workflows/daily_ingest.yml").read_text()
    wf = yaml.safe_load(text)
    steps = wf["jobs"]["ingest"]["steps"]
    hook = [s for s in steps if "deploy hook" in s.get("name", "").lower()]
    assert hook, f"no deploy-hook step in: {[s.get('name') for s in steps]}"
    step = hook[0]
    condition = step.get("if", "")
    # #473: a red source no longer blocks the hook, a failed apply still does.
    assert "steps.analytical.outcome == 'success'" in condition, (
        "a run whose analytical apply failed must not publish"
    )
    assert "!cancelled()" in condition
    assert "github.event_name == 'schedule'" in condition
    assert "github.event_name == 'workflow_dispatch'" in condition
    assert "rebuild_dashboard == 'true'" in condition
    assert "rebuild_dashboard:" in text
    assert "default: false" in text
    assert step.get("continue-on-error") is True, (
        "a failed redeploy must not fail an ingest whose data already landed"
    )
    body = step["run"]
    assert "VERCEL_DEPLOY_HOOK_URL" in body
    assert "skipping dashboard rebuild" in body, "must self-skip when unset"
    # It has to run after the analytical layer, or it publishes stale aggregates.
    names = [s.get("name", "") for s in steps]
    assert names.index(step["name"]) > names.index("Build / refresh analytical layer")


def test_backfill_is_sliceable_serial_and_never_rebuilds_dashboard():
    text = (ROOT / ".github/workflows/backfill.yml").read_text()
    wf = yaml.safe_load(text)
    jobs = wf["jobs"]

    assert "VERCEL_DEPLOY_HOOK_URL" not in text
    assert jobs["backfill-fi"]["strategy"]["max-parallel"] == 1
    assert jobs["backfill-other"]["strategy"]["max-parallel"] == 1
    # Inputs reach the shell through env, never pasted into the script (#1111).
    assert "START_YEAR: ${{ inputs.start_year }}" in text
    assert "END_YEAR: ${{ inputs.end_year }}" in text
    assert '--start-year "$START_YEAR"' in text
    assert '--end-year "$END_YEAR"' in text
    assert "inputs.entity" in jobs["backfill-fi"]["if"]
    assert "fi_doc_type:" in text
    assert "FI_DOC_TYPE: ${{ inputs.fi_doc_type }}" in text
    assert '--doc-type "$FI_DOC_TYPE"' in text
    assert "Print ingest_log + coverage snapshot" in text
    assert "python scripts/backfill_coverage_snapshot.py" in text
    snapshot = (ROOT / "scripts/backfill_coverage_snapshot.py").read_text()
    assert "started_at < NOW() - INTERVAL '24 hours'" in snapshot
    assert "Marked stale by backfill coverage inspection after 24 hours" in snapshot


def test_refresh_etf_does_not_run_when_schema_apply_failed():
    """Backfill #18: apply-schema failed, ingest jobs skipped, refresh-etf
    still ran (`if: always()`) and failed because etf_daily had been dropped.

    `always()` stays so a failed *slice* still verifies whatever landed.
    apply-schema itself must have succeeded.
    """
    jobs = yaml.safe_load((ROOT / ".github/workflows/backfill.yml").read_text())["jobs"]
    refresh = jobs["refresh-etf"]
    needs = refresh["needs"]
    needs = [needs] if isinstance(needs, str) else needs
    assert "apply-schema" in needs
    assert "always()" in refresh["if"]
    assert "needs.apply-schema.result == 'success'" in refresh["if"]


# --- FNET register backfill (plan item 1a) ---------------------------------
# The FNET crawl is paced at 1 req/s against an undocumented endpoint, so it
# is opt-in, runs alone, and must never change what an ordinary dispatch does.

_FNET_ON = "inputs.fnet_start != '' || inputs.fnet_sweep == true || inputs.fnet_distribution == true"


def _backfill_wf() -> dict:
    return yaml.safe_load((ROOT / ".github/workflows/backfill.yml").read_text())


def _dispatch_inputs(wf: dict) -> dict:
    # PyYAML reads the bare key `on` as boolean True.
    on = wf.get("on", wf.get(True))
    return on["workflow_dispatch"]["inputs"]


def test_fnet_inputs_default_to_off():
    inputs = _dispatch_inputs(_backfill_wf())
    assert inputs["fnet_start"]["default"] == ""
    assert inputs["fnet_end"]["default"] == ""
    assert inputs["fnet_sweep"]["type"] == "boolean"
    assert inputs["fnet_sweep"]["default"] is False
    assert "ONE YEAR" in inputs["fnet_start"]["description"]
    # GitHub caps workflow_dispatch at 25 inputs.
    assert len(inputs) <= 25


def test_fnet_job_is_gated_serial_and_runs_fnet_only():
    job = _backfill_wf()["jobs"]["backfill-fnet"]
    assert job["if"] == "${{ " + _FNET_ON + " }}"
    needs = job["needs"]
    needs = [needs] if isinstance(needs, str) else needs
    assert "apply-schema" in needs
    # FNET is not CVM: blocking it on dados.cvm.gov.br would invent an outage.
    assert "cvm-preflight" not in needs
    assert job["concurrency"]["cancel-in-progress"] is False
    assert "strategy" not in job or job["strategy"].get("max-parallel") == 1
    assert 300 <= job["timeout-minutes"] <= 355

    steps = job["steps"]
    names = [s.get("name") for s in steps]
    validate_i = names.index("Validate FNET inputs")
    run_i = names.index("Run FNET backfill")
    install_i = names.index("Install dependencies")
    assert validate_i < install_i < run_i, "validate before paying for pip"

    run = steps[run_i]
    assert run["env"]["POSTGRES_URL"] == "${{ secrets.POSTGRES_URL }}"
    assert "python -m src.pipeline.run_backfill" in run["run"]
    assert "--fnet-only" in run["run"]
    for flag in ("--fnet-start", "--fnet-end", "--fnet-sweep"):
        assert flag in run["run"]
    # Raw inputs reach the shell only through env, never interpolated.
    for step in (steps[validate_i], run):
        assert "${{" not in step["run"], step["name"]
        assert step["env"]["FNET_START"] == "${{ inputs.fnet_start }}"
        assert step["env"]["FNET_END"] == "${{ inputs.fnet_end }}"
        assert step["env"]["FNET_SWEEP"] == "${{ inputs.fnet_sweep }}"


def test_fnet_dispatch_skips_every_other_ingest_job():
    """The default entity=fi would otherwise start an FI 2019-2026 fill beside it.

    Each other job only gains `&& !(fnet)`, so with the FNET inputs empty its
    condition is exactly what it was.
    """
    jobs = _backfill_wf()["jobs"]
    for name in (
        "cvm-preflight", "backfill-fi", "backfill-other", "backfill-etf",
        "refresh-etf", "backfill-bacen", "backfill-ibge", "apply-analytical",
    ):
        cond = jobs[name]["if"]
        assert cond.endswith("&& !(" + _FNET_ON + ") }}"), name


def _validate_script() -> str:
    job = _backfill_wf()["jobs"]["backfill-fnet"]
    return next(s for s in job["steps"] if s.get("name") == "Validate FNET inputs")["run"]


@pytest.mark.parametrize(
    "start,end,sweep,ok",
    [
        ("2025-01-01", "2025-12-31", "false", True),
        ("2025-01-01", "", "false", True),
        ("", "", "true", True),
        ("", "", "false", False),               # nothing to do
        ("", "2025-12-31", "false", False),     # end without start
        ("2025-1-01", "", "false", False),      # not ISO
        ("2025-02-30", "", "false", False),     # not a real day
        ("2025-12-31", "2025-01-01", "false", False),  # reversed
        ("2025-01-01; rm -rf /", "", "false", False),  # injection is just a bad date
    ],
)
@pytest.mark.usefixtures("gnu_date")
def test_fnet_input_validation(start, end, sweep, ok):
    env ={**os.environ, "FNET_START": start, "FNET_END": end, "FNET_SWEEP": sweep}
    r = subprocess.run(
        ["bash", "-c", _validate_script()], env=env,
        capture_output=True, text=True, timeout=30,
    )
    assert (r.returncode == 0) is ok, r.stdout + r.stderr
    if not ok:
        assert "::error::" in r.stdout


def test_every_fi_doc_type_is_dispatchable_and_repairable():
    """A doc type wired into backfill but absent from the dropdown is unreachable.

    `_want_fi_doc` honours any doc type, so a new FI dataset lands correctly on
    the daily run and is picked up by `fi_doc_type: all`. But `all` re-fetches
    inf_diario, perfil_mensal and balancete (24 GB) for every year, so the only
    affordable way to fill one dataset's history is to select it — and a fixed
    `type: choice` list silently makes that impossible. CDA blocks 4 and 2
    shipped that way.

    Two more places hardcode the same list and would raise rather than degrade:
    the coverage gate's `counts` dict (KeyError, outside its try/except) and
    gaps.FI_MONTHLY_TABLES (ValueError from missing_fi_months, which is what
    --repair-gaps runs on). All three are asserted together because a doc type
    present in one and missing from another is still a broken dispatch.
    """
    from src.pipeline.gaps import FI_MONTHLY_TABLES

    pipeline = (ROOT / "src/pipeline/cvm_pipeline.py").read_text()
    wired = set(re.findall(r'_want_fi_doc\("([a-z_]+)"\)', pipeline))
    assert wired, "no FI doc-type filter call sites found — did _want_fi_doc get renamed?"

    wf = yaml.safe_load((ROOT / ".github/workflows/backfill.yml").read_text())
    options = set(wf[True]["workflow_dispatch"]["inputs"]["fi_doc_type"]["options"])

    assert wired <= options, (
        f"{sorted(wired - options)} are ingested by backfill but cannot be selected in "
        "backfill.yml — the only way to fill their history would be a full FI re-ingest"
    )
    assert wired <= set(FI_MONTHLY_TABLES), (
        f"{sorted(wired - set(FI_MONTHLY_TABLES))} are missing from gaps.FI_MONTHLY_TABLES, "
        "so --repair-gaps raises ValueError for a doc type the dropdown offers"
    )

    # The CLI argparse choices. The workflow passes fi_doc_type straight to
    # --doc-type, so a value the dropdown offers and argparse rejects kills the
    # job before it fetches anything.
    cli = (ROOT / "src/pipeline/run_backfill.py").read_text()
    m = re.search(r'"--doc-type",\s*\n\s*choices=\[([^\]]*)\]', cli)
    assert m, "could not find the --doc-type choices list in run_backfill.py"
    choices = set(re.findall(r'"([a-z_]+)"', m.group(1)))
    assert wired <= choices, (
        f"{sorted(wired - choices)} are offered by backfill.yml but rejected by "
        "run_backfill.py argparse — the dispatch dies with 'invalid choice'"
    )

    # And the validation set inside backfill() itself, which raises ValueError
    # even when argparse lets the value through.
    pipe = (ROOT / "src/pipeline/cvm_pipeline.py").read_text()
    m = re.search(r"fi_doc_types = \{([^}]*)\}", pipe)
    assert m, "could not find the fi_doc_types validation set in cvm_pipeline.py"
    validated = set(re.findall(r'"([a-z_]+)"', m.group(1)))
    assert wired <= validated, (
        f"{sorted(wired - validated)} are wired into backfill() but rejected by its own "
        "fi_doc_types guard"
    )


def test_the_fi_matrix_covers_every_year_a_dataset_can_reach():
    """A year absent from the matrix cannot be backfilled at all.

    The FI matrix is a hardcoded list, and out-of-range years exit 0 cheaply, so
    the cost of listing every reachable year is one skipped job. The cost of NOT
    listing it is that the data is simply unreachable: CDA history starts 2005
    and inf_diario HIST starts 2000, but the matrix began at 2019.
    """
    wf = yaml.safe_load((ROOT / ".github/workflows/backfill.yml").read_text())
    years = set(wf["jobs"]["backfill-fi"]["strategy"]["matrix"]["year"])
    assert min(years) <= 2005, (
        f"FI matrix starts at {min(years)}; CDA yearly archives go back to 2005 and "
        "a year not in this list can never be dispatched"
    )
    assert years == set(range(min(years), max(years) + 1)), "matrix has a gap"


def _gate_decision(doc_type: str, year: int, repair: bool = False, **coverage) -> str:
    """Run backfill.yml's coverage-gate decision, without a database.

    The gate is scripts/backfill_fi_year_gate.py (#1111; it was a heredoc in
    the workflow that nothing else in CI executed). A KeyError there surfaces
    only when an operator dispatches the workflow and the job dies before
    fetching anything, so its decision is held here offline.
    """
    path = ROOT / "scripts/backfill_fi_year_gate.py"
    spec = importlib.util.spec_from_file_location("backfill_fi_year_gate", path)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    # Every doc type the gate counts defaults to 0 rather than being listed
    # here, so adding one to the gate cannot break this harness.
    counts = {doc: 0 for doc in gate.MONTHLY_DOC_TYPES}
    counts.update(inf_diario=12, perfil_mensal=12, balancete=3)
    cov = {"counts": counts, "yearly_status": None, "diario_rows": 0}
    cov.update(coverage)
    _skip, message = gate.decide(
        year, doc_type, repair_gaps=repair, months="", force=False, coverage=cov
    )
    return message


def test_the_coverage_gate_decides_every_dispatchable_doc_type():
    """`counts[doc]` sits outside the gate's try/except — a miss kills the job.

    Failing closed is the wrong default here: the gate exists to skip work
    already done, so a doc type it does not recognise must run the year rather
    than abort the dispatch.
    """
    wf = yaml.safe_load((ROOT / ".github/workflows/backfill.yml").read_text())
    for doc in wf[True]["workflow_dispatch"]["inputs"]["fi_doc_type"]["options"]:
        if doc == "all":
            continue
        assert _gate_decision(doc, 2024).startswith(("RUN", "SKIP"))

    assert _gate_decision("a_doc_type_added_later", 2024).startswith("RUN")


def test_the_gate_runs_every_year_the_holdings_blocks_can_reach():
    """Holdings history goes back to 2005, so no year may be gated out.

    cda_acoes/cda_cotas read blocks 4 and 2 of the same yearly HIST archive
    `cda` reads block 1 of, so every year from 2005 has a source. Block 6
    (cda_debentures) is absent from the 2005 archive, but the first attempt
    must still run so ingest can log `skipped`. A gate that skipped the
    earlier years would make "2019 holdings are empty" look like an
    upstream fact rather than a dispatch we declined to run.
    """
    for year in (2005, 2019, 2022, 2023, 2026):
        assert _gate_decision("cda_acoes", year).startswith("RUN")
        assert _gate_decision("cda_cotas", year).startswith("RUN")
        assert _gate_decision("cda_debentures", year).startswith("RUN")


def test_yearly_hist_skipped_or_ok_does_not_redownload():
    """FI 2005 cda_debentures: archive exists, BLC_6 has never been released.

    The slice is logged skipped with period_month NULL. COUNT(DISTINCT
    period_month) ignores NULL, so the year looks like 0 ok months and the
    job re-downloaded the zip, then failed the zero-row guard (run
    33659046190). A yearly skipped or ok row means that archive is done.
    """
    assert _gate_decision(
        "cda_debentures", 2005, yearly_status="skipped"
    ).startswith("SKIP")
    assert _gate_decision(
        "cda_debentures", 2006, yearly_status="ok"
    ).startswith("SKIP")
    # No yearly row yet: first attempt must still fetch.
    assert _gate_decision("cda_debentures", 2005).startswith("RUN")
    # An error yearly row is not a reason to skip — retry.
    assert _gate_decision(
        "cda_debentures", 2005, yearly_status="error"
    ).startswith("RUN")
    # 2023+ is monthly; a stray yearly skip must not hide missing months.
    assert _gate_decision(
        "cda_debentures", 2023, yearly_status="skipped"
    ).startswith("RUN")


def test_repair_mode_does_not_offer_to_repair_a_yearly_archive():
    """A month repair cannot fetch a whole-year archive.

    gaps.FI_MONTHLY_TABLES carries the cutoff year per doc type, so
    --repair-gaps does not report months it would then silently schedule as
    nothing. The workflow gate stays out of it — this is the module's job, and
    two places encoding the same cutoff is how they drift apart.
    """
    from src.pipeline.gaps import FI_MONTHLY_TABLES

    for doc in ("cda", "cda_acoes", "cda_cotas"):
        assert FI_MONTHLY_TABLES[doc][2] == 2023, f"{doc} must carry the HIST cutoff"
    assert FI_MONTHLY_TABLES["inf_diario"][2] == 2021
    # balancete and perfil_mensal are monthly for every year we backfill.
    assert FI_MONTHLY_TABLES["balancete"][2] is None


def test_b3_backfill_accepts_an_exact_year_range():
    text = (ROOT / ".github/workflows/daily_ingest.yml").read_text()

    assert "end_year:" in text
    assert "--b3-start-year ${{ inputs.start_year }}" in text
    assert "--end-year ${{ inputs.end_year }}" in text

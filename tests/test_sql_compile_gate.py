"""sql-compile skips pull requests that touch no SQL path (#1234).

The skip must be a job-level `if:` fed by the sql-changes job, never a
workflow-level `paths:` filter: a filtered workflow reports no check at all,
which blocks a merge once the check is required (#1123).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

TEST_YML = Path(__file__).resolve().parents[1] / ".github/workflows/test.yml"


def _workflow():
    return yaml.safe_load(TEST_YML.read_text())


def _pattern() -> str:
    run = _workflow()["jobs"]["sql-changes"]["steps"][0]["run"]
    return re.search(r"pattern='([^']+)'", run).group(1)


def test_no_workflow_level_paths_filter():
    on = _workflow()[True]  # YAML reads the bare key `on` as True
    assert "paths" not in (on.get("pull_request") or {})
    assert "paths-ignore" not in (on.get("pull_request") or {})


def test_sql_compile_runs_on_push_dispatch_and_when_the_check_fails():
    job = _workflow()["jobs"]["sql-compile"]
    assert job["needs"] == "sql-changes"
    cond = job["if"]
    assert "!cancelled()" in cond
    assert "github.event_name == 'push'" in cond
    assert "inputs.sql_compile_only" in cond
    assert "needs.sql-changes.outputs.sql == 'true'" in cond
    assert "needs.sql-changes.result != 'success'" in cond


@pytest.mark.parametrize("path, runs", [
    ("src/store/schema.sql", True),
    ("src/store/migrations/90_x.sql", True),
    ("src/store/analytical/42_api_treasury.sql", True),
    ("src/pipeline/b3_credit_pipeline.py", True),
    ("scripts/gen_openapi.py", True),
    ("tests/sql/dividends_behaviour.sql", True),
    ("tests/test_b3_credit.py", True),
    ("tests/test_vlmo_concurrency.py", True),
    ("tests/test_cia_vlmo.py", True),
    ("tests/test_anbima_debenture.py", True),
    ("tests/test_fii_locacao.py", True),
    ("tests/test_cia_recompra.py", True),
    ("tests/fixtures/fii_locacao/inf_trimestral_fii_imovel_2025.csv", True),
    ("tests/fixtures/cia_recompra/cia_aberta_recompra_acoes.csv", True),
    ("tests/conftest.py", True),
    ("pytest.ini", True),
    ("openapi.json", True),
    ("dashboard/sources/supabase/funds.sql", True),
    ("webapp/sources/supabase/x.sql", True),
    ("requirements-dev.txt", True),
    (".github/actions/apply-schema/action.yml", True),
    (".github/workflows/test.yml", True),
    ("docs/architecture/OPERATIONS.md", False),
    ("dashboard/pages/index.md", False),
    ("supabase/functions/tesouro-relay/index.ts", False),
    (".github/workflows/daily_ingest.yml", False),
    ("tests/test_tesouro_direto.py", False),
    ("README.md", False),
])
def test_the_path_pattern(path, runs):
    # The step greps with `grep -E`, so test it with grep -E too.
    hit = subprocess.run(["grep", "-Eq", _pattern()], input=path + "\n", text=True).returncode == 0
    assert hit is runs


def test_renamed_files_count_by_their_old_path_and_a_capped_list_runs_the_job():
    run = _workflow()["jobs"]["sql-changes"]["steps"][0]["run"]
    assert ".previous_filename // empty" in run
    assert ".changed_files" in run
    assert '[ "$listed" -lt "$total" ]' in run

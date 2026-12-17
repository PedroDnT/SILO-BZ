"""Live reconciliation checks; skipped unless a backend is set (see conftest.py).
The `test_harness_*` tests run offline in CI."""

import re

import pytest

from tests.reconciliation.checks import CHECKS, Check, PIPELINES, combined_sql, passes


@pytest.mark.parametrize("check", CHECKS, ids=lambda c: c.id)
def test_reconciliation(check, execute_sql):
    bad, total, detail = execute_sql(check)
    assert passes(check, int(bad), int(total)), f"{check.id}: bad={bad} total={total} {detail or ''}"


def test_harness_verdicts():
    join, other = Check("p", "join", "n", ""), Check("p", "values", "n", "")
    assert passes(join, 1, 100) and not passes(join, 2, 100)
    assert passes(other, 0, 5) and not passes(other, 1, 5)
    assert not passes(join, 0, 0) and not passes(other, 0, 0)


def test_harness_every_pipeline_has_every_kind_and_only_reads():
    assert len({c.id for c in CHECKS}) == len(CHECKS)
    for p in PIPELINES:
        assert {c.kind for c in CHECKS if c.pipeline == p} == {"join", "dupes", "values", "calendar"}
    words = combined_sql(CHECKS).upper().split()
    assert not {"INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "CREATE"} & set(words)


def test_harness_otc_reads_both_credit_layouts():
    """After #1429 a capture's facts live in two layouts; only the view reads both (#1444)."""
    for c in (c for c in CHECKS if c.pipeline == "otc_prices"):
        assert not re.search(r"\bfact_credit_market\b(?!_full)", c.sql), c.id

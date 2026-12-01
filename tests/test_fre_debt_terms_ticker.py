"""vw_fre_debt_terms_ticker (46_vw_fre_debt_terms_ticker.sql, #1212).

Static checks of the view that links FRE debt-terms rows to B3 debenture codes.
The rule was checked on a local Postgres with fixture rows and read-only on
production (2026-12-01); these tests keep its safety properties in place.
"""
from pathlib import Path
import re

ANALYTICAL = Path(__file__).resolve().parents[1] / "src" / "store" / "analytical"
SQL = (ANALYTICAL / "46_vw_fre_debt_terms_ticker.sql").read_text(encoding="utf-8")
BODY = "\n".join(line for line in SQL.splitlines() if not line.lstrip().startswith("--"))


def test_view_is_internal():
    # 12_grants_and_rls.sql runs before this file, so the view revokes on its own.
    assert re.search(r"REVOKE ALL ON vw_fre_debt_terms_ticker FROM PUBLIC, anon, authenticated;", BODY)
    assert "GRANT" not in BODY.upper().replace("REVOKE", "")


def test_runs_in_one_transaction_with_a_timeout():
    assert BODY.lstrip().startswith("BEGIN;")
    assert "SET statement_timeout" in BODY
    assert BODY.rstrip().endswith("COMMIT;")


def test_codes_come_from_a_skip_scan_not_a_full_group_by():
    # fact_credit_market has millions of rows; a GROUP BY over it took 11 s.
    assert "WITH RECURSIVE codes" in BODY
    assert "WHERE f.instrument_code > c.instrument_code ORDER BY f.instrument_code LIMIT 1" in BODY
    assert not re.search(r"FROM public\.fact_credit_market f\s+GROUP BY", BODY)


def test_a_printed_code_overrides_name_and_ticker_prefixes():
    assert "x1.source = 'printed'" in BODY
    assert "x2.source = 'printed'" in BODY


def test_only_one_candidate_sets_a_code():
    # Null stays null: two candidates are ambiguous, never a guess.
    assert "count(DISTINCT c.instrument_code) = 1" in BODY
    assert "CASE WHEN k.decided THEN k.codes[1] END" in BODY
    assert "'ambiguous'" in BODY


def test_a_code_that_stopped_trading_before_the_issue_is_not_a_candidate():
    assert "b.last_trade_date >= p.data_emissao" in BODY


def test_issues_that_share_a_last_digit_need_a_printed_code():
    # Issue 1 and issue 11 map to the same code digit (Codex review, #1268).
    assert "q.issue_number % 10 = p0.issue_number % 10" in BODY
    assert "NOT p.issue_digit_clash" in BODY
    assert "pr.instrument_code = c.instrument_code" in BODY


def test_behaviour_file_runs_in_ci():
    root = ANALYTICAL.parents[2]
    assert (root / "tests" / "sql" / "fre_debt_terms_ticker_behaviour.sql").exists()
    wf = (root / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    assert "tests/sql/fre_debt_terms_ticker_behaviour.sql" in wf

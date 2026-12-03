"""vw_fre_debt_terms_cda_indexer (48_vw_fre_debt_terms_cda_indexer.sql, #1289).

Static checks of the view that sets the debenture indexer filed by fund
holdings beside the FRE extractor's indexer. The rules were checked read-only
on production (2026-12-03, CDA month 2026-08: the #1281 report's 371 matched
pairs, 158 agree, 4 disagree, 126 fills) and run on rows by
tests/sql/fre_debt_terms_cda_indexer_behaviour.sql in the SQL compile job.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
ANALYTICAL = ROOT / "src" / "store" / "analytical"
SQL = (ANALYTICAL / "48_vw_fre_debt_terms_cda_indexer.sql").read_text(encoding="utf-8")
BODY = "\n".join(line for line in SQL.splitlines() if not line.lstrip().startswith("--"))


def test_view_is_internal_and_the_only_object():
    assert re.search(r"REVOKE ALL ON vw_fre_debt_terms_cda_indexer FROM PUBLIC, anon, authenticated;", BODY)
    assert "GRANT" not in BODY.upper().replace("REVOKE", "")
    creates = re.findall(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(\w+(?:\s+\w+)?)", BODY, re.I)
    assert creates == ["VIEW vw_fre_debt_terms_cda_indexer"]
    for verb in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "ALTER TABLE", "api."):
        assert verb not in BODY


def test_runs_in_one_transaction_with_a_timeout():
    assert BODY.lstrip().startswith("BEGIN;")
    assert "SET statement_timeout" in BODY
    assert BODY.rstrip().endswith("COMMIT;")


def test_never_reads_the_rate_fields():
    # The CDA rates are each fund's own purchase or mark rate (#1281).
    for col in ("pr_indexador_posfx", "pr_cupom_posfx", "pr_taxa_prefx"):
        assert col not in BODY


def test_non_floating_flag_only_blanks_the_indexer():
    # titulo_posfx = 'N' blanks the code; it never marks a row fixed-rate (#1294 review).
    assert "CASE WHEN d.titulo_posfx = 'N' THEN NULL ELSE d.cd_indexador_posfx END" in BODY


def test_reads_base_tables_only():
    # 30_fund_holdings drops mv_fund_holdings_monthly without CASCADE, and 46
    # rebuilds vw_fre_debt_terms_ticker: a view on either would break the apply.
    assert "mv_fund_holdings_monthly" not in BODY
    assert "vw_fre_debt_terms_ticker" not in BODY


def test_one_cda_month_through_the_issuer_index():
    assert "d.cpf_cnpj_emissor IN (i.cnpj_fmt, i.cnpj_cia)" in BODY
    assert "INTERVAL '27 months'" in BODY
    # a month that is set is read even outside the window (Codex, #1294)
    assert "AND d.period <= COALESCE(s.period, 'infinity'::date)" in BODY
    assert "current_setting('silo.fre_cda_indexer_month', true)" in BODY
    assert "0.9 * (" in BODY
    assert "JOIN cda_month m ON c.period = m.period" in BODY


def test_only_a_unanimous_mapped_code_sets_the_indexer():
    assert "COALESCE(c.cd_indexador_posfx, '(none)')" in BODY
    assert "CASE WHEN cardinality(c.cda_codes) = 1 THEN" in BODY
    for code, idx in (("DI1", "DI"), ("IAP", "IPCA"), ("PRE", "PRE"), ("IGM", "IGP-M")):
        assert f"WHEN '{code}' THEN '{idx}'" in BODY
    for unmapped in ("'IPC'", "'OUT'", "'SEL'"):
        assert unmapped not in BODY


def test_ambiguity_on_either_side_is_null():
    assert "(p.fre_source_rows > 1 OR p.fre_series > 1)" in BODY
    # every debenture row of the document counts, read by the extractor or not (Codex, #1294)
    assert "o.valor_mobiliario ILIKE 'deb%'" in BODY
    assert "CASE WHEN NOT j.fre_ambiguous THEN j.cda_unanimous_indexer END" in BODY
    assert "CASE WHEN cardinality(p.model_indexers) = 1 THEN p.model_indexers[1] END" in BODY
    assert "AND NOT e.conflict" in BODY


def test_behaviour_file_runs_in_ci():
    assert (ROOT / "tests" / "sql" / "fre_debt_terms_cda_indexer_behaviour.sql").exists()
    wf = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    assert "tests/sql/fre_debt_terms_cda_indexer_behaviour.sql" in wf


def test_default_month_has_a_full_baseline():
    # 27-month window minus a 12-month baseline: a candidate is never older than 15 months.
    assert "INTERVAL '27 months'" in BODY
    assert "INTERVAL '15 months'" in BODY

"""api.fund_investors (47_api_fund_investors.sql, catalog v92, #1090).

Offline: the SQL text, the catalog, the SDK and the v2 registry are pinned to
each other. What the function does on rows (CNPJ and date filtering, several
months, typed values, the validated raw fallback, NULL kept apart from 0,
invalid raw text, the row cap) is executed by
tests/sql/fund_investors_behaviour.sql against a real Postgres.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from serve.catalog import CATALOG_VERSION, catalog_payload
from serve.endpoint_manifest import manifest
from src.parsers.field_maps import fi_perfil

ROOT = Path(__file__).resolve().parents[1]
ANALYTICAL = ROOT / "src" / "store" / "analytical"
SQL = (ANALYTICAL / "47_api_fund_investors.sql").read_text(encoding="utf-8")
SIG = "api.fund_investors(TEXT, DATE, DATE)"

BUCKETS = [
    "pf_pb", "pf_varejo", "pj_nao_financ_pb", "pj_nao_financ_varejo", "banco",
    "corretora_distrib", "pj_financ", "invnr", "eapc", "efpc", "rpps", "segur",
    "capitaliz", "fi_clube", "distrib", "outro",
]
INT_RE = "^[0-9]{1,15}$"
PCT_RE = "^[0-9]{1,15}([.,][0-9]+)?$"


def _strip(sql: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


def _function() -> str:
    start = SQL.index("CREATE OR REPLACE FUNCTION api.fund_investors(")
    return SQL[start: SQL.index("$fn$;", start)]


def _returns() -> list[str]:
    head = _strip(_function())
    block = head[head.index("RETURNS TABLE (") + len("RETURNS TABLE ("): head.index("LANGUAGE")]
    return re.findall(r"^\s*([a-z_0-9]+)\s+[A-Z]+", block, re.M)


# -- the file ------------------------------------------------------------------

def test_file_is_one_guarded_transaction_after_19():
    body = _strip(SQL)
    assert re.search(r"^\s*BEGIN\s*;", body, re.M)
    assert re.search(r"COMMIT\s*;\s*$", body.strip())
    assert "to_regprocedure('api.assert_row_cap(bigint, boolean, text)') IS NULL" in body
    assert "to_regclass('public.cvm_fi_perfil') IS NULL" in body
    ordered = sorted(p.name for p in ANALYTICAL.glob("[0-9][0-9]_*.sql"))
    assert ordered.index("47_api_fund_investors.sql") > ordered.index("19_api_contract.sql")


def test_function_is_granted_and_the_table_is_not():
    body = _strip(SQL)
    head = _function()
    head = head[: head.index("AS $fn$")]
    assert "SECURITY DEFINER" in head and "SET search_path = ''" in head
    assert "STABLE" in head
    assert f"REVOKE ALL ON FUNCTION {SIG} FROM PUBLIC;" in body
    assert f"GRANT EXECUTE ON FUNCTION {SIG} TO anon, authenticated;" in body
    assert f"GRANT EXECUTE ON FUNCTION {SIG} TO silo_api;" in body
    assert not re.search(r"GRANT\s+\w+\s+ON\s+(TABLE\s+)?public\.", body)
    # Every relation is schema-qualified (the search_path is empty).
    assert "FROM public.cvm_fi_perfil p" in _strip(_function())


# -- the contract: one CNPJ, a date window, oldest first ----------------------

def test_filters_one_cnpj_and_the_period_window():
    body = _strip(_function())
    assert "regexp_replace(COALESCE(p_cnpj, ''), '\\D', '', 'g')" in body
    assert "WHERE p.cnpj = v_cnpj" in body
    assert "(p_from IS NULL OR p.period >= p_from)" in body
    assert "(p_to   IS NULL OR p.period <= p_to)" in body
    assert "ORDER BY p.period" in body and "ORDER BY g.period" in body


def test_refuses_a_missing_cnpj_and_an_inverted_window():
    body = _strip(_function())
    assert body.count("USING ERRCODE = '22023'") == 2
    assert "IF v_cnpj IS NULL THEN" in body
    assert "IF p_from IS NOT NULL AND p_to IS NOT NULL AND p_from > p_to THEN" in body


def test_refuses_above_one_page_instead_of_trimming():
    body = _strip(_function())
    assert re.search(r"\bLIMIT\s+1001\b", body)
    assert re.search(r"\bLIMIT\s+1000\s*;", body)
    assert "api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'fund_investors')" in body
    assert "p_after" not in body, "a one-fund series fits a page; there is no cursor"


# -- the columns: every filed bucket, both families, and nothing derived -------

def test_returns_every_bucket_as_a_count_and_a_share():
    cols = _returns()
    assert cols[:3] == ["cnpj", "period", "fund_type"]
    assert cols[3:19] == [f"holders_{b}" for b in BUCKETS]
    assert cols[19:35] == [f"pl_pct_{b}" for b in BUCKETS]
    assert cols[35:] == ["largest_holder_pl_pct"]


def test_buckets_are_exactly_the_field_map_families():
    mapped = set(fi_perfil.FIELD_MAP)
    assert {f"nr_cotst_{b}" for b in BUCKETS} == {c for c in mapped if c.startswith("nr_cotst_")}
    assert {f"pr_pl_cotst_{b}" for b in BUCKETS} == {c for c in mapped if c.startswith("pr_pl_cotst_")}
    assert fi_perfil.FIELD_MAP["pr_patrim_liq_maior_cotst"][0] == ["PR_PATRIM_LIQ_MAIOR_COTST"]


@pytest.mark.parametrize("bucket", BUCKETS)
def test_each_count_is_typed_first_then_validated_raw(bucket):
    body = _strip(_function())
    key = f"NR_COTST_{bucket.upper()}"
    expected = (
        f"COALESCE(p.nr_cotst_{bucket}::bigint,\n"
        f"                        CASE WHEN p.raw->>'{key}' ~ '{INT_RE}'\n"
        f"                             THEN (p.raw->>'{key}')::bigint END)"
    )
    assert expected in body


@pytest.mark.parametrize("bucket", BUCKETS)
def test_each_share_is_typed_first_then_validated_raw(bucket):
    body = _strip(_function())
    key = f"PR_PL_COTST_{bucket.upper()}"
    expected = (
        f"COALESCE(p.pr_pl_cotst_{bucket}::numeric,\n"
        f"                        CASE WHEN p.raw->>'{key}' ~ '{PCT_RE}'\n"
        f"                             THEN replace(p.raw->>'{key}', ',', '.')::numeric END)"
    )
    assert expected in body


def test_largest_holder_is_typed_first_then_validated_raw():
    body = _strip(_function())
    key = "PR_PATRIM_LIQ_MAIOR_COTST"
    assert (
        "COALESCE(p.pr_patrim_liq_maior_cotst::numeric,\n"
        f"                        CASE WHEN p.raw->>'{key}' ~ '{PCT_RE}'\n"
        f"                             THEN replace(p.raw->>'{key}', ',', '.')::numeric END)"
    ) in body


def test_validation_regexes_accept_and_reject_what_the_docs_say():
    ok_int, bad_int = ["0", "15", "541908", "9" * 15], ["", "-5", "1e3", "1.0", " 4", "9" * 16]
    ok_pct, bad_pct = ["0", "75.5", "87,5", "100"], ["", "-1.0", "1.2.3", "N/A", " 4", "1e3"]
    assert all(re.fullmatch(INT_RE.strip("^$"), v) for v in ok_int)
    assert not any(re.fullmatch(INT_RE.strip("^$"), v) for v in bad_int)
    assert all(re.fullmatch(PCT_RE.strip("^$"), v) for v in ok_pct)
    assert not any(re.fullmatch(PCT_RE.strip("^$"), v) for v in bad_pct)


def test_nothing_is_filled_rescaled_or_summed():
    """NULL stays NULL (no COALESCE to 0), no unit change, no aggregate."""
    body = _strip(_function())
    select = body.split("RETURN QUERY", 1)[1]
    assert not re.search(r"COALESCE\([^()]*,\s*0\s*\)", select)
    assert not re.search(r"\b(sum|avg|max|min|greatest|least)\s*\(", select, re.I)
    assert not re.search(r"[*/]\s*100\b|\b100\s*[*/]", select)
    assert "count(*)" in select  # only the row-cap count
    assert select.count("count(") == 1


# -- catalog, SDK, contracts, v2 ----------------------------------------------

def test_catalog_publishes_it_raise_only():
    endpoint = manifest()["fund_investors"]
    assert endpoint.granted and endpoint.raise_only
    assert endpoint.params == ("p_cnpj", "p_from", "p_to")
    payload = catalog_payload()
    assert "fund_investors" in payload["limits"]["page"]["functions"]["raise_only"]
    assert payload["postgrest"]["fund_investors"] == "POST /rest/v1/rpc/fund_investors"
    assert CATALOG_VERSION >= 92


def test_catalog_states_the_limits():
    text = next(c for c in catalog_payload()["constraints"]
                if c.startswith("FUND INVESTOR PROFILES ARE FILED COUNTS AND SHARES"))
    for phrase in ("HEADCOUNT", "PERCENT as filed", "never zero", "not point-in-time",
                   "no investor is identified", "a 0 is not evidence of dispersion"):
        assert phrase in text, phrase


def test_function_comment_states_units_and_nulls():
    comment = SQL[SQL.index(f"COMMENT ON FUNCTION {SIG} IS"):]
    for phrase in ("percent as filed", "never rescaled", "NULL means the source left it blank, never zero",
                   "RAISES 22023", "Not point-in-time"):
        assert phrase in comment, phrase


def test_sdk_wraps_it():
    from sdk.silo_client.client import KNOWN_CATALOG_VERSION, SiloClient

    assert KNOWN_CATALOG_VERSION == CATALOG_VERSION
    sent = {}

    class Fake(SiloClient):
        def rpc(self, fn, **kw):  # type: ignore[override]
            sent[fn] = kw
            return []

    Fake.__new__(Fake).fund_investors("05.943.661/0001-74", start="2024-01-01")
    assert sent["fund_investors"] == {"p_cnpj": "05.943.661/0001-74", "p_from": "2024-01-01", "p_to": None}
    contract = json.loads((ROOT / "sdk/silo_client/contract.json").read_text(encoding="utf-8"))
    assert "fund_investors" in json.dumps(contract)


def test_mcp_and_openapi_carry_it():
    tools = (ROOT / "supabase/functions/silo-mcp/tools.ts").read_text(encoding="utf-8")
    assert 't("fund_investors",' in tools
    spec = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert "/rpc/fund_investors" in spec["paths"]


def test_v2_reaches_it_as_a_funds_kind():
    registry = (ROOT / "supabase/functions/silo-api/registry.ts").read_text(encoding="utf-8")
    assert '"endpoint": "fund_investors"' in registry
    ops = json.loads((ROOT / "supabase/functions/silo-api/operations.json").read_text(encoding="utf-8"))
    op = next(o for o in ops if o["path"] == "/funds/investors")
    assert (op["resource"], op["kind"]) == ("funds", "investors")
    assert next(p for p in op["parameters"] if p["name"] == "cnpj")["required"] is True
    api_md = (ROOT / "docs/reference/API.md").read_text(encoding="utf-8")
    assert "api.fund_investors(p_cnpj, p_from, p_to)" in api_md


def test_executed_sql_acceptance_exists():
    behaviour = (ROOT / "tests/sql/fund_investors_behaviour.sql").read_text(encoding="utf-8")
    for check in ("raw fallback wrong", "invalid raw was coerced", "a blank became a value",
                  "more than 1000 rows were not refused", "window gave", "another fund leaked in"):
        assert check in behaviour, check
    assert behaviour.rstrip().endswith("ROLLBACK;")

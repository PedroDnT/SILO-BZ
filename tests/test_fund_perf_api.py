"""api.fund_performance and api.fund_scorecard (49_api_fund_performance.sql,
catalog v96, #1286 step 5).

Offline: the SQL text, the catalog, the SDK and the v2 registry are pinned to
each other. What the functions do on rows (the newest complete run only, clone
classes, a missing alpha, the category filter, the grants) is executed by
tests/sql/fund_performance_behaviour.sql against a real Postgres.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from serve.catalog import CATALOG_VERSION, catalog_payload
from serve.endpoint_manifest import manifest

ROOT = Path(__file__).resolve().parents[1]
ANALYTICAL = ROOT / "src" / "store" / "analytical"
SQL = (ANALYTICAL / "49_api_fund_performance.sql").read_text(encoding="utf-8")
FUNCTIONS = {"fund_performance": ("p_cnpj",), "fund_scorecard": ("p_category",)}


def _strip(sql: str) -> str:
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


def _function(name: str) -> str:
    start = SQL.index(f"CREATE OR REPLACE FUNCTION api.{name}(")
    return SQL[start: SQL.index("$fn$;", start)]


def test_file_is_one_guarded_transaction_after_19():
    body = _strip(SQL)
    assert re.search(r"^\s*BEGIN\s*;", body, re.M)
    assert re.search(r"COMMIT\s*;\s*$", body.strip())
    assert "to_regclass('public.fund_perf_run') IS NULL" in body
    ordered = sorted(p.name for p in ANALYTICAL.glob("[0-9][0-9]_*.sql"))
    assert ordered.index("49_api_fund_performance.sql") > ordered.index("19_api_contract.sql")


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_function_is_granted_and_the_tables_are_not(name):
    body = _strip(SQL)
    head = _function(name)
    head = head[: head.index("AS $fn$")]
    assert "SECURITY DEFINER" in head and "SET search_path = ''" in head and "STABLE" in head
    sig = f"api.{name}(TEXT)"
    assert f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC;" in body
    assert f"GRANT EXECUTE ON FUNCTION {sig} TO anon, authenticated;" in body
    assert f"GRANT EXECUTE ON FUNCTION {sig} TO silo_api;" in body
    assert not re.search(r"GRANT\s+\w+\s+ON\s+(TABLE\s+)?public\.", body)


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_reads_only_the_newest_complete_run_and_refuses_above_a_page(name):
    body = _strip(_function(name))
    assert "WHERE r.status = 'complete'" in body
    assert "ORDER BY r.end_month DESC, r.computed_at DESC" in body
    assert "LIMIT 1001" in body
    assert f"api.assert_row_cap((SELECT count(*) FROM page), FALSE, '{name}')" in body


def test_performance_needs_a_cnpj_and_joins_through_the_member_table():
    body = _strip(_function("fund_performance"))
    assert "fund_performance needs p_cnpj" in body and "ERRCODE = '22023'" in body
    assert "JOIN public.fund_perf_member m" in body
    assert "LEFT JOIN public.fund_perf_alpha a" in body


def test_no_raw_factor_is_served():
    body = _strip(SQL)
    for table in ("mkt_series", "fund_perf_panel"):
        assert table not in body, table


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_catalog_publishes_it_raise_only(name):
    endpoint = manifest()[name]
    assert endpoint.granted and endpoint.raise_only
    assert endpoint.params == FUNCTIONS[name]
    payload = catalog_payload()
    assert name in payload["limits"]["page"]["functions"]["raise_only"]
    assert payload["postgrest"][name] == f"POST /rest/v1/rpc/{name}"
    assert CATALOG_VERSION >= 96


def test_catalog_states_the_units_and_the_run():
    text = next(c for c in catalog_payload()["constraints"]
                if c.startswith("FUND PERFORMANCE IS ONE JOB'S RESULT"))
    for phrase in ("FRACTIONS", "newest COMPLETE run", "net of all fees", "raw factors are never served",
                   "A past result is not a forecast"):
        assert phrase in text, phrase


def test_sdk_wraps_both():
    from sdk.silo_client.client import KNOWN_CATALOG_VERSION, SiloClient

    assert KNOWN_CATALOG_VERSION == CATALOG_VERSION
    sent = {}

    class Fake(SiloClient):
        def rpc(self, fn, **kw):  # type: ignore[override]
            sent[fn] = kw
            return []

    fake = Fake.__new__(Fake)
    fake.fund_performance("05.943.661/0001-74")
    fake.fund_scorecard("Ações")
    assert sent == {"fund_performance": {"p_cnpj": "05.943.661/0001-74"},
                    "fund_scorecard": {"p_category": "Ações"}}
    contract = json.dumps(json.loads((ROOT / "sdk/silo_client/contract.json").read_text(encoding="utf-8")))
    assert "fund_performance" in contract and "fund_scorecard" in contract


def test_mcp_openapi_and_v2_carry_both():
    tools = (ROOT / "supabase/functions/silo-mcp/tools.ts").read_text(encoding="utf-8")
    spec = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    registry = (ROOT / "supabase/functions/silo-api/registry.ts").read_text(encoding="utf-8")
    ops = {o["path"]: o for o in json.loads(
        (ROOT / "supabase/functions/silo-api/operations.json").read_text(encoding="utf-8"))}
    for name, kind in (("fund_performance", "performance"), ("fund_scorecard", "scorecard")):
        assert f't("{name}",' in tools
        assert f"/rpc/{name}" in spec["paths"]
        assert f'"endpoint": "{name}"' in registry
        assert (ops[f"/funds/{kind}"]["resource"], ops[f"/funds/{kind}"]["kind"]) == ("funds", kind)
    assert next(p for p in ops["/funds/performance"]["parameters"] if p["name"] == "cnpj")["required"] is True


def test_executed_sql_acceptance_exists():
    behaviour = (ROOT / "tests/sql/fund_performance_behaviour.sql").read_text(encoding="utf-8")
    for check in ("wrong run or order", "another run leaked in", "missing alpha not NULL",
                  "clone class wrong", "anon can read fund_perf_trailing"):
        assert check in behaviour, check
    assert behaviour.rstrip().endswith("ROLLBACK;")
    workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
    assert "tests/sql/fund_performance_behaviour.sql" in workflow

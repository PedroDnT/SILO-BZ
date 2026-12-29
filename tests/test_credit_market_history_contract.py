"""Published shape and generated-contract parity; SQL scenarios execute in CI."""
from pathlib import Path

from serve.catalog import catalog_payload
from serve.endpoint_manifest import manifest

ROOT = Path(__file__).resolve().parents[1]


def test_credit_is_capped_without_a_date_cursor():
    endpoint = manifest()["credit_market_history"]
    assert endpoint.granted and endpoint.raise_only
    assert endpoint.params == ("p_code", "p_from", "p_to", "p_as_of")
    payload = catalog_payload()
    assert "credit_market_history" in payload["limits"]["page"]["functions"]["raise_only"]
    assert payload["postgrest"]["credit_market_history"] == "POST /rest/v1/rpc/credit_market_history"


def test_trade_dates_limit_fact_reads_without_hiding_an_observed_code():
    sql = (Path(__file__).parents[1] / "src/store/analytical/33_api_credit_market.sql").read_text()
    known, page = sql.split("CREATE OR REPLACE FUNCTION api.credit_market_history(")[1].split("RETURN QUERY", 1)
    assert "f.trade_date BETWEEN p_from AND p_to" not in known
    assert "f.trade_date BETWEEN p_from AND p_to" in page.split("GROUP BY", 1)[0]


def test_credit_session_status_has_a_bounded_public_contract():
    endpoint = manifest()["credit_market_session_status"]
    assert endpoint.granted and endpoint.raise_only
    assert endpoint.params == ("p_from", "p_to", "p_as_of")
    path = catalog_payload()["postgrest"]["credit_market_session_status"]
    assert path == "POST /rest/v1/rpc/credit_market_session_status"


def test_executed_sql_acceptance_is_wired_into_ci():
    workflow = (ROOT / ".github/workflows/test.yml").read_text()
    assert "-f tests/sql/credit_market_history_behaviour.sql" in workflow


def test_public_contract_does_not_promise_derived_economics():
    constraints = " ".join(catalog_payload()["constraints"])
    credit = next(c for c in catalog_payload()["constraints"] if c.startswith("DEBENTURE MARKET"))
    assert "No summed repeated prices" in credit
    assert "coupon-adjusted return" in credit
    assert "original publication-time PIT" in credit
    assert "credit_market_history" in constraints

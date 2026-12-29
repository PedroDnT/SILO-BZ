"""Exercise the actual diagnosis gateway transport without credentials or a network."""
import base64
import datetime as dt
import json
from pathlib import Path

import httpx
import pytest

from src.portfolio import diagnosis, server
from src.portfolio.client import FakeClient, ToolError, load_fake_rows
from src.portfolio.common import SiloUnavailable, call_tool
from src.portfolio.gateway import BASE, GatewayClient, _ROUTES, _SIGNED, _WINDOWED
from src.portfolio.statement import read_statement

ROOT = Path(__file__).resolve().parents[1]
FIXED = dt.datetime(2026, 10, 3, 15, 0, 0, tzinfo=dt.timezone.utc)


def token(role="authenticated"):
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "synthetic", "role": role}).encode())
    return "test." + payload.decode().rstrip("=") + ".fixture"


@pytest.fixture(autouse=True)
def configure(monkeypatch):
    monkeypatch.setenv("SILO_USER_JWT", token())
    monkeypatch.delenv("SILO_ENGINE_CLIENT", raising=False)


def gateway(handler):
    return GatewayClient(transport=httpx.MockTransport(handler), clock=lambda: FIXED)


def ok(rows, tier="signed_in", **extra):
    return httpx.Response(200, json={"data": rows, "meta": {"tier": tier}, **extra})


@pytest.mark.parametrize("bad", ["", "sb_secret_test", "demo", token("service_role"), token("api_gateway")])
def test_credentials_are_separate_and_required(monkeypatch, bad):
    monkeypatch.setenv("SILO_USER_JWT", bad)
    monkeypatch.setenv("DEMO_ACCESS_TOKEN", "demo")
    with pytest.raises(SiloUnavailable):
        server.default_client()
    monkeypatch.setenv("SILO_USER_JWT", token())
    monkeypatch.setenv("DEMO_ACCESS_TOKEN", token())
    with pytest.raises(SiloUnavailable):
        server.default_client()


def test_production_default_and_registry_agree():
    assert isinstance(server.default_client(), GatewayClient)
    operations = {o["path"][1:]: o for o in json.loads(
        (ROOT / "supabase/functions/silo-api/operations.json").read_text())}
    for tool, (path, aliases, fields) in _ROUTES.items():
        op = operations[path]
        assert op["method"] == ("POST" if fields else "GET")
        assert set(fields) == {p["name"] for p in op["body"]}
        query = set(aliases.values()) | ({"from", "to"} if tool in _WINDOWED else set())
        assert query <= {p["name"] for p in op["parameters"]}, path


def test_resolve_preserves_order_nulls_and_body_on_subsequent_pages():
    seen = []
    def answer(req):
        assert req.headers["authorization"] == "Bearer " + token()
        assert req.method == "POST"
        seen.append(req.content)
        if len(seen) == 1:
            return ok([{"line_no": 2}], next_page_url=BASE + "/portfolio/resolve?cursor=opaque")
        return ok([{"line_no": 1}])
    c = gateway(answer)
    args = {"p_names": ["A", "B"], "p_cnpjs": [None, "00000000000001"], "p_quotas": [None, 1.2],
            "p_quota_dates": ["2026-01-01", "2026-01-01"]}
    assert c.call("portfolio_resolve", args) == [{"line_no": 2}, {"line_no": 1}]
    assert seen[0] == seen[1]
    assert json.loads(seen[0]) == {k[2:]: v for k, v in args.items()}
    p = c.provenance[0].as_dict()
    assert p["pages"] == 2 and p["operation"] == "portfolio/resolve" and p["row_count"] == 2
    assert p["args"] == args and token() not in str(p) and "opaque" not in str(p)


@pytest.mark.parametrize("response", [
    httpx.Response(401, text=token()), httpx.Response(429), httpx.Response(302, headers={"location": "https://invalid.example"}),
    httpx.Response(200, json={"result": {"isError": True}}), httpx.Response(200, text="invalid"),
    ok([], "anonymous"), ok([None]), ok([], next_page_url="https://invalid.example/?cursor=c"),
    ok([], next_page_url=BASE + "/portfolio/fees?cursor=c"),
    *[httpx.Response(200, json={"data": [{}], "meta": {"tier": "pro", flag: value}})
      for flag in ("partial", "tier_cap_reached") for value in (True, "false")],
])
def test_refusals_never_become_empty_or_reach_a_second_host(response):
    seen = []
    c = gateway(lambda req: seen.append(req) or response)
    errors = []
    assert call_tool(c, "lookup", {"p_query": "A"}, errors).rows is None
    assert c.blocked and len(seen) == 1 and c.provenance[0].row_count is None
    assert token() not in str(errors)


def test_no_legacy_fallback_and_no_fabrication():
    c = gateway(lambda req: ok([]))
    assert c.call("lookup", {"p_query": "A"}) == []
    for tool in ("unknown", "rate_hit", "credit_market_captures"):
        with pytest.raises(ToolError, match="No equivalent"):
            c.call(tool)
        assert c.provenance[-1].row_count is None
    with pytest.raises(ToolError, match="Unsupported argument"):
        c.call("portfolio_fees", {"p_cnpjs": ["1"], "p_cutoff": "2026-01-01"})


def test_transport_errors_are_transient_and_sanitized():
    def fail(req):
        raise httpx.ConnectError(token())
    for handler in (fail, lambda req: httpx.Response(502, text=token())):
        c = gateway(handler)
        with pytest.raises(ToolError) as exc:
            c.call("lookup", {"p_query": "A"})
        assert exc.value.transient and token() not in c.provenance[0].error


def test_refuse_repeated_cursor_or_different_tier():
    for tier in ("signed_in", "pro"):
        results = iter([ok([{}], name, next_page_url=BASE + "/search/any?cursor=A")
                        for name in ("signed_in", tier)])
        c = gateway(lambda req: next(results))
        with pytest.raises(ToolError):
            c.call("lookup", {"p_query": "A"})
        assert c.blocked and c.provenance[0].pages == 2


def test_restatement_filters_after_collecting():
    rows = [{"cnpj": "001", "fnet_id": x, "delivered_at": "2026-01-30 11:00:00"} for x in (1, 2)]
    c = gateway(lambda req: ok(rows))
    assert c.call("fund_restatement_diff", {"p_cnpj": "001", "p_fnet_id": 2,
                  "p_from": "2026-01-01", "p_to": "2026-02-01"}) == [rows[1]]


def test_template_through_v2_to_report_preserves_totals_and_records_missing_coverage():
    stmt = read_statement(ROOT / "docs/reference/portfolio/statement-template.xlsx")
    canned = load_fake_rows(ROOT / "tests/fixtures/portfolio/fake_silo_rows.json")
    expected = diagnosis.diagnose(stmt, lambda: FakeClient(canned), provider_name="fake")
    by_path = {v[0]: k for k, v in _ROUTES.items()}
    by_path.update({v[0]: k for k, v in _SIGNED.items()})
    seen = []
    def respond(req):
        name = by_path[str(req.url).split("?")[0][len(BASE) + 1:]]
        seen.append(name)
        if name in ("portfolio_fee_peers", "portfolio_equivalents", "company_financials"):
            assert req.url.params["as_of"] == stmt.position_date.isoformat()
        args = c.provenance[-1].args
        try:
            rows = FakeClient(canned).call(name, args)
        except ToolError:
            return httpx.Response(400)
        if name == "quote_history":
            rows = [dict(r, data_revision="fixture") for r in rows]
        return httpx.Response(200, json={"data": rows, "meta": {"tier": "pro", "endpoint": "api." + name}})
    c = gateway(respond)
    actual = diagnosis.diagnose(stmt, lambda: c, provider_name="fake")
    assert "Resumo para a reuni" in actual.html
    assert actual.engine["statement"] == expected.engine["statement"]
    assert actual.engine["fees"]["totals"] == expected.engine["fees"]["totals"]
    assert {"portfolio_resolve", "portfolio_lookthrough", "portfolio_movement", "portfolio_fees"} <= set(seen)
    assert actual.engine["returns"]["status"] != "complete"
    assert token() not in actual.engine_json


def test_fake_client_matches_subset_and_records():
    c = FakeClient(
        {
            "t": [
                {"match": {"p_a": 1}, "rows": [{"x": 1}]},
                {"match": {}, "error": "boom 22023"},
            ]
        },
        clock=lambda: FIXED,
    )
    assert c.call("t", {"p_a": 1, "p_b": 2}) == [{"x": 1}]
    with pytest.raises(ToolError, match="boom"):
        c.call("t", {"p_a": 9})
    with pytest.raises(ToolError, match="no canned answer"):
        c.call("unknown", {})
    assert [p.row_count for p in c.provenance] == [1, None, None]
    assert c.provenance[1].error == "boom 22023"


def test_access_failure_stops_before_a_report():
    stmt = read_statement(ROOT / "docs/reference/portfolio/statement-template.xlsx")
    c = gateway(lambda req: httpx.Response(401))
    with pytest.raises(SiloUnavailable):
        diagnosis.diagnose(stmt, lambda: c, provider_name="fake")
    assert c.blocked
    assert sum(entry.pages for entry in c.provenance) == 1


def test_signed_in_run_paces_before_the_31st_request(monkeypatch):
    pauses = []
    monkeypatch.setattr("src.portfolio.gateway.time.sleep", pauses.append)
    c = gateway(lambda req: ok([]))
    for _ in range(31):
        c.call("lookup", {"p_query": "TEST3"})
    assert len(pauses) == 1 and 0 < pauses[0] <= 60.1


def test_reject_mixed_price_revisions():
    rows = [{"ticker": "X", "trade_date": "2026-01-02", "close": 1, "data_revision": rev}
            for rev in ("a", "b")]
    c = gateway(lambda req: ok(rows))
    with pytest.raises(ToolError, match="revision"):
        c.call("quote_history", {"p_ticker": "X", "p_from": "2026-01-01",
                                 "p_to": "2026-01-02", "p_fields": ["close"]})
    assert c.blocked


@pytest.mark.parametrize("fn,body", [
    ("portfolio_credit_returns", {"codes": ["AAA", "BBB"], "classes": [None, "X"], "series": [1, None],
                                 "end_month": "2025-09-01"}),
    ("class_return_distribution", {"classe_anbima": "X", "fundo_cotas": "S", "month": "2025-09-01"}),
])
def test_signed_calculations_follow_the_same_post_and_preserve_nulls(fn, body):
    path = BASE + "/" + _SIGNED[fn][0]
    calls = []
    def answer(req):
        calls.append((req.method, str(req.url), json.loads(req.content)))
        out = {"data": [{"value": None}], "meta": {"tier": "signed_in", "endpoint": "api." + fn}}
        if len(calls) == 1:
            out["next_page_url"] = path + "?cursor=next"
        return httpx.Response(200, json=out)
    c = gateway(answer)
    assert c.call(fn, {"p_" + k: v for k, v in body.items()}) == [{"value": None}] * 2
    assert calls == [("POST", path, body), ("POST", path + "?cursor=next", body)]
    assert c.provenance[-1].pages == 2


def test_misaligned_securitization_list_is_never_sent():
    c = gateway(lambda req: pytest.fail("not a valid positional request"))
    with pytest.raises(ToolError, match="Misaligned"):
        c.call("portfolio_credit_returns", {"p_codes": ["A"], "p_end_month": "2026-01-01", "p_series": [1, 2]})

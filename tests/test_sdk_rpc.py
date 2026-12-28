"""SiloClient.rpc(): any published function, checked against the bundled contract.

The named methods cover most of schema `api`, but recent endpoints shipped with
"no SDK wrapper" and were reachable only through the private `_rpc`. `rpc()`
is the public door: it checks the function name and every argument name
against `sdk/silo_client/contract.json` (generated from `openapi.json` by
`scripts/gen_sdk_contract.py`) before anything is sent, because PostgREST
resolves a call by argument NAMES and answers a typo with a 404 against a
function that exists.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import httpx
import pytest

from scripts import gen_sdk_contract

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk"))

from silo_client import DEFAULT_URL, SiloClient  # noqa: E402


V2 = "/functions/v1/silo-api/v2"


def _recording_client(rows=None, meta=None, token=None, url=DEFAULT_URL, *, allow_legacy=False):
    """Records (path, body) of a v1 call and (path, query, body) of a v2 call.

    On the canonical host by default: a custom one keeps every call on v1."""
    sent: list[tuple] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        data = rows if rows is not None else []
        if V2 in request.url.path:
            sent.append((request.url.path, dict(request.url.params), body))
            return httpx.Response(200, json={"data": data if isinstance(data, list) else [data],
                                             "meta": {"tier": "signed_in" if token else "anonymous", **(meta or {})}})
        sent.append((request.url.path, body))
        return httpx.Response(200, json=data)

    client = SiloClient(
        url=url, key="test-key", token=token, allow_legacy=allow_legacy,
        transport=httpx.MockTransport(handler),
    )
    return client, sent


def test_restatement_id_requires_explicit_legacy_and_v2_uses_the_delivery_window():
    from silo_client import SiloError

    fund = "99999990000001"
    client, sent = _recording_client(token="synthetic")
    with client:
        with pytest.raises(SiloError, match="no exact v2 operation"):
            client.fund_restatement_diff(fnet_id=23)
        assert not sent
        client.fund_restatement_diff(fund, start="2026-01-01", end="2026-01-31")
    assert len(sent) == 1 and sent[0][0].startswith(V2)
    assert sent[0][1] == {"cnpj": fund, "from": "2026-01-01", "to": "2026-01-31", "limit": "1000"}
    client, sent = _recording_client(token="synthetic", allow_legacy=True)
    with client:
        client.fund_restatement_diff(fnet_id=23)
    assert sent == [("/rest/v1/rpc/fund_restatement_diff", {"p_fnet_id": 23})]


def test_the_bundled_contract_is_current():
    expected = gen_sdk_contract.render(
        json.loads(gen_sdk_contract.OPENAPI.read_text(encoding="utf-8"))
    )
    actual = gen_sdk_contract.OUT.read_text(encoding="utf-8")
    assert actual == expected, "run: python scripts/gen_sdk_contract.py"


def test_the_contract_lists_every_function_openapi_publishes():
    spec = json.loads(gen_sdk_contract.OPENAPI.read_text(encoding="utf-8"))
    rpcs = {p[len("/rpc/"):] for p in spec["paths"] if p.startswith("/rpc/")}
    assert rpcs and set(gen_sdk_contract.build(spec)) == rpcs


def test_rpc_posts_the_named_function_with_its_arguments():
    rows = [{"codneg": "PETRT100", "trade_date": "2026-01-02"}]
    silo, sent = _recording_client(rows)
    got = silo.rpc("termo_history", p_codneg="PETRT100",
                   p_from=date(2026, 1, 2), p_to=None)
    assert got == rows
    # API v2 (#1398): the operation's parameter names; a date goes as ISO and a
    # None is left out, as before.
    assert sent == [(f"{V2}/derivatives/termo",
                     {"ticker": "PETRT100", "from": "2026-01-02", "limit": "1000"}, {})]


def test_rpc_reaches_a_function_with_no_named_method():
    silo, sent = _recording_client(token="user-jwt")
    assert not hasattr(SiloClient, "portfolio_fees")
    silo.rpc("portfolio_fees", p_cnpjs=["05754060000113"])
    # Signed in, a portfolio list goes in the POST body, as v2 takes it.
    assert sent == [(f"{V2}/portfolio/fees", {"limit": "1000"}, {"cnpjs": ["05754060000113"]})]


def test_an_unknown_function_is_refused_before_any_request():
    silo, sent = _recording_client()
    with pytest.raises(ValueError, match="termo_histroy"):
        silo.rpc("termo_histroy", p_codneg="PETRT100")
    assert sent == []


def test_an_unknown_parameter_is_refused_and_the_declared_ones_named():
    silo, sent = _recording_client()
    with pytest.raises(ValueError) as exc:
        silo.rpc("option_exercises", p_underlying="PETR")
    assert "p_underlying" in str(exc.value) and "p_prefix" in str(exc.value)
    assert sent == []


def test_a_required_parameter_left_out_is_refused():
    silo, sent = _recording_client()
    with pytest.raises(ValueError, match="requires p_codneg"):
        silo.rpc("termo_history", p_from="2026-01-02")
    assert sent == []


def test_the_named_methods_send_what_they_sent_before():
    """The pass-through methods are rpc() underneath; the body is unchanged."""
    silo, sent = _recording_client(token="user-jwt", allow_legacy=True)
    silo.termo_history("PETRT100", start=date(2026, 1, 2))
    silo.option_exercises(" petr ", end="2026-03-01", limit=10)
    silo.curve()
    assert sent == [
        (f"{V2}/derivatives/termo", {"ticker": "PETRT100", "from": "2026-01-02", "limit": "1000"}, {}),
        # p_limit has no v2 parameter (v2's limit is the page size): stays on v1.
        ("/rest/v1/rpc/option_exercises",
         {"p_prefix": "PETR", "p_to": "2026-03-01", "p_limit": 10}),
        (f"{V2}/curves/snapshot", {"curve": "PRE"}, {}),
    ]


def test_credit_rpc_preserves_explicit_capture_cutoff():
    silo, sent = _recording_client([{"quantity": None}], {"endpoint": "api.credit_market_history"}, token="user-jwt")
    assert silo.rpc("credit_market_history", p_code="TEST01",
                    p_from=date(2026, 10, 2), p_to=date(2026, 10, 8),
                    p_as_of="2026-10-09T05:00:00-03:00") == [{"quantity": None}]
    assert sent == [(V2 + "/prices/credit-market-history", {}, {
        "code": "TEST01", "from": "2026-10-02", "to": "2026-10-08",
        "as_of": "2026-10-09T05:00:00-03:00"})]
    with pytest.raises(ValueError, match="requires p_code"):
        silo.rpc("credit_market_history", p_from="2026-10-02")
    assert len(sent) == 1


# ---------------------------------------------------------------- API v2 (#1398)


def test_a_call_without_a_bound_the_gateway_would_fill_stays_on_v1():
    """v2 fills an omitted `from` with its own window; the SQL has another
    default. The answer would differ, so the call keeps the function's."""
    silo, sent = _recording_client(token="user-jwt", allow_legacy=True)
    silo.rpc("termo_history", p_codneg="PETRT100")
    assert sent == [("/rest/v1/rpc/termo_history", {"p_codneg": "PETRT100"})]


def test_distribution_uses_a_signed_route():
    silo, sent = _recording_client(meta={"endpoint": "api.class_return_distribution"}, token="user-jwt")
    silo.rpc("class_return_distribution", p_classe_anbima="RF", p_fundo_cotas="N")
    assert sent == [(V2 + "/funds/class-return-distribution", {}, {"classe_anbima": "RF", "fundo_cotas": "N"})]


def test_an_empty_id_that_v2_reads_as_a_listing_stays_on_v1():
    silo, sent = _recording_client(token="user-jwt", allow_legacy=True)
    silo.rpc("ptax", p_currency="all", p_from="2026-01-02")
    assert sent == [("/rest/v1/rpc/ptax", {"p_currency": "all", "p_from": "2026-01-02"})]


def test_only_exact_enum_translations_take_v2():
    """The gateway maps, aliases or drops enum labels (owner decision
    2026-12-11): `individual` is SQL's `ind`, `all` sends no argument. A call
    that sends one keeps the function's own reading of the value."""
    silo, sent = _recording_client(token="user-jwt", allow_legacy=True)
    silo.rpc("company_financials", p_id="PETR4", p_from="2024-01-01", p_scope="ind")
    silo.rpc("company_financials", p_id="PETR4", p_from="2024-01-01", p_scope="individual")
    silo.rpc("signal_forced_sellers", p_asset_type="cri")
    silo.rpc("fund_nav", p_cnpj="05754060000113", p_from="2026-01-02", p_entity_type="fidc")
    assert [s[0] for s in sent] == [f"{V2}/statements/headline", "/rest/v1/rpc/company_financials",
                                     "/rest/v1/rpc/signal_forced_sellers", f"{V2}/funds/nav"]
    # The same functions without the enum argument go through v2.
    sent.clear()
    silo.rpc("signal_forced_sellers")
    silo.rpc("fund_nav", p_cnpj="05754060000113", p_from="2026-01-02")
    assert [s[0] for s in sent] == [f"{V2}/screens/forced-sellers", f"{V2}/funds/nav"]


def test_the_enum_arguments_come_from_the_gateway_registry():
    """Every route argument the registry types as an enum is marked, and no
    function routes when it needs one (it could never take the route)."""
    from scripts.contract_util import read_json_block

    registry = read_json_block(gen_sdk_contract.REGISTRY, "REGISTRY")
    enums = {p["name"] for p in registry["shared_parameters"].values() if p.get("type") == "enum"} | {
        p["name"] for r in registry["resources"] for p in r.get("parameters", []) + r.get("body", [])
        if p.get("type") == "enum"}
    routes = json.loads(gen_sdk_contract.OUT.read_text(encoding="utf-8"))["v2"]
    marked = [a for r in routes.values() for a in r["args"].values() if a.get("enum")]
    assert marked and all(a["name"] in enums for a in marked)
    for fn, r in routes.items():
        assert not any(r["args"][p].get("enum") for p in r["needs"]), fn
        assert not any("values" in a or "from_sql" in a for a in r["args"].values()), fn


def test_a_list_is_comma_joined_and_an_empty_one_stays_on_v1(monkeypatch):
    """An explicit empty list is not an absent one: v2 would fill its default."""
    from silo_client import client as sdk

    route = {"path": "/x/y", "method": "GET", "needs": [], "query": {},
             "args": {"p_ids": {"in": "query", "name": "identifiers"}}}
    monkeypatch.setitem(sdk._v2_routes(), "fake_fn", route)
    plan = sdk._v2_plan("fake_fn", {"p_ids": ["PETR4", "VALE3"]})
    assert plan is not None and plan[1] == "/x/y?identifiers=PETR4%2CVALE3"
    assert sdk._v2_plan("fake_fn", {"p_ids": []}) is None


def test_a_float_goes_into_the_query_as_a_fixed_point_decimal(monkeypatch):
    """v2 reads only fixed-point decimals: 1e-07 would be a 400 (#1416).
    A normal float keeps its text, and nan or inf stays on v1."""
    from silo_client import client as sdk

    route = {"path": "/x/y", "method": "GET", "needs": [], "query": {},
             "args": {"p_pct": {"in": "query", "name": "min_outflow_pct"},
                      "p_ids": {"in": "query", "name": "ids"}}}
    monkeypatch.setitem(sdk._v2_routes(), "fake_fn", route)
    assert sdk._v2_plan("fake_fn", {"p_pct": 1e-7})[1] == "/x/y?min_outflow_pct=0.0000001"
    assert sdk._v2_plan("fake_fn", {"p_pct": 0.1})[1] == "/x/y?min_outflow_pct=0.1"
    assert sdk._v2_plan("fake_fn", {"p_pct": 2.5})[1] == "/x/y?min_outflow_pct=2.5"
    assert sdk._v2_plan("fake_fn", {"p_pct": 1e16})[1] == "/x/y?min_outflow_pct=10000000000000000"
    tiny = 1.2345678901234567e-05  # no digit lost: the text reads back as the same float
    text = sdk._v2_plan("fake_fn", {"p_pct": tiny})[1].split("=", 1)[1]
    assert "e" not in text.lower() and float(text) == tiny
    assert sdk._v2_plan("fake_fn", {"p_pct": 5})[1] == "/x/y?min_outflow_pct=5"
    assert sdk._v2_plan("fake_fn", {"p_ids": [1e-7, 2.0]})[1] == "/x/y?ids=0.0000001%2C2.0"
    for bad in (float("nan"), float("inf"), float("-inf")):
        assert sdk._v2_plan("fake_fn", {"p_pct": bad}) is None
        assert sdk._v2_plan("fake_fn", {"p_ids": [1.0, bad]}) is None


def test_signal_forced_sellers_sends_a_small_float_as_a_decimal():
    """The call #1416 names, through the real route."""
    from silo_client import client as sdk

    plan = sdk._v2_plan("signal_forced_sellers", {"p_min_outflow_pct": 1e-7}, signed_in=True)
    assert plan is not None and "min_outflow_pct=0.0000001" in plan[1]


def test_prices_project_the_default_and_blank_lookup_requires_compatibility():
    silo, sent = _recording_client(token="user-jwt", allow_legacy=True)
    silo.rpc("quote_history", p_ticker="PETR4", p_from="2026-01-02")
    silo.rpc("lookup", p_query="")
    assert [s[0] for s in sent] == [f"{V2}/prices/history", "/rest/v1/rpc/lookup"]


def test_a_single_object_function_is_unwrapped_from_the_envelope():
    catalog = {"kind": "catalog", "version": 1}
    silo, sent = _recording_client(catalog)
    assert silo.rpc("catalog") == catalog
    assert sent[0][0] == f"{V2}/coverage/catalog"


def test_every_page_is_followed_and_a_tier_cap_raises():
    from silo_client import SiloTruncated

    pages = {"1": ([{"n": 1}], f"{DEFAULT_URL}{V2}/derivatives/termo?cursor=2"),
             "2": ([{"n": 2}], None)}

    def handler(request):
        data, nxt = pages[request.url.params.get("cursor", "1")]
        body = {"data": data, "meta": {"tier": "anonymous"}}
        if nxt:
            body["next_page_url"] = nxt
        return httpx.Response(200, json=body)

    silo = SiloClient(url=DEFAULT_URL, key="k", transport=httpx.MockTransport(handler))
    assert silo.rpc("termo_history", p_codneg="PETRT100", p_from="2026-01-02") == [{"n": 1}, {"n": 2}]

    capped, _ = _recording_client([{"n": 1}], meta={"tier_cap_reached": True})
    with pytest.raises(SiloTruncated) as exc:
        capped.rpc("termo_history", p_codneg="PETRT100", p_from="2026-01-02")
    assert exc.value.rows == [{"n": 1}] and "tier_cap_reached" in str(exc.value)


def test_a_v2_refusal_keeps_its_error_class_and_hint():
    from silo_client import SiloOverCap, SiloTimeout

    def answer(status, code, hint=None):
        body = {"error": {"code": code, "reason": None, "message": "m", "target": None,
                          "innererror": {"sqlstate": None, "hint": hint}}}
        return SiloClient(url=DEFAULT_URL, key="k",
                          transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body)))

    with pytest.raises(SiloOverCap) as exc:
        answer(400, "over_limit", "narrow it").rpc("termo_history", p_codneg="X", p_from="2026-01-02")
    assert exc.value.server_hint == "narrow it"
    with pytest.raises(SiloTimeout):
        answer(504, "timeout").rpc("termo_history", p_codneg="X", p_from="2026-01-02")


def test_the_v2_routes_cover_every_function_but_the_named_ones():
    """Functions without a generated direct mapping. Some have dedicated
    adapters for bounded inputs, tested separately below."""
    contract = json.loads(gen_sdk_contract.OUT.read_text(encoding="utf-8"))
    assert sorted(set(contract["rpc"]) - set(contract["v2"])) == [
        "anbima_classes", "balance_sheets", "bank_financials", "cash_flow_statements", "class_return_distribution",
        "company_financials", "company_governance", "coverage", "credit_implied_rate", "credit_market_history",
        "credit_market_session_status", "curve", "curve_history", "financial_statement_history",
        "financials", "get_fidc_subordination_tracker", "income_statements", "index_history", "inflation_items", "my_tier", "panel",
        "portfolio_credit_returns", "quote_history", "quote_latest", "rate_hit",
        "trade_consolidated_history",
    ]
    # Dedicated translations do not alter the generated SQL signatures.
    assert (len(contract["rpc"]), len(contract["v2"])) == (91, 65)


def silo_contract(fn):
    return json.loads(gen_sdk_contract.OUT.read_text(encoding="utf-8"))["rpc"][fn]["required"]


def test_portfolio_screen_and_signal_routes_require_login():
    from silo_client import SiloError
    silo, sent = _recording_client(token=None)
    for fn, args in [("portfolio_fees", {"p_cnpjs": ["05754060000113"]}),
                     ("screen_late_filers", {}), ("signal_forced_sellers", {})]:
        with pytest.raises(SiloError, match="SILO_TOKEN"):
            silo.rpc(fn, **args)
    assert sent == []
    signed, sent = _recording_client(token="user-jwt")
    signed.rpc("screen_late_filers")
    signed.rpc("signal_forced_sellers")
    assert [s[0] for s in sent] == [f"{V2}/screens/late-filers", f"{V2}/screens/forced-sellers"]


def test_limit_is_not_sent_where_a_function_argument_owns_it():
    """On signal_forced_sellers v2's `limit` is the SQL p_limit: sending the page
    size would replace the function's default of 15."""
    silo, sent = _recording_client(token="user-jwt")
    silo.rpc("signal_forced_sellers")
    silo.rpc("signal_forced_sellers", p_limit=5)
    silo.rpc("rj_cases", p_process="00010288220268160159")
    assert sent[0][1] == {}
    assert sent[1][1] == {"limit": "5"}
    assert "limit" not in sent[2][1]


def test_a_next_page_url_on_another_port_is_refused():
    from silo_client import SiloError

    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={
            "data": [{"n": 1}], "meta": {"tier": "anonymous"},
            "next_page_url": f"{DEFAULT_URL}:8443{V2}/derivatives/termo?cursor=2"})

    silo = SiloClient(url=DEFAULT_URL, key="k", token="user-jwt",
                      transport=httpx.MockTransport(handler))
    with pytest.raises(SiloError, match="left the operation"):
        silo.rpc("termo_history", p_codneg="PETRT100", p_from="2026-01-02")
    assert len(calls) == 1, "the Authorization header must never reach another port"


def test_a_value_the_gateway_drops_stays_on_v1():
    """v2 sends no SQL argument for its 'all' alias; the function rejects 'all'."""
    silo, sent = _recording_client(token="user-jwt", allow_legacy=True)
    silo.rpc("signal_forced_sellers", p_asset_type="all")
    # A string parameter the gateway drops at the same value (not an enum).
    silo.rpc("company_events", p_id="PETR4", p_from="2026-01-02", p_category="all")
    silo.rpc("company_events", p_id="PETR4", p_from="2026-01-02", p_category="Fato Relevante")
    assert [s[0] for s in sent] == ["/rest/v1/rpc/signal_forced_sellers", "/rest/v1/rpc/company_events",
                                     f"{V2}/events/company"]
    assert sent[2][1]["category"] == "Fato Relevante"


def test_a_whitespace_only_id_is_empty_and_stays_on_v1():
    silo, sent = _recording_client(token="user-jwt", allow_legacy=True)
    silo.rpc("lookup", p_query="   ")
    assert sent == [("/rest/v1/rpc/lookup", {"p_query": "   "})]


def test_a_custom_host_keeps_every_call_on_v1(monkeypatch):
    """Owner decision 2026-12-11: behind a custom host or reverse proxy the
    gateway's next_page_url names its own backend host, so the second page
    would be refused. Every call there stays on /rest/v1."""
    silo, sent = _recording_client(url="https://proxy.example.com")
    silo.rpc("termo_history", p_codneg="PETRT100", p_from="2026-01-02")
    assert sent == [("/rest/v1/rpc/termo_history", {"p_codneg": "PETRT100", "p_from": "2026-01-02"})]

    monkeypatch.setenv("SILO_URL", "https://proxy.example.com")
    silo, sent = _recording_client(url=None)
    silo.rpc("termo_history", p_codneg="PETRT100", p_from="2026-01-02")
    assert sent[0][0] == "/rest/v1/rpc/termo_history"


def test_the_canonical_host_routes_however_it_is_spelled():
    from silo_client.client import _is_canonical

    for base in (DEFAULT_URL, DEFAULT_URL + "/", DEFAULT_URL.upper().replace("HTTPS", "https"),
                 DEFAULT_URL + ":443"):
        assert _is_canonical(base.rstrip("/")), base
    for base in (DEFAULT_URL.replace("https", "http"), DEFAULT_URL + "/proxy", DEFAULT_URL + ":8443",
                 "https://example.supabase.co"):
        assert not _is_canonical(base), base
    silo, sent = _recording_client(url=DEFAULT_URL + "/")
    silo.rpc("termo_history", p_codneg="PETRT100", p_from="2026-01-02")
    assert sent[0][0] == f"{V2}/derivatives/termo"


def test_canonical_freshness_restores_as_of_and_preserves_unknowns():
    c, sent = _recording_client([{"dataset": "x", "data_through": None, "complete_through": "2025-01-01"}])
    assert c.coverage() == [{"dataset": "x", "as_of": None, "complete_through": "2025-01-01"}]
    assert sent == [(V2 + "/coverage/freshness", {}, {})]
    with pytest.raises(ValueError, match="columns"):
        _recording_client([{"dataset": "x"}])[0].coverage()


def test_canonical_anonymous_rpc_and_view_never_attempt_direct_access(monkeypatch):
    from silo_client import SiloError
    monkeypatch.delenv("SILO_TOKEN", raising=False)
    c, sent = _recording_client()
    for call in (lambda: c.view("funds"), lambda: c.quote_history("X"),
                 lambda: c.rpc("quote_history", p_ticker="X", p_from="2025-01-01", p_after="cursor"),
                 lambda: c.lookup(" "), lambda: c.fund_nav("123"),
                 lambda: c.financials("X", "DRE", start="2025-01-01", as_of="2025-01-28")):
        with pytest.raises(SiloError, match="SILO_TOKEN"):
            call()
    assert sent == []


def test_signed_compatibility_sets_api_profile_and_keeps_cutoff():
    def handler(req):
        assert req.headers["Accept-Profile"] == req.headers["Content-Profile"] == "api"
        assert req.headers["Authorization"] == "Bearer token"
        assert json.loads(req.content)["p_as_of"] == "2025-01-28"
        return httpx.Response(200, json=[])

    c = SiloClient(token="token", allow_legacy=True, transport=httpx.MockTransport(handler))
    assert c.financials("X", "DRE", start="2025-01-01", as_of="2025-01-28") == []


def test_bounded_adapters_use_published_parameters_and_preserve_pit():
    from silo_client.v2 import OPERATIONS
    c, sent = _recording_client()
    c.financials("TEST3", start="2025-01-01", scope="ind", as_of="2025-01-28", doc_type="itr")
    c.company_financials("TEST3", start="2025-01-01", as_of="2025-01-28")
    c.fund_nav_all("00000000000001", "fi", start="2025-01-01")
    c.index_history_all("IBOV", start="2025-01-01")
    c.quote_latest("TEST3")
    c.rpc("panel", p_ids=["TEST3"], p_metrics=["close"], p_freq="day", p_from="2025-01-01")
    assert [s[0][len(V2):] for s in sent] == [
        "/statements/all", "/statements/headline", "/funds/nav", "/prices/index",
        "/prices/latest", "/panel/panel"]
    for path, query, _ in sent:
        assert query.keys() <= {p["name"] for p in OPERATIONS[path[len(V2)+1:]]["parameters"]}
    assert sent[0][1] == {"identifier": "TEST3", "scope": "individual", "period": "quarterly",
                          "as_of": "2025-01-28", "from": "2025-01-01"}
    assert sent[1][1]["as_of"] == "2025-01-28"
    assert sent[2][1]["family"] == "fi"
    assert sent[-1][1]["identifiers"] == "TEST3"


def test_prices_keep_only_requested_fields_and_refuse_mixed_revisions():
    from silo_client import SiloRevisionChanged
    row = {"ticker": "TEST3", "trade_date": "2025-01-02", "close": None,
           "close_adj": 11, "adjusted": True, "data_revision": "a"}
    c, sent = _recording_client([row])
    assert c.quote_history_all("TEST3", "2025-01-01", fields=["close"]) == [
        {"ticker": "TEST3", "trade_date": "2025-01-02", "close": None}]
    assert sent[0][1]["adjust"] == "none"
    assert c.quote_history("TEST3", "2025-01-01")[0]["close_adj"] == 11
    assert sent[1][1]["adjust"] == "split"
    c, _ = _recording_client([row, dict(row, data_revision="b")])
    with pytest.raises(SiloRevisionChanged):
        c.quote_history_all("TEST3", "2025-01-01")


@pytest.mark.parametrize("meta", [{"tier": "other"}, {"tier": "anonymous", "partial": 0},
                                  {"tier": "anonymous", "tier_cap_reached": True},
                                  {"tier": "anonymous", "partial": True}, {"tier": "pro"}])
def test_no_partial_or_tier_drift_on_later_page(meta):
    from silo_client import SiloError
    def handle(req):
        if "cursor" in req.url.params:
            return httpx.Response(200, json={"data": [], "meta": meta})
        return httpx.Response(200, json={"data": [], "meta": {"tier": "anonymous"},
                                        "next_page_url": str(req.url).split("?")[0] + "?cursor=A"})
    c = SiloClient(transport=httpx.MockTransport(handle))
    with pytest.raises(SiloError):
        c.coverage()


def test_canonical_prices_retry_entire_walk_on_revision_drift():
    calls = []
    def handle(req):
        calls.append(req)
        i = len(calls)
        row = {"ticker": "X", "trade_date": f"2025-01-0{1 if i % 2 else 2}", "close": i,
               "data_revision": "old" if i == 1 else "new"}
        page = {"data": [row], "meta": {"tier": "anonymous"}}
        if i % 2:
            page["next_page_url"] = DEFAULT_URL + V2 + "/prices/history?cursor=second"
        return httpx.Response(200, json=page)
    c = SiloClient(transport=httpx.MockTransport(handle))
    rows = c.quote_history_all("X", "2025-01-01", fields=["close"])
    assert [r["close"] for r in rows] == [3, 4]
    assert all("data_revision" not in r for r in rows)
    assert len(calls) == 4 and all(r.url.path == V2 + "/prices/history" for r in calls)


def test_integration_key_never_reaches_direct_compatibility():
    from silo_client import SiloError
    c, sent = _recording_client(token="silo_int_fixture")
    with pytest.raises(SiloError, match="SILO_TOKEN"):
        c.view("funds")
    assert sent == []


@pytest.mark.parametrize("name,kind", [
    ("income_statements", "income"), ("balance_sheets", "balance"),
    ("cash_flow_statements", "cashflow"),
])
def test_statement_shapes_retain_scope_period_and_cutoff(name, kind):
    c, sent = _recording_client([{"value": None}])
    assert getattr(c, name)("TEST3", start="2025-01-01", end="2025-03-31",
                            scope="ind", doc_type="dfp", as_of="2025-05-01") == [{"value": None}]
    assert sent == [(V2 + "/statements/" + kind, {
        "identifier": "TEST3", "scope": "individual", "period": "annual",
        "from": "2025-01-01", "to": "2025-03-31", "as_of": "2025-05-01"}, {})]


def test_versions_governance_bank_curves_and_inflation_on_canonical_gateway():
    c, sent = _recording_client()
    start = "2025-01-01"
    c.financial_statement_history("TEST3", "DFC_MD", start=start, doc_type="itr")
    c.company_governance("TEST3", section="board", start=start)
    c.bank_financials("12345678", report="16", start=start)
    c.curve("DPL", trade_date=start)
    c.curve_history("DOC", 180, start=start)
    c.inflation_items(start=start)
    assert sent == [
        (V2 + "/statements/versions", {"identifier": "TEST3", "statement": "DFC_MD",
         "from": start, "scope": "consolidated", "period": "quarterly"}, {}),
        (V2 + "/statements/governance", {"identifier": "TEST3", "section": "board", "from": start}, {}),
        (V2 + "/statements/bank", {"identifier": "12345678", "report": "16", "from": start}, {}),
        (V2 + "/curves/snapshot", {"curve": "DPL", "date": start}, {}),
        (V2 + "/curves/history", {"curve": "DOC", "tenor": "180", "from": start}, {}),
        (V2 + "/macro/inflation-items", {"from": start}, {}),
    ]


def test_enum_adapters_never_substitute_a_different_filter():
    from silo_client import SiloError
    c, sent = _recording_client()
    start = "2025-01-01"
    for call in (
        lambda: c.bank_financials("12345678", report=None, start=start),
        lambda: c.inflation_items(item="7170", start=start),
        lambda: c.inflation_items(level=2, start=start),
        lambda: c.financial_statement_history("TEST3", "unknown", start=start),
        lambda: c.income_statements("TEST3", doc_type="unknown", start=start),
        lambda: c.curve_history("PRE", 360),
        lambda: c.curve("unknown"),
    ):
        with pytest.raises(SiloError, match="SILO_TOKEN"):
            call()
    assert sent == []


@pytest.mark.parametrize("endpoint,family,horizon", [
    ("ExpectativasMercadoAnuais", "annual", "2027"),
    ("ExpectativaMercadoMensais", "monthly", "01/2027"),
    ("ExpectativasMercadoSelic", "selic", "R6/2028"),
    ("ExpectativasMercadoInflacao12Meses", "inflation_12m", "12"),
])
def test_focus_preserves_survey_horizon_and_window(endpoint, family, horizon):
    c, sent = _recording_client()
    c.focus_expectations(endpoint, horizon, "IPCA", start="2025-01-01", end="2025-01-31")
    assert sent == [(V2 + "/macro/expectations", {
        "family": family, "horizon": horizon, "indicator": "IPCA",
        "from": "2025-01-01", "to": "2025-01-31"}, {})]
    from silo_client import SiloError
    with pytest.raises(SiloError, match="SILO_TOKEN"):
        c.rpc("focus_expectations", p_endpoint=endpoint, p_horizon=" ", p_from="2025-01-01")
    assert len(sent) == 1


def test_signed_read_contract_is_current_and_only_covers_existing_reads():
    from scripts.gen_signed_reads import READS, outputs
    from silo_client.v2 import OPERATIONS
    from src.portfolio.gateway import _SIGNED
    for path, payload in outputs().items():
        assert json.loads(path.read_text()) == payload
    assert len(READS) == 7
    assert not {"rate_hit", "my_tier"} & READS.keys()
    assert not {route for route, _ in READS.values()} & OPERATIONS.keys()
    for fn, (route, required, optional) in _SIGNED.items():
        assert READS[fn][0] == route and READS[fn][1].keys() == required | optional


@pytest.mark.parametrize("fn,body", [
    ("portfolio_credit_returns", {"codes": ["A", "B"], "series": [None, 2],
                                  "classes": ["X", None], "end_month": "2026-01-01"}),
    ("credit_market_history", {"code": "A", "as_of": "2025-01-01T09:00:00-03:00"}),
    ("credit_market_session_status", {"as_of": "2025-01-01T00:00:00Z"}),
    ("credit_implied_rate", {"code": "A"}),
    ("anbima_classes", {"level": "category"}),
    ("class_return_distribution", {"classe_anbima": "X", "fundo_cotas": "N"}),
    ("get_fidc_subordination_tracker", {"cnpjs": ["00000000000001"], "limit": 17,
        "include_restatement_meta": False, "as_of_date": "2025-01-01T09:00:00-03:00"}),
])
def test_signed_sdk_and_native_post_use_exact_same_body(fn, body):
    from silo_client.signed_reads import READS
    path = READS[fn][0]
    c, sent = _recording_client([{"metric": None}], {"endpoint": "api." + fn}, token="user-jwt")
    assert c.rpc(fn, **{"p_" + k: v for k, v in body.items()}) == [{"metric": None}]
    assert c.v2.post(path, body=body).data == [{"metric": None}]
    assert sent == [(V2 + "/" + path, {}, body)] * 2


def test_signed_default_has_no_implicit_legacy_or_rate_counter():
    from silo_client import SiloError
    c, sent = _recording_client(token="user-jwt")
    for call in (lambda: c.view("funds"), lambda: c.quote_history("TEST3"),
                 lambda: c.rpc("rate_hit"), lambda: c.rpc("panel", p_after="old")):
        with pytest.raises((SiloError, ValueError)):
            call()
    assert not sent
    assert c.rpc("my_tier") == "signed_in"
    assert sent[0][0] == V2 + "/coverage/catalog"


@pytest.mark.parametrize("token", [None, "silo_int_example", "sb_publishable_test"])
def test_signed_reads_require_a_user_even_in_compatibility_mode(token, monkeypatch):
    from silo_client import SiloError
    monkeypatch.delenv("SILO_TOKEN", raising=False)
    c, sent = _recording_client(token=token, allow_legacy=True)
    with pytest.raises(SiloError):
        c.rpc("credit_market_session_status")
    assert sent == []


def test_refused_signed_request_never_retried_even_when_legacy_opted_in():
    from silo_client import SiloError
    calls = []
    def answer(r):
        calls.append(r.url.path)
        return httpx.Response(404, json={"error": {"code": "bad_request"}})
    c = SiloClient(token="user", allow_legacy=True, transport=httpx.MockTransport(answer))
    with pytest.raises(SiloError):
        c.rpc("credit_implied_rate", p_code="TEST")
    assert calls == [V2 + "/prices/credit-implied-rate"]

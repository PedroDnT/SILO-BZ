"""silo-client SDK: offline contract tests via httpx.MockTransport.

No network. The mock serves the documented response shapes; the tests pin
the client's honesty rules — catalog-driven validation, NaN-stays-NaN,
NULL `to` passthrough (the server's honest-window clamp), and loud errors.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk"))

from silo_client import (  # noqa: E402
    DEFAULT_ANON_KEY,
    DEFAULT_URL,
    KNOWN_CATALOG_VERSION,
    SERVER_ROW_CAP,
    SiloCatalogDrift,
    SiloClient,
    SiloError,
    SiloRefusals,
    SiloRevisionChanged,
    SiloOverCap,
    SiloTimeout,
    SiloTruncated,
)

CATALOG = {
    "kind": "catalog",
    "version": KNOWN_CATALOG_VERSION,
    "metrics": {
        "close": {"id_type": ["ticker"]},
        "nav": {"id_type": ["cnpj"]},
        "delinquency": {"id_type": ["cnpj"]},
    },
    "limits": {
        "rows_per_response": {"value": 1000},
        "tiers": {"anonymous": {"panel_ids": 1}, "signed_in": {"panel_ids": 3}, "pro": {"panel_ids": 50}},
    },
}


V2 = "/functions/v1/silo-api/v2"


def envelope(rows, *, next_url=None, **metadata):
    payload = {"data": rows, "meta": {"tier": "signed_in", **metadata}}
    if next_url is not None:
        payload["next_page_url"] = str(next_url)
    return httpx.Response(200, json=payload)


def make_client(handler):
    def gateway(request):
        assert request.url.path.startswith(V2 + "/")
        assert not {"accept-profile", "content-profile", "prefer"}.intersection(request.headers)
        return handler(request)

    return SiloClient(url=DEFAULT_URL, key="test-key", token="user-jwt",
                      transport=httpx.MockTransport(gateway))


def catalog_then(responder):
    def handler(request):
        if request.url.path == V2 + "/coverage/catalog":
            return envelope([CATALOG])
        return responder(request)

    return handler


def test_url_and_key_default_to_the_public_project(monkeypatch):
    """No argument and no env: the public project and its publishable key.

    The key names the project, not the caller, so it is safe to ship; the
    caller is still anonymous until a token is passed.
    """
    monkeypatch.delenv("SILO_URL", raising=False)
    monkeypatch.delenv("SILO_ANON_KEY", raising=False)
    monkeypatch.delenv("SILO_TOKEN", raising=False)
    silo = SiloClient(transport=httpx.MockTransport(lambda r: envelope([])))
    assert silo._v2_base == f"{DEFAULT_URL}/functions/v1/silo-api/v2"
    assert silo._key == DEFAULT_ANON_KEY
    assert DEFAULT_ANON_KEY.startswith("sb_publishable_")
    assert silo.tier == "anon"


def test_argument_beats_env_beats_default(monkeypatch):
    monkeypatch.setenv("SILO_URL", "https://env.supabase.co")
    monkeypatch.setenv("SILO_ANON_KEY", "env-key")
    env = SiloClient()
    assert (env._v2_base, env._key) == ("https://env.supabase.co/functions/v1/silo-api/v2", "env-key")
    arg = SiloClient(url="https://arg.supabase.co", key="arg-key")
    assert (arg._v2_base, arg._key) == ("https://arg.supabase.co/functions/v1/silo-api/v2", "arg-key")


def _header_probe():
    seen = {}

    def responder(request):
        seen.update(request.headers)
        return httpx.Response(200, json={"data": [], "meta": {"tier": "signed_in" if "authorization" in seen else "anonymous"}})

    return seen, responder


def test_anonymous_sends_the_key_and_no_bearer():
    """Without a caller token the request must stay in the anon role."""
    seen, responder = _header_probe()
    c = SiloClient(url=DEFAULT_URL, key="test-key", transport=httpx.MockTransport(responder))
    assert c.tier == "anon"
    c.coverage()
    assert seen.get("apikey") == "test-key"
    assert "authorization" not in seen


def test_new_held_data_sdk_methods_send_bounded_v2_arguments():
    requests = []

    def responder(request):
        requests.append((request.url.path, dict(request.url.params)))
        return envelope([])

    c = make_client(responder)
    c.financial_statement_history("PETR4", "DFC_MD", start="2024-01-01")
    c.fii_property_history("12.345.678/0001-90", start="2024-01-01")
    c.focus_expectations("ExpectativasMercadoAnuais", "2027", "IPCA", start="2024-01-01")
    assert requests == [
        (V2 + "/statements/versions", {
            "identifier": "PETR4", "statement": "DFC_MD", "from": "2024-01-01", "scope": "consolidated",
        }),
        (V2 + "/funds/properties", {"cnpj": "12345678000190", "from": "2024-01-01", "limit": "1000"}),
        (V2 + "/macro/expectations", {
            "family": "annual", "horizon": "2027", "indicator": "IPCA", "from": "2024-01-01",
        }),
    ]


def test_a_token_moves_the_caller_to_the_authenticated_tier():
    seen, responder = _header_probe()
    c = SiloClient(
        url=DEFAULT_URL, key="test-key", token="jwt-abc",
        transport=httpx.MockTransport(responder),
    )
    assert c.tier == "authenticated"
    c.coverage()
    assert seen.get("apikey") == "test-key", "the project key is still required"
    assert seen.get("authorization") == "Bearer jwt-abc"


def test_the_token_can_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("SILO_TOKEN", "env-jwt")
    seen, responder = _header_probe()
    c = SiloClient(
        url=DEFAULT_URL, key="test-key",
        transport=httpx.MockTransport(responder),
    )
    c.coverage()
    assert seen.get("authorization") == "Bearer env-jwt"


@pytest.mark.parametrize("flag", ["partial", "tier_cap_reached"])
@pytest.mark.parametrize("size", [0, 1, 1000])
def test_gateway_partial_page_is_never_mistaken_for_a_complete_result(flag, size):
    rows = [{"id": i} for i in range(size)]
    c = make_client(lambda req: envelope(rows, **{flag: True}))
    with pytest.raises(SiloTruncated) as exc:
        c.lookup("PETR4")
    assert exc.value.rows == rows
    assert exc.value.returned == size
    assert exc.value.total is None
    assert flag in str(exc.value)


@pytest.mark.parametrize("size", [0, 1, 42, 1000])
def test_v2_completeness_is_independent_of_content_range_or_page_length(size):
    rows = [{"id": i, "value": None} for i in range(size)]
    c = make_client(lambda req: envelope(rows))
    assert c.lookup("PETR4") == rows


def test_timeout_preserves_error_class_and_narrowing_advice():
    c = make_client(lambda req: httpx.Response(504, json={"error": {"code": "timeout"}}))
    with pytest.raises(SiloTimeout, match="Narrow the window") as exc:
        c.lookup("PETR4")
    assert exc.value.status == 504


def test_every_published_function_has_a_wrapper():
    """7 of 13 were wrapped; the rest were reachable only by hand.

    Read from the contract SQL so a new api.* function shows up here rather
    than being quietly absent from the client.
    """
    import re
    from pathlib import Path

    sql = (Path(__file__).resolve().parents[1]
           / "src/store/analytical/19_api_contract.sql").read_text()
    # "Published" is not the same as "defined": an internal helper is CREATEd
    # exactly like a public function and then REVOKEd from PUBLIC. The client
    # surface is precisely what authenticated may EXECUTE, so read the grants rather
    # than maintaining a second hand-written list of helpers that drifts.
    published = set(
        re.findall(r"GRANT EXECUTE ON FUNCTION api\.(\w+)\([^)]*\)\s*TO authenticated", sql)
    )
    assert len(published) >= 14, f"grant scan found too few functions: {published}"

    missing = sorted(published - set(dir(SiloClient)))
    assert not missing, f"api functions with no SDK wrapper: {missing}"


# ---------------------------------------------------------------------------
# Direct views cannot be translated faithfully into gateway operations.
@pytest.mark.parametrize("name", SiloClient.VIEWS)
@pytest.mark.parametrize("method", ["view", "view_all", "iter_view"])
def test_direct_views_are_retired_without_network_access(method, name):
    c = make_client(lambda _: pytest.fail("reached the network"))
    with pytest.raises(SiloError, match="retired") as exc:
        getattr(c, method)(name, order="cnpj.asc", limit=50, offset=50)
    assert exc.value.status == 410


def test_limits_are_read_from_the_catalog():
    c = make_client(catalog_then(lambda r: envelope([])))
    assert c.limits()["rows_per_response"]["value"] == SERVER_ROW_CAP
    assert c.limits()["tiers"]["anonymous"]["panel_ids"] == 1


def test_the_client_row_cap_matches_the_published_catalog():
    """SERVER_ROW_CAP is the one number the client hard-codes; the catalog must
    agree, or an agent reading the catalog and a script using the SDK would
    defend against two different ceilings."""
    from serve.catalog import CATALOG_VERSION, catalog_payload

    limits = catalog_payload()["limits"]
    assert limits["rows_per_response"]["value"] == SERVER_ROW_CAP
    assert CATALOG_VERSION == KNOWN_CATALOG_VERSION, (
        "serve/catalog.py moved on; bump KNOWN_CATALOG_VERSION in the SDK "
        "after checking the wrappers still match"
    )


def test_the_package_reports_one_version():
    """`pip show silo-client` and `silo_client.__version__` must agree.

    They had drifted to 0.4.0 in pyproject.toml against 0.6.0 in the package,
    so the two ways of asking "which build is this?" named different releases
    of the same code and neither could be trusted in a bug report.
    """
    import re
    from pathlib import Path

    import silo_client

    pyproject = (
        Path(__file__).resolve().parents[1] / "sdk" / "pyproject.toml"
    ).read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
    assert m, "sdk/pyproject.toml has no version"
    assert m.group(1) == silo_client.__version__, (
        f"sdk/pyproject.toml says {m.group(1)}, silo_client.__version__ says "
        f"{silo_client.__version__} — they describe the same build"
    )


def test_a_matching_catalog_version_is_silent():
    import warnings

    c = make_client(catalog_then(lambda r: envelope([])))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        c.catalog()


def test_a_newer_server_catalog_warns_and_still_serves():
    newer = {**CATALOG, "version": KNOWN_CATALOG_VERSION + 5}

    def handler(request):
        return envelope([newer])

    c = make_client(handler)
    with pytest.warns(SiloCatalogDrift, match="newer"):
        payload = c.catalog()
    assert payload["version"] == KNOWN_CATALOG_VERSION + 5, "warned, not refused"
    # Cached: the second read does not warn again.
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        c.catalog()


def test_an_older_server_catalog_warns_too():
    older = {**CATALOG, "version": KNOWN_CATALOG_VERSION - 1}
    c = make_client(lambda r: envelope([older]))
    with pytest.warns(SiloCatalogDrift, match="older"):
        c.catalog()


def test_unknown_view_is_an_input_error():
    c = make_client(catalog_then(lambda r: envelope([])))
    assert len(SiloClient.VIEWS) == 16
    with pytest.raises(ValueError, match="unknown view"):
        c.view("not_a_view")


# ---------------------------------------------------------------------------
_POSITIONING = {
    "short_interest": "short-interest",
    "short_interest_by_sector": "short-by-sector",
    "lending_trades": "lending",
    "lending_participants": "lending-brokers",
    "investor_flow": "investor-flow",
}
_LENDING_VIEWS = tuple(_POSITIONING)


@pytest.mark.parametrize("name,route", _POSITIONING.items())
def test_named_positioning_methods_preserve_their_window_and_all_pages(name, route):
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        assert request.url.path == V2 + "/positioning/" + route
        if len(seen) == 1:
            return envelope([{"id": 1}], next_url=request.url.copy_with(query=b"cursor=next"))
        return envelope([{"id": 2}])

    method = getattr(make_client(handler), name)
    assert method(start="2026-09-10", end="2026-09-16", limit=1) == [{"id": 1}, {"id": 2}]
    assert seen == [{"from": "2026-09-10", "to": "2026-09-16", "limit": "1"}, {"cursor": "next"}]


@pytest.mark.parametrize("name", _POSITIONING)
def test_positioning_rejects_sql_filters_instead_of_reinterpreting_them(name):
    method = getattr(make_client(lambda _: pytest.fail("reached the network")), name)
    for args in ({"order": "date.asc"}, {"ticker": "eq.PETR4"}, {"offset": 1}, {"cursor": "old"}):
        with pytest.raises(ValueError):
            method(start="2026-09-10", **args)


def test_the_catalog_publishes_every_lending_endpoint():
    """A named wrapper nobody can find in the catalog is still undiscoverable.

    The whole defect this group fixes is that the endpoints existed and the
    contract did not mention them, so an agent following the catalog-first
    instruction could not reach them. Pin both halves together.
    """
    from serve.catalog import catalog_payload

    postgrest = catalog_payload()["postgrest"]
    for name in _LENDING_VIEWS:
        assert name in postgrest, f"catalog does not publish {name}"
        assert postgrest[name] == f"GET /rest/v1/{name}", (
            f"{name} is a view, not an RPC: it filters and pages with "
            "PostgREST syntax, and telling an agent to POST it is a 404"
        )


def test_the_lending_caveats_travel_with_the_endpoints():
    """The four ways to be confidently wrong, stated where an agent reads.

    These are not decoration. A pct_float ranking that mixes float bases, a
    broker read as a beneficial owner, a first difference summed through its
    null rows, or a 21-session window read as a data gap each produce a
    confident, wrong answer — so the constraints must ship with the endpoints,
    not in a docs page the agent never opens.
    """
    from serve.catalog import catalog_payload

    joined = " ".join(catalog_payload()["constraints"]).lower()
    assert "ratchet" in joined and "21 business days" in joined
    assert "float_basis" in joined and "index_free_float" in joined
    assert "brokerages, not beneficial owners" in joined
    assert "first difference" in joined and "unknown_opening_snapshot" in joined


def test_catalog_is_cached():
    calls = {"n": 0}

    def handler(request):
        assert request.url.path.endswith("/coverage/catalog")
        calls["n"] += 1
        return envelope([CATALOG])

    c = make_client(handler)
    c.catalog()
    c.catalog()
    assert c.metrics() == ["close", "delinquency", "nav"]
    assert calls["n"] == 1
    c.catalog(refresh=True)
    assert calls["n"] == 2


def test_unknown_metric_fails_client_side_and_loudly():
    def responder(request):  # pragma: no cover - must never be reached
        raise AssertionError("panel must not be called with an unknown metric")

    c = make_client(catalog_then(responder))
    with pytest.raises(ValueError, match="close_retrun"):
        c.panel(["PETR4"], metrics=["close_retrun"])


def test_panel_omitted_end_sends_no_p_to():
    captured = {}

    def responder(request):
        captured["body"] = dict(request.url.params)
        return envelope([])

    c = make_client(catalog_then(responder))
    c.panel(["PETR4"], start="2025-01-01", metrics=["close"], wide=False)
    # None keys are dropped, so the SERVER default (NULL -> the honest
    # completeness clamp) applies — the client must not inject a date.
    assert "to" not in captured["body"]
    assert captured["body"]["identifiers"] == "PETR4"


def test_panel_wide_keeps_gaps_as_nan():
    rows = [
        {"id": "PETR4", "id_type": "ticker", "asset_class": "equity",
         "date": "2026-06-01", "metric": "close", "value": 40.0, "source": "b3"},
        {"id": "PETR4", "id_type": "ticker", "asset_class": "equity",
         "date": "2026-07-01", "metric": "close", "value": 41.0, "source": "b3"},
        # 11222333000144 has no June observation — that gap must stay NaN.
        {"id": "11222333000144", "id_type": "cnpj", "asset_class": "fi",
         "date": "2026-07-01", "metric": "nav", "value": 1e9, "source": "cvm"},
    ]

    c = make_client(catalog_then(lambda r: envelope(rows)))
    df = c.panel(["PETR4", "11222333000144"], start="2026-06-01", metrics=["close", "nav"])
    import pandas as pd

    assert list(df.index) == [pd.Timestamp("2026-06-01"), pd.Timestamp("2026-07-01")]
    assert pd.isna(df.loc["2026-06-01", ("11222333000144", "nav")])
    assert df.loc["2026-07-01", ("PETR4", "close")] == 41.0


def test_empty_panel_is_an_empty_frame_not_an_error():
    c = make_client(catalog_then(lambda r: envelope([])))
    df = c.panel(["ZZZZ9"], metrics=["close"], start="2025-01-01")
    assert df.empty


def test_server_errors_surface_with_the_servers_message():
    err = {"message": "option_chain requires p_prefix: a codneg prefix of at least 3 characters"}

    c = make_client(catalog_then(lambda r: httpx.Response(400, json={"error": err})))
    with pytest.raises(SiloError, match="requires p_prefix") as ei:
        c.option_chain("PE")
    assert ei.value.status == 400


def test_dates_serialize_iso():
    from datetime import date

    captured = {}

    def responder(request):
        captured["body"] = dict(request.url.params)
        return envelope([])

    c = make_client(catalog_then(responder))
    c.fund_nav("11222333000144", start=date(2019, 1, 1), end="2026-07-31")
    assert captured["body"]["from"] == "2019-01-01"
    assert captured["body"]["to"] == "2026-07-31"


# ---------------------------------------------------------------------------
# Gateway results use opaque cursors and an explicit partial-result flag.


def _page(req, rows, cursor=None):
    return envelope(rows, next_url=req.url.copy_with(query=f"cursor={cursor}".encode()) if cursor else None)


def _panel_rows(n, start=0, id_="PETR4", asset_class="equity", metric="close"):
    return [
        {"id": id_, "id_type": "ticker", "asset_class": asset_class,
         "date": f"2024-{(i // 28) % 12 + 1:02d}-{i % 28 + 1:02d}", "metric": metric,
         "value": float(i), "source": "b3_cotahist"}
        for i in range(start, start + n)
    ]


@pytest.mark.parametrize("route,run", [
    ("panel/panel", lambda c: c.panel("PETR4", "close", start="2025-01-02")),
    ("prices/index", lambda c: c.index_history("IBOV", start="2025-01-02")),
    ("fidc/cedentes", lambda c: c.fidc_cedentes(cedente="61064911000177", start="2025-01-02")),
])
def test_over_limit_includes_the_server_advice(route, run):
    def responder(req):
        assert req.url.path == V2 + "/" + route
        return httpx.Response(400, json={"error": {"code": "over_limit", "message": "More than 1,000 rows.",
                                                  "innererror": {"hint": "Narrow the window."}}})
    with pytest.raises(SiloOverCap) as exc:
        run(make_client(catalog_then(responder)))
    assert exc.value.status == 400
    assert exc.value.server_hint == "Narrow the window."
    assert exc.value.hint.startswith(exc.value.server_hint)


def test_other_400s_remain_plain_errors():
    c = make_client(catalog_then(lambda r: httpx.Response(400, json={"error": {"code": "bad_request"}})))
    with pytest.raises(SiloError) as exc:
        c.panel(["A", "B", "C", "D"], metrics=["close"], start="2025-01-01", wide=False)
    assert type(exc.value) is SiloError and exc.value.status == 400


@pytest.mark.parametrize("size", [1, 1000])
def test_panel_paging_uses_opaque_cursor_even_for_a_short_page(size):
    seen = []
    def responder(req):
        seen.append(dict(req.url.params))
        if len(seen) == 1:
            return _page(req, _panel_rows(size), "next")
        return _page(req, _panel_rows(1, size))
    c = make_client(catalog_then(responder))
    rows = list(c.iter_panel("PETR4", "close", start="2024-01-01"))
    assert rows == _panel_rows(size + 1)
    assert seen == [{"identifiers": "PETR4", "metric": "close", "freq": "month", "from": "2024-01-01"},
                    {"cursor": "next"}]


def test_panel_all_collects_and_pivots():
    c = make_client(catalog_then(lambda r: envelope(_panel_rows(2))))
    assert c.panel_all("PETR4", "close", start="2024-01-01", wide=False) == _panel_rows(2)
    frame = c.panel_all("PETR4", "close", start="2024-01-01", wide=True)
    assert list(frame["PETR4", "close"]) == [0, 1]


def test_wide_pivot_refuses_a_cnpj_that_files_under_two_families():
    rows = [
        {"id": "11726466000195", "id_type": "cnpj", "asset_class": "fi",
         "date": "2025-06-01", "metric": "nav", "value": 26520603.71, "source": "cvm"},
        {"id": "11726466000195", "id_type": "cnpj", "asset_class": "fidc",
         "date": "2025-06-01", "metric": "nav", "value": 26579571.83, "source": "cvm"},
    ]
    c = make_client(catalog_then(lambda r: envelope(rows)))
    with pytest.raises(ValueError) as exc:
        c.panel(["11726466000195"], start="2025-01-01", metrics=["nav"])
    assert "11726466000195" in str(exc.value) and "entity_type" in str(exc.value)
    # long rows are handed back untouched: the caller keeps asset_class
    assert len(c.panel(["11726466000195"], start="2025-01-01", metrics=["nav"], wide=False)) == 2


def test_unrepresentable_universe_filters_are_not_ignored():
    c = make_client(catalog_then(lambda _: pytest.fail("sent incomplete filters")))
    with pytest.raises(SiloError, match="no exact v2"):
        c.panel(None, metrics=["nav"], start="2025-01-01", entity_type="fidc", min_nav=1e7, min_months=12, wide=False)


def test_universe_mode_needs_a_family_client_side():
    c = make_client(catalog_then(lambda r: envelope([])))
    with pytest.raises(ValueError):
        c.panel(None, metrics=["nav"])
    with pytest.raises(ValueError):
        list(c.iter_panel([], metrics=["nav"]))


# ---------------------------------------------------------------------------
# v26 — the series functions refuse and page like the panel
# ---------------------------------------------------------------------------

def test_iter_fund_nav_refuses_to_page_without_a_family():
    c = make_client(lambda _: pytest.fail("reached network"))
    with pytest.raises(ValueError, match="entity_type"):
        list(c.iter_fund_nav("12345678000190", "", start="2026-10-01"))


@pytest.mark.parametrize("path,key,run", [
    ("/funds/nav", {"cnpj": "12345678000190", "family": "fidc"},
     lambda c: c.fund_nav_all("12345678000190", "fidc", start="2026-10-01")),
    ("/prices/index", {"index": "IBOV", "fields": "all"},
     lambda c: c.index_history_all("IBOV", start="2026-10-01")),
    ("/prices/forward", {"ticker": "IMAB11", "fields": "all"},
     lambda c: c.trade_consolidated_history_all("IMAB11", start="2026-10-01")),
])
def test_history_iterators_follow_gateway_pages(path, key, run):
    seen = []
    def respond(req):
        assert req.url.path == V2 + path
        seen.append(dict(req.url.params))
        if len(seen) == 1:
            return _page(req, [{"value": 0}], "opaque")
        return _page(req, [{"value": None}])
    assert run(make_client(respond)) == [{"value": 0}, {"value": None}]
    assert seen == [{**key, "from": "2026-10-01"}, {"cursor": "opaque"}]


def test_metric_coverage_is_served_and_separate_from_coverage():
    calls = []

    def responder(request):
        calls.append(request.url.path)
        return envelope([
            {"entity_type": "fidc", "metric": "delinquency",
             "first_period": "2025-01-31", "last_period": "2026-08-31",
             "filed_rows": 73259, "total_rows": 73259},
        ])

    c = make_client(catalog_then(responder))
    rows = c.metric_coverage()
    assert calls == [V2 + "/coverage/metrics"]
    assert rows[0]["first_period"] == "2025-01-31"


# ---------------------------------------------------------------------------
# pandas is a HARD dependency, not an extra.
#
# `panel()` defaults to `wide=True`, and the README and the
# notebooks all lead with a DataFrame — so while pandas was an optional extra,
# a bare `pip install silo-client` followed by the documented first call raised
# ImportError. Defaulting `wide=False` instead would have silently changed the
# return type under fifteen existing call sites, which is the worse failure.
# ---------------------------------------------------------------------------


def test_sdk_installs_its_request_validation_dependency():
    # Importing SiloClient also imports the v2 FIDC request models.
    import re

    project = (Path(__file__).resolve().parents[1] / "sdk" / "pyproject.toml").read_text()
    dependencies = re.search(r"^dependencies\s*=\s*\[([^\]]+)\]", project, re.MULTILINE)
    assert dependencies and "pydantic>=2" in dependencies.group(1)


def test_pandas_is_a_hard_dependency():
    """Not an extra: the documented first call must work on a bare install."""
    import re
    from pathlib import Path

    pyproject = (Path(__file__).resolve().parents[1] / "sdk" / "pyproject.toml").read_text()
    m = re.search(r"^dependencies\s*=\s*\[(?P<deps>[^\]]*)\]", pyproject, re.M)
    assert m, "sdk/pyproject.toml declares no [project] dependencies"
    assert "pandas" in m.group("deps"), (
        "pandas must be a hard dependency — panel() defaults to wide=True, so a "
        "bare install would otherwise fail on the documented first call"
    )


def test_panel_still_defaults_to_wide():
    """If this default ever flips, the dependency rationale above changes too."""
    import inspect

    sig = inspect.signature(SiloClient.panel)
    assert sig.parameters["wide"].default is True


def test_install_docs_do_not_advertise_a_pandas_extra():
    """The `[pandas]` extra is now a no-op; telling people to install it misleads."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for rel in ("sdk/README.md", "api-docs/v2/python.mdx"):
        text = (root / rel).read_text()
        assert "[pandas]" not in text, (
            f"{rel} still advertises the pandas extra, which no longer adds anything"
        )


# ---------------------------------------------------------------------------
# A bare string is ONE id / ONE metric, never its characters.
#
# `str` satisfies `Sequence[str]`, so `list("PETR4")` is ['P','E','T','R','4'] —
# five ids that do not exist. The server answers that with an empty panel and a
# 200, which reads as "no data for PETR4". Brackets stay optional, and the
# single-string case is spelled out rather than left to sequence semantics.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ids,metrics,expected_ids,expected_metrics", [
    ("PETR4", "close", "PETR4", "close"),
    (["PETR4"], ["close"], "PETR4", "close"),
    (("PETR4", "VALE3"), ("close", "nav"), "PETR4,VALE3", "close,nav"),
])
@pytest.mark.parametrize("iterator", [True, False])
def test_panel_normalises_bare_strings_and_sequences(ids, metrics, expected_ids, expected_metrics, iterator):
    calls = []
    def responder(req):
        calls.append(dict(req.url.params))
        return envelope([])
    c = make_client(catalog_then(responder))
    if iterator:
        list(c.iter_panel(ids, metrics, start="2025-01-01"))
    else:
        c.panel(ids, metrics, start="2025-01-01", wide=False)
    assert calls == [{"identifiers": expected_ids, "metric": expected_metrics, "freq": "month", "from": "2025-01-01"}]


def test_a_bare_metric_typo_names_the_metric_not_its_letters():
    c = make_client(catalog_then(lambda _: pytest.fail("bad metric reached gateway")))
    with pytest.raises(ValueError, match="clse"):
        c.panel("PETR4", metrics="clse", start="2025-01-01")


def _price_rows(ticker, n, start=0, rev="R1", field="close_adj"):
    return [
        {"ticker": ticker,
         "trade_date": f"2020-{1 + (start + i) // 28 % 12:02d}-{1 + (start + i) % 28:02d}",
         field: 10.0 + i, "data_revision": rev}
        for i in range(n)
    ]


@pytest.mark.parametrize("field,adjust", [(None, "split"), ("close", "none")])
def test_prices_collect_all_tickers_and_select_the_requested_price(field, adjust):
    pl = pytest.importorskip("polars")
    seen = []
    def respond(req):
        assert req.url.path == V2 + "/prices/history"
        params = req.url.params
        seen.append(dict(params))
        ticker = params.get("ticker") or params["cursor"]
        return _page(req, _price_rows(ticker, 1, start=int("cursor" in params), field=field or "close_adj"), params.get("ticker"))
    c = make_client(respond)
    frame = c.prices(["VALE3", "PETR4"], "2020-01-01", "2020-02-01", fields=field)
    assert frame.columns == ["ticker", "trade_date", field or "close_adj"]
    assert frame["trade_date"].dtype == pl.Date
    assert frame["ticker"].to_list() == ["PETR4", "PETR4", "VALE3", "VALE3"]
    for req, ticker in zip(seen[::2], ["VALE3", "PETR4"]):
        assert req == {"adjust": adjust, "ticker": ticker, "fields": "all", "from": "2020-01-01", "to": "2020-02-01"}
    assert seen[1::2] == [{"cursor": "VALE3"}, {"cursor": "PETR4"}]


@pytest.mark.parametrize("stabilises", [True, False])
def test_prices_restart_every_page_or_refuse_revisions(stabilises):
    pytest.importorskip("polars")
    from silo_client.client import REVISION_RETRIES
    calls = []
    def respond(req):
        calls.append(req.url)
        second = "cursor" in req.url.params
        revision = "B" if second or (stabilises and len(calls) > 2) else "A"
        return _page(req, _price_rows("PETR4", 1, start=int(second), rev=revision), None if second else "next")
    c = make_client(respond)
    if stabilises:
        assert c.prices("PETR4", "2020-01-01", "2020-02-01").height == 2
        assert len(calls) == 4
    else:
        with pytest.raises(SiloRevisionChanged):
            c.prices("PETR4", "2020-01-01", "2020-02-01")
        assert len(calls) == 2 * REVISION_RETRIES


def test_prices_collect_all_refusals_without_dropping_tickers():
    pytest.importorskip("polars")
    calls = []
    def respond(req):
        ticker = req.url.params["ticker"]
        calls.append(ticker)
        if ticker == "PETR4":
            return envelope(_price_rows(ticker, 1))
        return httpx.Response(400, json={"error": {"code": "bad_request", "message": "unknown ticker"}})
    with pytest.raises(SiloRefusals) as exc:
        make_client(respond).prices(["BAD", "PETR4", "BAD2"], "2020-01-01", "2020-02-01")
    assert set(exc.value.errors) == {"BAD", "BAD2"}
    assert calls == ["BAD", "PETR4", "BAD2"]


def test_iterator_rejects_cross_revision_pages_before_yielding_a_row():
    def respond(req):
        second = "cursor" in req.url.params
        return _page(req, _price_rows("PETR4", 1, rev="B" if second else "A"), None if second else "next")
    with pytest.raises(SiloRevisionChanged):
        next(make_client(respond).iter_quote_history("PETR4", "2020-01-01"))


def test_quote_history_all_is_the_iterator_collected():
    data = _price_rows("PETR4", 3)
    c = make_client(lambda r: envelope(data))
    expected = [{k: v for k, v in row.items() if k != "data_revision"} for row in data]
    assert c.quote_history_all("PETR4", "2020-01-01") == expected
    assert list(c.iter_quote_history("PETR4", "2020-01-01")) == expected


# The research seam (#419): research_universe and index_history
# ---------------------------------------------------------------------------

UNIVERSE = [
    # Rows as production held them on 2026-09-30.
    {"ticker": "PETR4", "isin": "BRPETRACNPR6", "first_observed": "2019-01-02",
     "last_observed": "2026-09-29", "n_sessions": 1900},
    # NATU3: one ISIN, no sessions between 2019-12 and 2025-07 -- inside the gap
    # the pair still matches the filter, by design.
    {"ticker": "NATU3", "isin": "BRNATUACNOR6", "first_observed": "2019-01-02",
     "last_observed": "2026-09-29", "n_sessions": 554},
    {"ticker": "ELET3", "isin": "BRELETACNOR6", "first_observed": "2019-01-02",
     "last_observed": "2025-11-07", "n_sessions": 1709},
    {"ticker": "AXIA3", "isin": "BRAXIAACNOR0", "first_observed": "2025-11-10",
     "last_observed": "2026-09-29", "n_sessions": 220},
]


def test_research_universe_is_one_call_and_returns_every_pair():
    calls = []

    def responder(request):
        calls.append(request.url.path)
        return envelope(UNIVERSE)

    c = make_client(catalog_then(responder))
    rows = c.research_universe()
    assert rows == UNIVERSE, "without as_of the survivors and the dead are all there"
    assert calls == [V2 + "/search/universe"]


def test_research_universe_as_of_is_the_survivorship_rule():
    c = make_client(catalog_then(lambda r: envelope(UNIVERSE)))
    on = lambda d: sorted(r["ticker"] for r in c.research_universe(as_of=d))  # noqa: E731
    # a rename is two rows and the pairs never overlap: ELET3 until 2025-11-07, AXIA3 from 2025-11-10
    assert on("2024-06-03") == ["ELET3", "NATU3", "PETR4"]
    assert on("2026-01-05") == ["AXIA3", "NATU3", "PETR4"]
    # bounds are inclusive on both sides
    assert on("2025-11-07") == ["ELET3", "NATU3", "PETR4"]
    assert on("2025-11-10") == ["AXIA3", "NATU3", "PETR4"]
    # before the tape nobody matches
    assert on("2018-12-31") == []
    # a date object works the same as a string
    from datetime import date as _d

    assert sorted(r["ticker"] for r in c.research_universe(as_of=_d(2024, 6, 3))) == ["ELET3", "NATU3", "PETR4"]


@pytest.mark.parametrize("path,key,run", [
    ("index", {"index": "IBOV"}, lambda c: c.index_history("IBOV", start="2025-12-30", end="2025-12-30")),
    ("forward", {"ticker": "IMAB11"}, lambda c: c.trade_consolidated_history("IMAB11", start="2025-12-30", end="2025-12-30")),
])
def test_price_history_never_uses_a_different_identifier_or_default(path, key, run):
    def respond(req):
        assert req.url.path == V2 + "/prices/" + path
        assert dict(req.url.params) == {**key, "from": "2025-12-30", "to": "2025-12-30", "fields": "all"}
        return envelope([{"level": 161125.37, "divisor_step": False}])
    assert run(make_client(respond)) == [{"level": 161125.37, "divisor_step": False}]

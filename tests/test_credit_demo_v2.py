"""Offline regression tests for the public credit demo."""
import json

import httpx
import pytest

from examples import mcp_credit_agent_demo as demo


def test_offline_checks_definitions_without_publishing_fixture_data(monkeypatch, capsys):
    monkeypatch.setattr(demo, "discover_tools", lambda: pytest.fail("network"))
    assert demo.main(["--offline", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report == {"mode": "offline", "operations": sorted([
        "coverage/catalog", "screens/delinquency-drivers", "fidc/tranches", "events/restatements",
    ])}


@pytest.mark.parametrize("token", ["", "   ", "silo_int_test", "sb_publishable_test"])
def test_only_user_tokens_can_start_a_live_run(token, monkeypatch):
    monkeypatch.setattr(demo, "discover_tools", lambda: pytest.fail("network"))
    with pytest.raises(ValueError, match="SILO_TOKEN"):
        demo.run_live_demo(token)


def test_mcp_discovery_is_keyless_and_requires_the_expected_tools(monkeypatch):
    tools = [{"name": name} for name in demo.TOOLS]

    def request(url, **kwargs):
        assert url.endswith("/functions/v1/silo-mcp-v2")
        assert kwargs["json"]["method"] == "tools/list" and not kwargs["follow_redirects"]
        assert set(kwargs["headers"]) == {"Accept"}
        payload = json.dumps({"id": 1, "result": {"tools": tools}})
        return httpx.Response(200, text=f"data: {payload}\n\n", request=httpx.Request("POST", url))

    monkeypatch.setattr(demo.httpx, "post", request)
    assert demo.discover_tools() == len(demo.TOOLS)
    tools.pop()
    with pytest.raises(ValueError, match="tool list"):
        demo.discover_tools()


@pytest.mark.parametrize("fail", ["tier", "partial", "error", None])
def test_live_reads_are_scoped_and_failed_enrichment_cannot_be_reported_as_empty(monkeypatch, fail):
    requests = []

    def handler(request):
        path = request.url.path.split("/silo-api/v2/")[1]
        params = dict(request.url.params)
        requests.append(path)
        tier, partial = "signed_in", False
        if path == demo.CATALOG:
            data = [{"version": 103}]
        elif path == demo.SCREEN:
            assert params["driver"] == "consistent_worsening"
            data = [{"cnpj": "00123456000199", "last_month": "2024-02-01",
                     "delta_pp": 6, "driver": "consistent_worsening", "fund_name": "fixture"}] * 2
        else:
            assert params["cnpj"] == "00123456000199" and params["from"] <= params["to"]
            if path == demo.TRANCHES:
                assert (params["from"], params["to"]) == ("2024-02-01", "2024-02-29")
            else:
                assert path == demo.EVENTS
                if fail == "error":
                    return httpx.Response(503)
                if fail == "tier":
                    tier = "anonymous"
                partial = fail == "partial"
            data = []
        return httpx.Response(200, json={"data": data, "meta": {"tier": tier, "partial": partial}})

    client = demo.SiloClient
    monkeypatch.setattr(demo, "discover_tools", lambda: 19)
    monkeypatch.setattr(demo, "SiloClient", lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs))
    if fail:
        with pytest.raises(demo.SiloError if fail == "error" else ValueError):
            demo.run_live_demo("synthetic", 1)
    else:
        report = demo.run_live_demo("synthetic", 1)
        assert report["screen_rows"] == 2 and len(report["review_leads"]) == 1
        assert report["review_leads"][0]["restatement_rows"] == 0
    assert requests == [demo.CATALOG, demo.SCREEN, demo.TRANCHES, demo.EVENTS]

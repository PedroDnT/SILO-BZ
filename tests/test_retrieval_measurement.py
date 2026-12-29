"""Research sampling and request accounting over the v2 interface."""

import datetime as dt
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk"))

from docs.reference.research import retrieval_measurement as bench  # noqa: E402


class Research:
    def __init__(self, *, tier="pro", incomplete=False):
        self.tier = tier
        self.incomplete = incomplete
        self.v2 = self
        self.requests = []

    def rpc(self, operation):
        assert operation == "my_tier"
        return self.tier

    def quote_latest(self, ticker):
        assert ticker == "PETR4"
        return [{"trade_date": "2026-10-02"}]

    def get(self, path, *, asset_class, **query):
        self.requests.append(asset_class)
        assert path == "prices/session"
        assert query == {"date": "2026-10-02", "board": "02", "fields": "all"}

        def collect(*, max_pages):
            assert max_pages > 1
            data = [
                {"ticker": "ODD", "lot": "odd", "volume": 999},
                {"ticker": "NULL", "lot": "standard", "volume": None},
                {"ticker": asset_class, "lot": "standard", "volume": 20 if asset_class == "unit" else 5},
            ]
            return SimpleNamespace(incomplete=self.incomplete, meta={"tier": self.tier}, data=data)

        return SimpleNamespace(collect=collect)


def test_sample_merges_complete_sessions_and_uses_only_traded_standard_lots():
    s = Research()
    last, rows = bench.pick_universe(s, 2)
    assert last == "2026-10-02"
    assert s.requests == ["equity", "unit"]
    assert [r["ticker"] for r in rows] == ["unit", "equity"]


@pytest.mark.parametrize("options, message", [
    ({"tier": "signed_in"}, "Pro session"),
    ({"incomplete": True}, "incomplete"),
    ({}, "Only 2 eligible"),
])
def test_never_rank_a_partial_sample(options, message):
    with pytest.raises(ValueError, match=message):
        bench.pick_universe(Research(**options), 3)


def test_thread_local_meter_counts_real_requests_without_cursors():
    meter = bench.Meter()
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={}))) as http:
        class Client:
            _http = http

            def quote_history_all(self, ticker, **params):
                assert params["fields"] == ["close"]
                for _ in range(2 if ticker == "A" else 1):
                    http.get("https://example.test/prices/history?cursor=private")
                return [{"trade_date": "2025-01-02"}]

        client = Client()
        meter.hook(client)
        report = bench.quotes(client, meter, ["A", "B"], "2025-01-01", "2025-01-02", 2)
        assert [r["requests"] for r in report["per_ticker"]] == [2, 1]
        assert len(meter.calls) == 3
        assert "private" not in str((report, meter.calls))


def test_status_instead_of_exception_body_and_url():
    exc = bench.SiloError(429, "private", "https://example.test/?cursor=private")
    assert bench.failure(exc) == "SiloError (HTTP 429)"
    assert bench.shift_years(dt.date(2024, 2, 29), -1) == dt.date(2023, 2, 28)

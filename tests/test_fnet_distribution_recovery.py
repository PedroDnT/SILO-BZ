"""Offline watchdog replay with a real redacted notice and synthetic register dates."""

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.pipeline import fnet_distribution as pipe


@pytest.mark.parametrize("option,value", [
    ("--from", "2020-05-01"), ("--to", "2020-05-01"),
    ("--max-docs", "0"), ("--budget-minutes", "200"),
])
def test_recovery_rejects_overrides(option, value):
    with pytest.raises(SystemExit, match="2"):
        pipe._parse_args(["--recovery", option, value])


async def test_cli_uses_fixed_caps(monkeypatch):
    monkeypatch.setenv("FNET_DISTRIBUTION_MAX_DOCS", "0")
    monkeypatch.setenv("FNET_DISTRIBUTION_BUDGET_MINUTES", "0")
    monkeypatch.setattr(pipe, "get_pg_client", MagicMock())

    async def check(self, start, end):
        assert self._recovery and (start, end) == pipe.daily_window(date.today())
        assert self._max_docs == 300 and self._budget == 1200
        return 0

    monkeypatch.setattr(pipe.FnetDistributionIngestor, "update", check)
    await pipe._main(["--recovery"])


@pytest.mark.parametrize("recovery", [True, False])
async def test_late_links_never_rewritten_by_recovery(monkeypatch, recovery):
    start, end = pipe.daily_window(date.today())
    pg, fetcher = MagicMock(), MagicMock()
    monkeypatch.setattr(pipe, "get_pg_client", lambda: pg)
    cursor = pg.cursor.return_value.__enter__.return_value
    cursor.description = [(k,) for k in ("fnet_id", "delivery_day", "stored_version", "linked_cnpjs")]
    cursor.fetchall.return_value = [
        (1, end + timedelta(days=1), 1, []),
        (2, end, None, []),
        (3, start, None, []),
        (4, start - timedelta(days=1), 1, []),
    ]
    body = (Path(__file__).parent / "fixtures/fnet/distribution/1384145.xml").read_bytes()
    fetcher.download = AsyncMock(return_value=(body, "text/xml", "notice.xml"))
    ing = pipe.FnetDistributionIngestor(fetcher=fetcher, recovery=recovery)
    stored, audit = [], []
    monkeypatch.setattr(ing, "_stored_body", lambda key: (body, "text/xml", "notice.xml"))
    monkeypatch.setattr(ing, "_store", lambda key, events, record: stored.append(key))
    monkeypatch.setattr(pipe, "upsert_rows", lambda client, table, rows, **kw: audit.extend(rows))
    if recovery:
        with pytest.raises(pipe.FnetDistributionIncomplete, match="2 out-of-window"):
            await ing.update(start, end)
        assert stored == [2, 3]
        assert audit[-1]["status"] == "error"
    else:
        await ing.update(start, end)
        assert stored == [1, 2, 3, 4]
        assert audit[-1]["status"] == "ok"
    assert "d.delivered_at::date AS delivery_day" in cursor.execute.call_args.args[0]
    assert [call.args[1] for call in fetcher.download.await_args_list] == [2, 3]


async def test_exhausted_retry_budget_does_not_clear_the_error(monkeypatch):
    pg = MagicMock()
    monkeypatch.setattr(pipe, "get_pg_client", lambda: pg)
    ing = pipe.FnetDistributionIngestor(fetcher=MagicMock(), recovery=True,
                                       clock=iter([0, 1201]).__next__)
    start, end = pipe.daily_window(date.today())
    monkeypatch.setattr(ing, "queue", lambda *a: [{"delivery_day": end, "fnet_id": 1}])
    audit = []
    monkeypatch.setattr(pipe, "upsert_rows", lambda client, table, rows, **kw: audit.extend(rows))
    with pytest.raises(pipe.FnetDistributionIncomplete, match="Recovery budget exhausted"):
        await ing.update(start, end)
    assert audit[-1]["status"] == "error"

"""Daily bulletin imports are independent, including on a bad lending day."""

import asyncio
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.fetchers.b3_bdi_fetcher import B3BdiEmpty, B3BdiTransient
from src.parsers import b3_bdi as bdi
from src.pipeline import b3_pipeline as pipeline
from src.pipeline import ingest_b3_lending as lending
from src.pipeline.ingest_log import PartialIngestError

FILES = Path(__file__).parent / "fixtures" / "b3_bdi"
SESSIONS = [date(2026, 9, day) for day in (8, 9, 10)]
EXPORTS = {
    "BTBLendingOpenPosition": "lending_open_position",
    "BTBLoanBalance": "loan_balance",
    "BTBTrade": "lending_trade",
    "SharesInvesVolum": "investor_participation",
    "SharesInvesVolumMonthly": "investor_participation_monthly",
    "InstrumentsEquities": "instruments_equities",
}
DOCS = [
    "lending_open_position", "lending_rate", "lending_trade", "investor_participation",
    "investor_participation_monthly", "index_portfolio", "instrument_registry",
]


@pytest.fixture
def bulletin(monkeypatch):
    """Exercise the real per-session fetch, parse and audit paths with offline exports."""
    failures = {}
    writes = {}

    def targets(conn, table, column):
        if table == bdi.TABLE_INVESTOR:
            return SESSIONS[:1]  # The September 10 export covers September 8.
        return SESSIONS[-1:]

    async def fetch(table, day, end=None):
        if (table, day) in failures:
            raise failures[table, day]
        assert day == SESSIONS[-1]
        return (FILES / f"{EXPORTS[table]}.csv").read_text(encoding="utf-8-sig")

    def save(conn, table, rows, *, conflict_columns):
        assert rows and conflict_columns
        writes[table] = writes.get(table, 0) + len(rows)
        return len(rows)

    provider = MagicMock()
    provider.fetch_table = AsyncMock(side_effect=fetch)
    provider.fetch_index_portfolio = AsyncMock(return_value=[{
        "index_code": "IBOV", "cod": "PETR4", "type": "PN",
        "header_date": "10/09/26", "part": "3,000", "theoricalQty": "1.000.000",
    }])
    monkeypatch.setenv("B3_INDEX_CODES", "IBOV")
    monkeypatch.setattr(pipeline, "get_pg_client", MagicMock)
    monkeypatch.setattr(lending, "known_sessions", lambda conn, **kw: SESSIONS)
    monkeypatch.setattr(lending, "sessions_to_fetch", targets)
    monkeypatch.setattr(lending, "upsert_rows", save)
    return pipeline.B3Ingestor(bdi_fetcher=provider), failures, writes


async def test_all_seven_tables_return_their_original_counts(bulletin, audit_log):
    ingestor, _, writes = bulletin
    assert await ingestor.daily_update_bdi() == writes
    assert len(writes) == 7
    assert [(r["doc_type"], r["status"]) for r in audit_log.finished] == [(d, "ok") for d in DOCS]


@pytest.mark.parametrize("exports,failed_docs", [
    (["BTBTrade"], ["lending_trade"]),
    (["BTBLendingOpenPosition", "SharesInvesVolum"], ["lending_open_position", "investor_participation"]),
    (["BTBLoanBalance", "SharesInvesVolumMonthly"], ["lending_rate", "investor_participation_monthly"]),
])
async def test_failed_exports_do_not_suppress_later_tables(bulletin, audit_log, exports, failed_docs):
    ingestor, failures, writes = bulletin
    for table in exports:
        failures[table, SESSIONS[-1]] = B3BdiTransient(f"{table} HTTP 500")
    with pytest.raises(PartialIngestError) as raised:
        await ingestor.daily_update_bdi()

    assert raised.value.rows == sum(writes.values()) > 0
    assert raised.value.totals == writes
    assert all(table in str(raised.value) for table in exports)
    assert [r["doc_type"] for r in audit_log.finished] == DOCS
    assert [r["doc_type"] for r in audit_log.finished if r["status"] == "error"] == failed_docs
    assert [r["run_id"] for r in audit_log.started] == [r["run_id"] for r in audit_log.finished]
    assert len(writes) == 7 - len(exports)
    assert writes[bdi.TABLE_INSTRUMENT] > 0


@pytest.mark.parametrize("days,expected", [
    (SESSIONS[-2:], ["ok", "error"]),
    ([SESSIONS[-1], date(2026, 9, 11)], ["error", "ok"]),
    ([date(2026, 12, 23), date(2026, 12, 28)], ["error", "error"]),
])
async def test_each_failed_trade_date_survives_other_writes(bulletin, audit_log, monkeypatch, days, expected):
    ingestor, failures, writes = bulletin
    original = lending.sessions_to_fetch

    def targets(conn, table, column):
        if table == bdi.TABLE_LENDING_TRADE:
            return days
        return original(conn, table, column)

    monkeypatch.setattr(lending, "sessions_to_fetch", targets)
    # Only Sep 10 has a fixture. The final case reproduces the two Dec 29 retry failures.
    failed = [day for day in days if day != SESSIONS[-1]]
    for day in failed:
        failures["BTBTrade", day] = B3BdiTransient("HTTP 500")
    with pytest.raises(PartialIngestError) as raised:
        await ingestor.daily_update_bdi()

    trades = [r for r in audit_log.finished if r["doc_type"] == "lending_trade"]
    assert [r["status"] for r in trades] == expected
    assert all(day.isoformat() in str(raised.value) for day in failed)
    assert sum(r["rows"] for r in trades) == writes.get(bdi.TABLE_LENDING_TRADE, 0)
    assert raised.value.totals.get(bdi.TABLE_LENDING_TRADE, 0) == writes.get(bdi.TABLE_LENDING_TRADE, 0)
    assert (bdi.TABLE_LENDING_TRADE in writes) == ("ok" in expected)
    assert raised.value.rows == sum(writes.values())
    assert writes[bdi.TABLE_INSTRUMENT] > 0


@pytest.mark.parametrize("method,tables", [
    ("ingest_lending", [bdi.TABLE_OPEN_POSITION, bdi.TABLE_LENDING_RATE]),
    ("ingest_investor_flow", [bdi.TABLE_INVESTOR, bdi.TABLE_INVESTOR_MONTHLY]),
])
async def test_individual_entry_points_stay_scoped(bulletin, audit_log, method, tables):
    ingestor, _, writes = bulletin
    assert await getattr(ingestor, method)() == writes
    assert list(writes) == tables
    assert len(audit_log.finished) == 2


async def test_failed_index_does_not_erase_its_sibling_or_skip_the_registry(bulletin, audit_log, monkeypatch):
    ingestor, _, writes = bulletin
    monkeypatch.setenv("B3_INDEX_CODES", "IBOV,IFIX")
    index = ingestor._bdi.fetch_index_portfolio
    index.side_effect = [index.return_value, B3BdiTransient("HTTP 500")]
    with pytest.raises(PartialIngestError, match="IFIX") as raised:
        await ingestor.daily_update_bdi()

    assert raised.value.rows == sum(writes.values())
    assert writes[bdi.TABLE_INSTRUMENT] > 0
    row = next(r for r in audit_log.finished if r["doc_type"] == "index_portfolio")
    assert row["status"] == "error"
    assert row["rows"] == writes[bdi.TABLE_INDEX_PORTFOLIO] == 1


async def test_unpublished_trade_export_is_still_skipped(bulletin, audit_log):
    ingestor, failures, writes = bulletin
    failures["BTBTrade", SESSIONS[-1]] = B3BdiEmpty("Nenhum resultado")
    counts = await ingestor.daily_update_bdi()
    assert counts == {**writes, bdi.TABLE_LENDING_TRADE: 0}
    assert [r["doc_type"] for r in audit_log.finished if r["status"] == "skipped"] == ["lending_trade"]


async def test_cancellation_stops_the_remaining_requests(bulletin, audit_log):
    ingestor, failures, writes = bulletin
    failures["BTBTrade", SESSIONS[-1]] = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await ingestor.daily_update_bdi()
    assert len(writes) == 2
    assert [r["doc_type"] for r in audit_log.finished] == DOCS[:3]

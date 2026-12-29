"""run_daily must surface sub-ingest failures instead of warning past them.

Motivation: every optional source (BACEN, ANBIMA, ETF market) used to be wrapped
in `try/except -> logger.warning`, so a broken source looked identical to a
healthy one in CI. That is how the ANBIMA ingest failed on every daily run for
months unnoticed, and it contradicts the repo's "no silent except" rule.

Contract now: all sources still run (one failure must not skip the rest), but the
process exits non-zero if any of them failed.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import src.pipeline.run_daily as rd


def _patches(cvm_totals=None, bacen=None, anbima=None, b3=None):
    """Patch the daily ingestors; each arg is either a return value or an Exception."""
    cvm = MagicMock()
    cvm.daily_update = AsyncMock(return_value=cvm_totals or {"cvm_fi_diario": 1})
    # A MagicMock for .failures is truthy and iterable — that would make every
    # healthy-path test fail once run_daily checks the CVM slice ledger.
    cvm.failures = []

    bacen_ing = MagicMock()
    bacen_ing.backfill = AsyncMock()
    if isinstance(bacen, Exception):
        bacen_ing.backfill.side_effect = bacen
    else:
        bacen_ing.backfill.return_value = bacen or {"bacen_sgs": 2}

    anbima_ing = MagicMock()
    anbima_ing.daily_update = AsyncMock()
    if isinstance(anbima, Exception):
        anbima_ing.daily_update.side_effect = anbima
    else:
        anbima_ing.daily_update.return_value = anbima or {"anbima_etf": 3}

    b3_ing = MagicMock()
    # Corporate events and cash dividends are NOT mocked: they left run_daily
    # for their own step (src/pipeline/run_b3_events.py). If run_daily awaited
    # either again, the plain MagicMock would raise, and every test here that
    # expects a clean run would fail.
    # The BDI lending/flow block (b3_pipeline.daily_update_bdi): it is
    # its own guarded await, so a plain MagicMock attribute would make every
    # daily-run test report a b3_bdi failure the code under test never had.
    b3_ing.daily_update_bdi = AsyncMock(return_value={"b3_lending_open_position": 0})
    b3_ing.daily_update = AsyncMock()
    if isinstance(b3, Exception):
        b3_ing.daily_update.side_effect = b3
    else:
        b3_ing.daily_update.return_value = b3 or {"b3_cotahist": 4}

    # IBGE (the IPCA item tree) is its own guarded block after BACEN; without
    # a mock it would try to open a real connection and report a failure the
    # code under test never had.
    ibge_ing = MagicMock()
    ibge_ing.daily_update = AsyncMock(return_value={"ibge_ipca_item_monthly": 457})
    # Tesouro Direto is its own guarded block after IBGE, for the same reason.
    tesouro_ing = MagicMock()
    tesouro_ing.daily_update = AsyncMock(return_value={"tesouro_direto_daily": 59})
    # BCB IF.data (#1456) is its own guarded block after Tesouro, same reason.
    ifdata_ing = MagicMock()
    ifdata_ing.daily_update = AsyncMock(return_value={"bcb_ifdata": 0})

    return (
        patch.object(rd, "CVMIngestor", return_value=cvm),
        patch.object(rd, "BacenIngestor", return_value=bacen_ing),
        patch.object(rd, "AnbimaIngestor", return_value=anbima_ing),
        _MultiPatch(
            patch.object(rd, "B3Ingestor", return_value=b3_ing),
            patch.object(rd, "IbgeIngestor", return_value=ibge_ing),
            patch.object(rd, "TesouroIngestor", return_value=tesouro_ing),
            patch.object(rd, "IfDataIngestor", return_value=ifdata_ing),
        ),
        cvm, bacen_ing, anbima_ing, b3_ing,
    )


class _MultiPatch:
    """Enter several patches as one, so the 4-tuple the tests unpack is kept."""

    def __init__(self, *patches):
        self._patches = patches

    def __enter__(self):
        for p in self._patches:
            p.__enter__()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.__exit__(*exc)
        return False


@pytest.mark.asyncio
async def test_all_healthy_exits_normally(monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    p1, p2, p3, p4, *_ = _patches()
    with p1, p2, p3, p4:
        await rd.main()  # no SystemExit


@pytest.mark.asyncio
async def test_one_failure_exits_nonzero(monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    p1, p2, p3, p4, *_ = _patches(anbima=RuntimeError("column does not exist"))
    with p1, p2, p3, p4:
        with pytest.raises(SystemExit) as exc:
            await rd.main()
    assert exc.value.code == 1


@pytest.mark.asyncio
async def test_earlier_failure_does_not_skip_later_sources(monkeypatch):
    """BACEN blowing up must not prevent ANBIMA or B3 from running."""
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    p1, p2, p3, p4, _cvm, _bacen, anbima_ing, b3_ing = _patches(
        bacen=RuntimeError("bacen down"))
    with p1, p2, p3, p4:
        with pytest.raises(SystemExit):
            await rd.main()
    anbima_ing.daily_update.assert_awaited()  # ran despite the earlier failure
    b3_ing.daily_update.assert_awaited()


@pytest.mark.asyncio
async def test_multiple_failures_all_reported(monkeypatch, caplog):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    p1, p2, p3, p4, *_ = _patches(
        bacen=RuntimeError("bacen down"),
        anbima=RuntimeError("anbima down"),
    )
    with p1, p2, p3, p4:
        with caplog.at_level("ERROR"):
            with pytest.raises(SystemExit):
                await rd.main()
    assert "2 source(s)" in caplog.text
    assert "bacen" in caplog.text and "anbima" in caplog.text


@pytest.mark.asyncio
async def test_run_daily_no_longer_scrapes_the_etf_market(monkeypatch):
    """The ETF snapshot left run_daily for the `etf-market` job (#868).

    With the token set, run_daily must not call it: the scrape sat ahead of
    ANALYZE, the apply and the deploy hook for up to 2,400 s. Its failure and
    skip contract is pinned in tests/test_run_etf_market.py.
    """
    monkeypatch.setenv("APIFY_TOKEN", "tok")
    p1, p2, p3, p4, *_ = _patches()
    etf = AsyncMock(side_effect=RuntimeError("must not run in run_daily"))
    with p1, p2, p3, p4, \
         patch("src.pipeline.ingest_etf_market.ingest_etf_market", new=etf):
        await rd.main()  # no SystemExit
    etf.assert_not_awaited()


@pytest.mark.asyncio
async def test_b3_failure_exits_nonzero(monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    p1, p2, p3, p4, *_ = _patches(b3=RuntimeError("cotahist 500"))
    with p1, p2, p3, p4:
        with pytest.raises(SystemExit) as exc:
            await rd.main()
    assert exc.value.code == 1


@pytest.mark.asyncio
async def test_partial_bdi_counts_reach_the_daily_summary_and_fail_the_job(caplog):
    p1, p2, p3, p4, *_, b3_ing = _patches()
    written = {"b3_lending_trade": 17, "b3_instrument_registry": 5}
    b3_ing.daily_update_bdi.side_effect = rd.BdiRunFailed(["lending trade timeout"], written)
    with p1, p2, p3, p4, caplog.at_level("INFO", logger="run_daily"):
        with pytest.raises(SystemExit) as exc:
            await rd.main()
    assert exc.value.code == 1
    summary = next(r for r in caplog.records if r.msg.startswith("Daily update done"))
    _, total, tables = summary.args
    assert {name: tables[name] for name in written} == written
    assert tables["b3_cotahist"] == 4
    assert total == sum(tables.values())
    assert "lending trade timeout" in caplog.text


@pytest.mark.asyncio
async def test_cvm_slice_failures_exit_nonzero_after_other_sources(monkeypatch):
    """CVMHostUnreachable per slice must fail the daily run, not only B3/BACEN.

    Run 33237536770 logged 44 CVM errors, upserted 0 CVM rows, then only
    went red because b3_corporate_events hit SSL EOF. BACEN/B3 must still
    run so a blocked CVM IP does not skip sources that work.
    """
    from src.pipeline.cvm_pipeline import CVMRunFailed, SliceFailure

    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    p1, p2, p3, p4, cvm, _bacen, anbima_ing, b3_ing = _patches()
    # daily_update raises once every slice ran (#691), with what did land.
    cvm.daily_update.side_effect = CVMRunFailed([
        SliceFailure("fii", "mensal_geral", 2026, None, "CVMHostUnreachable"),
        SliceFailure("securit", "cra_mensal", 2026, None, "CVMHostUnreachable"),
    ], {"cvm_fi_diario": 7})
    with p1, p2, p3, p4:
        with pytest.raises(SystemExit) as exc:
            await rd.main()
    assert exc.value.code == 1
    anbima_ing.daily_update.assert_awaited()
    b3_ing.daily_update.assert_awaited()

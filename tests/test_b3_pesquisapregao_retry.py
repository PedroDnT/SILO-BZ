"""Offline regression for PR261221.zip (24 Dec 2026): validate in the retry."""
from __future__ import annotations

import asyncio
import io
import struct
import time
import zipfile
from datetime import date, datetime
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.fetchers.b3_pesquisapregao_fetcher import (
    B3FileDownloadError, B3FileFetchError, B3FileNotPublished,
    B3PesquisaPregaoFetcher,
)
from src.pipeline import market_pipeline as mp

SESSION = date(2026, 12, 21)
NAME = "PR261221.zip"
CREATED = "2026-12-21T20:31:13"
XML = (
    '<Document><BizGrp><CreDtAndTm>' + CREATED + '</CreDtAndTm>'
    '<PricRpt><TradDt><Dt>2026-12-21</Dt></TradDt>'
    '<SctyId><TckrSymb>DI1F27</TckrSymb></SctyId>'
    '<FinInstrmAttrbts><AdjstdQt Ccy="BRL">96726.67</AdjstdQt>'
    '<AdjstdQtTax Ccy="BRL">13.55</AdjstdQtTax>'
    '</FinInstrmAttrbts></PricRpt></BizGrp></Document>'
).encode()


def pack(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buf.getvalue()


def report(xml=XML):
    # Reverse lexicographic order and include an earlier nested version.
    earlier = xml.replace(CREATED.encode(), b"2026-12-21T18:37:13")
    return pack({NAME: pack({"z_early.zip": pack({"z_early.xml": earlier}),
                             "a_latest.xml": xml})})


def crc_bad_member():
    inner = bytearray(pack({"report.xml": XML}))
    # Corrupt the member body, preserving central directory and stored CRC.
    offset = 30 + struct.unpack_from("<H", inner, 26)[0] + struct.unpack_from("<H", inner, 28)[0]
    inner[offset + len(XML) - 1] ^= 1
    return pack({NAME: bytes(inner)})


def crc_bad_latest_with_older_valid():
    earlier = XML.replace(CREATED.encode(), b"2026-12-21T18:37:13")
    inner = bytearray(pack({"z_early.xml": earlier, "a_latest.xml": XML}))
    offset = inner.rfind(XML)
    assert offset != -1
    inner[offset + len(XML) - 1] ^= 1
    return pack({NAME: bytes(inner)})


EMPTY = pack({})
VALID = report()
BAD_BODIES = [
    pytest.param(b"<html>maintenance</html>", id="html-200"),
    pytest.param(VALID[:-13], id="truncated-outer"),
    pytest.param(pack({NAME: pack({"report.xml": XML})[:-13]}), id="truncated-inner"),
    pytest.param(pack({NAME: pack({"report.xml": b"<Document/>"})}), id="missing-header"),
    pytest.param(crc_bad_member(), id="crc"),
    pytest.param(crc_bad_latest_with_older_valid(), id="latest-crc-no-fallback"),
    pytest.param(pack({NAME: pack({"version.zip": b"not a zip"})}), id="bad-version-zip"),
    pytest.param(b"", id="empty-http-body"),
]


def transport(monkeypatch, *steps):
    seen = []
    real = httpx.AsyncClient

    def handler(request):
        seen.append(request.url.params["filelist"])
        next_step = steps[min(len(seen)-1, len(steps)-1)]
        if isinstance(next_step, Exception):
            raise next_step
        if isinstance(next_step, int):
            return httpx.Response(next_step)
        return httpx.Response(200, content=next_step)

    class Client(real):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    return seen


def fetcher(**kwargs):
    return B3PesquisaPregaoFetcher(base_url="http://test.invalid/", **kwargs)


@pytest.mark.parametrize("bad", BAD_BODIES)
def test_invalid_body_retries_then_returns_exact_latest_version(monkeypatch, bad):
    seen = transport(monkeypatch, bad, VALID)
    waits = []

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    result = asyncio.run(fetcher(max_retries=3, retry_delay=2).fetch_price_report(SESSION))
    assert result == ("a_latest.xml", XML)
    assert seen == [NAME, NAME] and waits == [2]


@pytest.mark.parametrize("bad", BAD_BODIES)
def test_invalid_body_exhausts_the_same_attempt_budget(monkeypatch, bad):
    seen = transport(monkeypatch, bad)
    waits = []

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    with pytest.raises(B3FileFetchError, match="failed after 3 attempts") as exc:
        asyncio.run(fetcher(max_retries=3, retry_delay=2).fetch_price_report(SESSION))
    assert isinstance(exc.value, B3FileDownloadError) == (bad == b"")
    assert seen == [NAME]*3 and waits == [2, 4]


@pytest.mark.parametrize("payload", [EMPTY, pack({NAME: EMPTY})])
def test_legitimate_empty_pr_archive_does_not_retry(monkeypatch, payload):
    seen = transport(monkeypatch, payload, VALID)
    with pytest.raises(B3FileNotPublished):
        asyncio.run(fetcher(max_retries=3, retry_delay=0).fetch_price_report(SESSION))
    assert seen == [NAME]


def test_legitimate_empty_ts_archive_does_not_retry(monkeypatch):
    seen = transport(monkeypatch, EMPTY)
    with pytest.raises(B3FileNotPublished):
        asyncio.run(fetcher(max_retries=3, retry_delay=0).fetch_taxa_swap(SESSION))
    assert seen == ["TS261221.ex_"]


def test_ts_retry_keeps_sfx_and_latin1_contract(monkeypatch):
    good = pack({"TS261221.ex_": b"MZ" + pack({"TaxaSwap.txt": b"Taxa\xe7\xe3o"})})
    seen = transport(monkeypatch, pack({"TS261221.ex_": b"MZinvalid"}), good)
    assert asyncio.run(fetcher(max_retries=3, retry_delay=0).fetch_taxa_swap(SESSION)) == "Taxação"
    assert seen == ["TS261221.ex_"]*2


@pytest.mark.parametrize("steps,expected,n", [
    ((503, httpx.ConnectError("lost"), VALID), None, 3),
    ((503, 503, 503), B3FileDownloadError, 3),
    ((418, VALID), B3FileDownloadError, 1),
    ((b"bad ZIP", 503, 503), B3FileFetchError, 3),
    ((b"bad ZIP", 404, VALID), B3FileFetchError, 2),
])
def test_http_and_archive_error_classification(monkeypatch, steps, expected, n):
    seen = transport(monkeypatch, *steps)
    f = fetcher(max_retries=3, retry_delay=0)
    if expected is None:
        assert asyncio.run(f.fetch_price_report(SESSION)) == ("a_latest.xml", XML)
    else:
        with pytest.raises(expected) as exc:
            asyncio.run(f.fetch_price_report(SESSION))
        assert type(exc.value) is expected
    assert seen == [NAME]*n


def test_zero_attempt_setting_still_tries_once(monkeypatch):
    seen = transport(monkeypatch, b"bad", VALID)
    with pytest.raises(B3FileFetchError, match="after 1 attempts"):
        asyncio.run(fetcher(max_retries=0, retry_delay=0).fetch_price_report(SESSION))
    assert seen == [NAME]


def ingestor(monkeypatch, *steps, delay=0):
    seen = transport(monkeypatch, *steps)
    ing = mp.MarketIngestor(
        b3_fetcher=fetcher(max_retries=3, retry_delay=delay),
        client=MagicMock(), market_fetcher=MagicMock(), cotahist_fetcher=MagicMock(),
    )
    ing.futures_roots = ("DI1",)
    ing._no_session = AsyncMock(return_value=True)
    calls = []

    def upsert(client, table, rows, **kwargs):
        calls.append((table, rows, kwargs))
        return len(rows)

    monkeypatch.setattr(mp, "upsert_rows", upsert)
    return ing, seen, calls


def receipts(calls):
    return [row for table, rows, _ in calls if table == "cvm_ingest_log" for row in rows]


def facts(calls):
    return [(row, kw) for table, rows, kw in calls if table == "b3_futures_settlement" for row in rows]


def test_retry_success_has_one_receipt_and_preserves_source_provenance(monkeypatch):
    ing, seen, calls = ingestor(monkeypatch, b"bad ZIP", VALID)
    assert asyncio.run(ing.ingest_price_report(SESSION)) == 1
    audit = receipts(calls)
    assert [r["status"] for r in audit] == ["running", "ok"]
    assert len({r["run_id"] for r in audit}) == 1
    assert audit[-1]["rows_upserted"] == 1
    ((row, kw),) = facts(calls)
    assert row["trade_date"] == SESSION and row["report_created_at"] == datetime.fromisoformat(CREATED)
    assert row["ticker"] == "DI1F27" and row["raw"]["TckrSymb"] == "DI1F27"
    assert kw["conflict_columns"] == ",".join(mp.pr.CONFLICT)
    assert ing.failures == [] and seen == [NAME, NAME]
    ing._no_session.assert_not_called()


@pytest.mark.parametrize("steps", [(b"bad ZIP",), (b"bad ZIP", 503, 503), (b"bad ZIP", 404)])
def test_archive_failure_never_becomes_holiday_or_writes_facts(monkeypatch, steps):
    ing, seen, calls = ingestor(monkeypatch, *steps)
    assert asyncio.run(ing.ingest_price_report(SESSION)) == 0
    audit = receipts(calls)
    assert [r["status"] for r in audit] == ["running", "error"]
    assert len({r["run_id"] for r in audit}) == 1
    assert audit[-1]["rows_upserted"] == 0 and facts(calls) == []
    assert len(ing.failures) == 1 and ing.skips == []
    ing._no_session.assert_not_called()


@pytest.mark.parametrize("method,name", [
    ("ingest_price_report", NAME),
    ("ingest_reference_rates", "TS261221.ex_"),
])
def test_empty_archive_after_corruption_keeps_error_receipt(monkeypatch, method, name):
    ing, seen, calls = ingestor(monkeypatch, b"bad ZIP", EMPTY, VALID)
    assert asyncio.run(getattr(ing, method)(SESSION)) == 0
    audit = receipts(calls)
    assert [r["status"] for r in audit] == ["running", "error"]
    assert len({r["run_id"] for r in audit}) == 1
    assert "invalid archive" in audit[-1]["error_msg"]
    assert audit[-1]["rows_upserted"] == 0
    assert all(table == "cvm_ingest_log" for table, _, _ in calls)
    assert seen == [name, name] and len(ing.failures) == 1 and not ing.skips
    ing._no_session.assert_not_called()


def test_empty_archive_has_one_skipped_receipt_and_no_facts(monkeypatch):
    ing, seen, calls = ingestor(monkeypatch, EMPTY)
    assert asyncio.run(ing.ingest_price_report(SESSION)) == 0
    audit = receipts(calls)
    assert [r["status"] for r in audit] == ["running", "skipped"]
    assert len({r["run_id"] for r in audit}) == 1
    assert facts(calls) == [] and seen == [NAME] and not ing.failures
    ing._no_session.assert_not_called()


def test_recovered_wrong_session_still_errors_without_upsert(monkeypatch):
    wrong = report(XML.replace(b"<Dt>2026-12-21</Dt>", b"<Dt>2026-12-20</Dt>"))
    ing, seen, calls = ingestor(monkeypatch, b"bad ZIP", wrong)
    assert asyncio.run(ing.ingest_price_report(SESSION)) == 0
    assert receipts(calls)[-1]["status"] == "error"
    assert facts(calls) == [] and len(ing.failures) == 1


def test_daily_deadline_cancels_retry_backoff_and_receipts_remaining_slice(monkeypatch):
    monkeypatch.setenv("MARKET_B3_TIME_BUDGET_SECONDS", "0.15")
    ing, seen, calls = ingestor(monkeypatch, b"bad ZIP", VALID, delay=10)
    start = time.monotonic()
    totals = asyncio.run(ing._b3_daily(SESSION, SESSION))
    elapsed = time.monotonic() - start
    assert elapsed < 2 and seen == [NAME]  # no second GET or TS after the deadline
    assert totals == {"b3_price_report": 0, "b3_reference_rate": 0}
    audit = receipts(calls)
    assert len({r["run_id"] for r in audit}) == 2
    terminal = [r for r in audit if r["status"] != "running"]
    assert [(r["doc_type"], r["status"]) for r in terminal] == [
        ("b3_price_report", "error"), ("b3_reference_rate", "error")]
    assert len(ing.failures) == 2 and facts(calls) == []

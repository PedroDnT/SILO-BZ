"""Tesouro Direto: the Treasury's daily posted rates and prices per title.

The fixture copies rows of the live file as it read on 2026-11-16 (contract in
src/fetchers/tesouro_direto_fetcher.py). HTTP and the database are mocked.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import httpx
import pytest

from src.fetchers.tesouro_direto_fetcher import (
    CSV_URL, TesouroFetchError, TesouroUnreachable, fetch_csv, parse_csv,
)
from src.pipeline.tesouro_pipeline import (
    CONFLICT_COLUMNS, LOG_DOC_TYPE, LOG_ENTITY, TABLE, TesouroIngestor,
)

HEADER = (
    "Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;"
    "PU Compra Manha;PU Venda Manha;PU Base Manha"
)
CSV = "\n".join([
    HEADER,
    "Tesouro Selic;01/03/2031;13/11/2026;0,11;0,12;20211,26;20192,26;20192,26",
    "Tesouro Selic;01/03/2027;03/09/2026;-0,00;0,01;19813,70;19802,47;19802,47",
    "Tesouro IPCA+ com Juros Semestrais;15/08/2020;14/08/2020;-1,78;-1,66;0,00;0,00;3407,83",
    "Tesouro Prefixado com Juros Semestrais;01/01/2008;31/12/2004;17,14;17,24;849,02;847,13;895,37",
    "Tesouro IPCA+;15/05/2035;13/11/2026;7,51;7,63;1.765,32;1.748,01;1.748,01",
]).encode("ascii")


def test_rows_parse_with_the_natural_key_and_published_values():
    rows, dropped = parse_csv(CSV)
    assert dropped == 0
    assert len(rows) == 5
    first = rows[0]
    assert first == {
        "tipo_titulo": "Tesouro Selic",
        "data_vencimento": date(2031, 3, 1),
        "data_base": date(2026, 11, 13),
        "taxa_compra": Decimal("0.11"),
        "taxa_venda": Decimal("0.12"),
        "pu_compra": Decimal("20211.26"),
        "pu_venda": Decimal("20192.26"),
        "pu_base": Decimal("20192.26"),
    }


def test_negative_rates_are_kept_and_a_zero_price_is_null():
    rows, _ = parse_csv(CSV)
    ipca_2020 = rows[2]
    assert ipca_2020["taxa_compra"] == Decimal("-1.78")
    assert ipca_2020["pu_compra"] is None
    assert ipca_2020["pu_venda"] is None
    assert ipca_2020["pu_base"] == Decimal("3407.83")


def test_thousands_separator_from_the_metadata_sheet_parses():
    rows, _ = parse_csv(CSV)
    assert rows[4]["pu_compra"] == Decimal("1765.32")


def test_since_keeps_recent_base_dates_only():
    rows, _ = parse_csv(CSV, since=date(2026, 11, 1))
    assert {r["data_base"] for r in rows} == {date(2026, 11, 13)}


def test_a_bad_row_is_dropped_and_counted_never_guessed():
    bad = CSV + b"\nTesouro Selic;31/02/2031;13/11/2026;0,11;0,12;1,00;1,00;1,00" \
                b"\nTesouro Selic;01/03/2031;12/11/2026;n/d;0,12;1,00;1,00;1,00" \
                b"\nTesouro Selic;01/03/2031;11/11/2026;0,11;0,12;-1,00;1,00;1,00" \
                b"\n;01/03/2031;10/11/2026;0,11;0,12;1,00;1,00;1,00"
    rows, dropped = parse_csv(bad)
    assert len(rows) == 5
    assert dropped == 4


def test_a_changed_header_raises():
    with pytest.raises(TesouroFetchError, match="unexpected header"):
        parse_csv(CSV.replace(b"PU Base Manha", b"PU Base Tarde"))


def test_a_header_only_file_raises():
    with pytest.raises(TesouroFetchError, match="no rows"):
        parse_csv(HEADER.encode())


@pytest.fixture
def one_attempt(monkeypatch):
    monkeypatch.setenv("TESOURO_MAX_RETRIES", "1")
    monkeypatch.setenv("TESOURO_RETRY_DELAY", "0")
    monkeypatch.setenv("TESOURO_RELAY_MAX_RETRIES", "1")
    monkeypatch.setenv("TESOURO_RELAY_RETRY_DELAY", "0")
    monkeypatch.delenv("TESOURO_RELAY_URL", raising=False)
    monkeypatch.delenv("DJEN_RELAY_TOKEN", raising=False)


RELAY = "https://relay.example/functions/v1/tesouro-relay"


@pytest.fixture
def relay(one_attempt, monkeypatch):
    monkeypatch.setenv("TESOURO_RELAY_URL", RELAY)
    monkeypatch.setenv("DJEN_RELAY_TOKEN", "secret")


def _client_factory(handler):
    real = httpx.AsyncClient
    return lambda **kw: real(transport=httpx.MockTransport(handler), **kw)


@pytest.mark.asyncio
async def test_fetch_returns_the_body(one_attempt):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=CSV)

    with patch("httpx.AsyncClient", _client_factory(handler)):
        assert await fetch_csv() == CSV
    assert seen == [CSV_URL]


@pytest.mark.asyncio
async def test_a_persistent_error_raises(one_attempt):
    with patch("httpx.AsyncClient", _client_factory(lambda r: httpx.Response(503))):
        with pytest.raises(TesouroFetchError, match="failed after 1 attempts"):
            await fetch_csv()
    with patch("httpx.AsyncClient", _client_factory(lambda r: httpx.Response(404, text="gone"))):
        with pytest.raises(TesouroFetchError, match="HTTP 404"):
            await fetch_csv()


@pytest.mark.asyncio
async def test_a_refused_connection_names_the_error_class(one_attempt):
    def handler(request):
        raise httpx.ConnectError("")

    with patch("httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(TesouroUnreachable, match="failed after 1 attempts: ConnectError"):
            await fetch_csv()


@pytest.mark.asyncio
async def test_only_a_connection_failure_is_unreachable(one_attempt):
    # A 503 after every attempt is the host answering: it is not the tolerated class.
    with patch("httpx.AsyncClient", _client_factory(lambda r: httpx.Response(503))):
        with pytest.raises(TesouroFetchError) as info:
            await fetch_csv()
    assert not isinstance(info.value, TesouroUnreachable)


def test_the_default_retry_budget_waits_minutes_not_seconds(monkeypatch):
    from src.fetchers.tesouro_direto_fetcher import _retry_config

    monkeypatch.delenv("TESOURO_MAX_RETRIES", raising=False)
    monkeypatch.delenv("TESOURO_RETRY_DELAY", raising=False)
    attempts, delay = _retry_config()
    # linear backoff waits delay * n after try n, never after the last
    assert sum(delay * n for n in range(1, attempts)) >= 5 * 60


@pytest.mark.asyncio
async def test_daily_update_upserts_the_window_on_the_natural_key_and_logs_ok():
    upserts = []

    def fake_upsert(client, table, rows, conflict_columns=None):
        upserts.append((table, rows, conflict_columns))
        return len(rows)

    async def fake_fetch():
        return CSV

    with patch("src.pipeline.tesouro_pipeline.get_pg_client", return_value=MagicMock()), \
         patch("src.pipeline.tesouro_pipeline.fetch_csv", fake_fetch), \
         patch("src.pipeline.tesouro_pipeline.upsert_rows", fake_upsert), \
         patch("src.pipeline.ingest_log.upsert_rows", fake_upsert), \
         patch("src.pipeline.tesouro_pipeline.date") as fake_date:
        fake_date.today.return_value = date(2026, 11, 16)
        totals = await TesouroIngestor().daily_update()

    assert totals == {TABLE: 2}
    data = [u for u in upserts if u[0] == TABLE]
    assert len(data) == 1
    assert data[0][2] == CONFLICT_COLUMNS == "tipo_titulo,data_vencimento,data_base"
    assert {r["data_base"] for r in data[0][1]} == {date(2026, 11, 13)}
    log = [u for u in upserts if u[0] == "cvm_ingest_log"]
    assert log and log[-1][1][0]["entity"] == LOG_ENTITY
    assert log[-1][1][0]["doc_type"] == LOG_DOC_TYPE
    assert log[-1][1][0]["status"] == "ok"


@pytest.mark.asyncio
async def test_backfill_upserts_every_row():
    async def fake_fetch():
        return CSV

    captured = {}

    def fake_upsert(client, table, rows, conflict_columns=None):
        captured.setdefault(table, []).extend(rows)
        return len(rows)

    with patch("src.pipeline.tesouro_pipeline.get_pg_client", return_value=MagicMock()), \
         patch("src.pipeline.tesouro_pipeline.fetch_csv", fake_fetch), \
         patch("src.pipeline.tesouro_pipeline.upsert_rows", fake_upsert), \
         patch("src.pipeline.ingest_log.upsert_rows", fake_upsert):
        totals = await TesouroIngestor().backfill()
    assert totals == {TABLE: 5}


@pytest.mark.asyncio
async def test_a_fetch_failure_lands_an_error_row_and_raises():
    async def fake_fetch():
        raise TesouroFetchError("Tesouro Direto: HTTP 404: gone")

    logged = []

    def fake_upsert(client, table, rows, conflict_columns=None):
        logged.extend(rows)
        return len(rows)

    with patch("src.pipeline.tesouro_pipeline.get_pg_client", return_value=MagicMock()), \
         patch("src.pipeline.tesouro_pipeline.fetch_csv", fake_fetch), \
         patch("src.pipeline.tesouro_pipeline.upsert_rows", fake_upsert), \
         patch("src.pipeline.ingest_log.upsert_rows", fake_upsert):
        with pytest.raises(TesouroFetchError):
            await TesouroIngestor().daily_update()
    assert logged and logged[-1]["status"] == "error"


def _run_daily_unreachable(last_ok, today=date(2026, 11, 28), env=None):
    """daily_update with a refused connection; returns (outcome or exception, audit rows)."""
    async def fake_fetch():
        raise TesouroUnreachable("Tesouro Direto: failed after 6 attempts: ConnectError")

    logged = []

    def fake_upsert(client, table, rows, conflict_columns=None):
        logged.extend(rows)
        return len(rows)

    import asyncio
    import os
    with patch("src.pipeline.tesouro_pipeline.get_pg_client", return_value=MagicMock()), \
         patch("src.pipeline.tesouro_pipeline.fetch_csv", fake_fetch), \
         patch("src.pipeline.tesouro_pipeline.upsert_rows", fake_upsert), \
         patch("src.pipeline.ingest_log.upsert_rows", fake_upsert), \
         patch.object(TesouroIngestor, "_last_ok_load", return_value=last_ok), \
         patch.dict(os.environ, env or {}, clear=False), \
         patch("src.pipeline.tesouro_pipeline.date") as fake_date:
        fake_date.today.return_value = today
        try:
            result = asyncio.run(TesouroIngestor().daily_update())
        except Exception as exc:  # the test asserts on it
            result = exc
    return result, logged


def test_a_refused_connection_is_skipped_while_the_last_good_load_is_recent():
    result, logged = _run_daily_unreachable(last_ok=date(2026, 11, 25))
    assert result == {TABLE: 0}
    assert logged[-1]["status"] == "skipped"
    assert "last good load 2026-11-25" in logged[-1]["error_msg"]
    assert "ConnectError" in logged[-1]["error_msg"]


def test_a_refused_connection_raises_once_the_tolerance_has_passed():
    result, logged = _run_daily_unreachable(last_ok=date(2026, 11, 24))
    assert isinstance(result, TesouroUnreachable)
    assert logged[-1]["status"] == "error"
    never, _ = _run_daily_unreachable(last_ok=None)
    assert isinstance(never, TesouroUnreachable), "no good load on record: nothing to tolerate"
    off, _ = _run_daily_unreachable(last_ok=date(2026, 11, 28), env={"TESOURO_TOLERATE_DAYS": "0"})
    assert isinstance(off, TesouroUnreachable), "0 turns the tolerance off"


def test_the_backfill_never_tolerates_a_refused_connection():
    async def fake_fetch():
        raise TesouroUnreachable("Tesouro Direto: failed after 6 attempts: ConnectError")

    import asyncio
    with patch("src.pipeline.tesouro_pipeline.get_pg_client", return_value=MagicMock()), \
         patch("src.pipeline.tesouro_pipeline.fetch_csv", fake_fetch), \
         patch("src.pipeline.ingest_log.upsert_rows", lambda *a, **k: 1), \
         patch.object(TesouroIngestor, "_last_ok_load", return_value=date.today()):
        with pytest.raises(TesouroUnreachable):
            asyncio.run(TesouroIngestor().backfill())


# --- the São Paulo relay (#1201) ---------------------------------------------


def _direct_refused_then(relay_answer):
    """Direct host refuses the connection; the relay answers ``relay_answer``."""
    seen = []

    def handler(request):
        seen.append(request)
        if str(request.url) == CSV_URL:
            raise httpx.ConnectError("")
        return relay_answer(request)

    return handler, seen


@pytest.mark.asyncio
async def test_a_refused_direct_fetch_falls_back_to_the_relay(relay):
    handler, seen = _direct_refused_then(lambda r: httpx.Response(200, content=CSV))
    with patch("httpx.AsyncClient", _client_factory(handler)):
        assert await fetch_csv() == CSV
    assert [str(r.url) for r in seen] == [CSV_URL, RELAY]
    assert seen[1].headers["x-relay-token"] == "secret"
    assert seen[1].headers["x-region"] == "sa-east-1"
    assert "x-relay-token" not in seen[0].headers, "the token never goes to the Tesouro host"


@pytest.mark.asyncio
async def test_no_relay_configured_keeps_the_direct_error(one_attempt):
    handler, seen = _direct_refused_then(lambda r: httpx.Response(200, content=CSV))
    with patch("httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(TesouroUnreachable):
            await fetch_csv()
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_the_relay_is_not_used_when_the_host_answers_an_error(relay):
    # A 404 from the host is the host speaking: no relay, fail at once.
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(404, text="gone")

    with patch("httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(TesouroFetchError, match="HTTP 404"):
            await fetch_csv()
    assert seen == [CSV_URL]


@pytest.mark.asyncio
async def test_a_relay_502_stays_unreachable_so_the_tolerance_applies(relay):
    handler, _ = _direct_refused_then(
        lambda r: httpx.Response(502, text="host unreachable", headers={"x-relay-unreachable": "1"})
    )
    with patch("httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(TesouroUnreachable, match="ConnectError; relay: .*502"):
            await fetch_csv()


@pytest.mark.asyncio
async def test_an_upstream_502_through_the_relay_is_not_tolerated(relay):
    # The host itself answered 502: it is the host speaking, never a skip.
    handler, _ = _direct_refused_then(lambda r: httpx.Response(502, text="bad gateway"))
    with patch("httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(TesouroFetchError, match="relay: HTTP 502") as info:
            await fetch_csv()
    assert not isinstance(info.value, TesouroUnreachable)


@pytest.mark.asyncio
async def test_a_relay_that_cannot_be_reached_stays_unreachable(relay):
    def answer(request):
        raise httpx.ConnectError("")

    handler, _ = _direct_refused_then(answer)
    with patch("httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(TesouroUnreachable, match="relay: failed after 1 attempts: ConnectError"):
            await fetch_csv()


@pytest.mark.asyncio
async def test_a_wrong_relay_token_fails_loudly(relay):
    handler, _ = _direct_refused_then(lambda r: httpx.Response(401, text="bad token"))
    with patch("httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(TesouroFetchError, match="relay: HTTP 401") as info:
            await fetch_csv()
    assert not isinstance(info.value, TesouroUnreachable), "a misconfigured relay is never tolerated"

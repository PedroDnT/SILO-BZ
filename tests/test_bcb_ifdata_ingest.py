"""F2.AC2 and F2.AC3: the IF.data ingest raises on a failed Olinda call and is idempotent.

Offline: HTTP goes through httpx.MockTransport, the database is tests/fake_store.
FakeStore applies the same conflict-key upsert as _PgClient, so a second run
over the same pages is measured on the rows that would be stored.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from src.fetchers import bcb_ifdata_fetcher as f
from src.fetchers.bacen_fetcher import BacenFetchError, BacenSourceUnavailable
from src.pipeline import ingest_ifdata as ing
from src.pipeline.ingest_ifdata import IfDataIngestor, IfDataRunFailed
from src.pipeline.ingest_log import PartialIngestError
from tests.fake_store import FakeStore

FIXTURES = Path(__file__).parent / "fixtures" / "bcb_ifdata"
AM = "202406"


def _page(name: str) -> list:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))["value"]


PAGES = {
    (1, "1"): _page("valores_202406_t1_r1.json"),
    (1, "2"): _page("valores_202406_t1_r2.json"),
}
CADASTRO = _page("cadastro_202406.json")
ACCOUNTS = 9 + 17  # report 1 and report 2 columns in the fixtures


async def fake_cadastro(ano_mes):
    return list(CADASTRO) if ano_mes == AM else []


async def fake_valores(ano_mes, tipo, relatorio):
    return list(PAGES.get((tipo, relatorio), [])) if ano_mes == AM else []


class StoreBackedIngestor(IfDataIngestor):
    """Answers the "already stored?" queries from the fake store's tables."""

    def landed_slices(self, ano_mes):
        return {
            (r["tipo_instituicao"], r["relatorio"])
            for r in self._pg.tables.get(ing.VALUE_TABLE, []) if r["ano_mes"] == ano_mes
        }

    def institutions_landed(self, ano_mes):
        return any(r["ano_mes"] == ano_mes for r in self._pg.tables.get(ing.INSTITUTION_TABLE, []))

    def last_status(self, ano_mes, *, exclude_run=""):
        rows = [r for r in _log(self._pg)
                if (r["period_year"], r["period_month"]) == (int(ano_mes[:4]), int(ano_mes[4:]))
                and r["run_id"] != exclude_run]
        return rows[-1]["status"] if rows else None


def _log(store):
    return [r for r in store.tables.get("cvm_ingest_log", []) if r.get("entity") == "bcb_ifdata"]


def _ingestor(store, **kw):
    kw.setdefault("fetch_cadastro", fake_cadastro)
    kw.setdefault("fetch_valores", fake_valores)
    return StoreBackedIngestor(client=store, **kw)


# --- AC3: ON CONFLICT on the named constraint, second run changes no row count ---

def test_upserts_name_the_columns_of_the_named_constraints():
    sql = (Path(__file__).parents[1] / "src/store/migrations/108_bcb_ifdata.sql").read_text()
    assert "CONSTRAINT uq_bcb_ifdata_value UNIQUE NULLS NOT DISTINCT\n        (ano_mes, tipo_instituicao, relatorio, cod_inst, conta, grupo)" in sql
    assert "CONSTRAINT uq_bcb_ifdata_account UNIQUE NULLS NOT DISTINCT\n        (ano_mes, tipo_instituicao, relatorio, conta, grupo)" in sql
    assert ing.ACCOUNT_CONFLICT == "ano_mes,tipo_instituicao,relatorio,conta,grupo"
    assert "CONSTRAINT uq_bcb_ifdata_institution UNIQUE (cod_inst, ano_mes)" in sql
    assert ing.VALUE_CONFLICT == "ano_mes,tipo_instituicao,relatorio,cod_inst,conta,grupo"
    assert ing.INSTITUTION_CONFLICT == "cod_inst,ano_mes"


def test_the_pg_upsert_is_on_conflict_do_update_on_those_columns():
    from src.store.pg_client import _prepare_upsert

    rows = [{"cod_inst": "01604998", "ano_mes": AM, "tipo_instituicao": 1, "relatorio": "1",
             "conta": "78182", "grupo": None, "saldo": 1}]
    _, _, sql = _prepare_upsert("bcb_ifdata_value", rows, ing.VALUE_CONFLICT)
    assert f"ON CONFLICT ({ing.VALUE_CONFLICT}) DO UPDATE SET" in sql
    assert "IS DISTINCT FROM" in sql  # an unchanged row is not rewritten


async def test_backfill_twice_changes_no_row_count():
    store = FakeStore()
    await _ingestor(store).backfill(start=AM, end=AM)
    n_values = len(store.tables[ing.VALUE_TABLE])
    n_inst = len(store.tables[ing.INSTITUTION_TABLE])
    n_acc = len(store.tables[ing.ACCOUNT_TABLE])
    assert n_values == len(PAGES[(1, "1")]) + len(PAGES[(1, "2")]) == 78
    assert n_inst == 3
    assert n_acc == ACCOUNTS == 9 + 17

    await _ingestor(store).backfill(start=AM, end=AM)
    assert len(store.tables[ing.VALUE_TABLE]) == n_values
    assert len(store.tables[ing.INSTITUTION_TABLE]) == n_inst
    assert len(store.tables[ing.ACCOUNT_TABLE]) == n_acc
    assert all("nome_coluna" not in r for r in store.tables[ing.VALUE_TABLE])
    for table, rows, conflict in store.calls:
        if table == ing.VALUE_TABLE:
            assert conflict == ing.VALUE_CONFLICT
        elif table == ing.INSTITUTION_TABLE:
            assert conflict == ing.INSTITUTION_CONFLICT
        elif table == ing.ACCOUNT_TABLE:
            assert conflict == ing.ACCOUNT_CONFLICT
    log = _log(store)
    assert [r["status"] for r in log] == ["ok", "ok"]
    assert all(r["period_year"] == 2024 and r["period_month"] == 6 for r in log)


async def test_shared_codes_keep_the_same_fact_grain_and_clear_resolved_variants():
    store = FakeStore()
    current = CADASTRO + [dict(CADASTRO[0])]

    async def cadastro(ano_mes):
        return list(current)

    runner = _ingestor(store, fetch_cadastro=cadastro)
    for _ in range(2):
        await runner.backfill(start=AM, end=AM)
        assert len(store.tables[ing.INSTITUTION_TABLE]) == len(CADASTRO)
        assert len(store.tables[ing.VALUE_TABLE]) == 78
        variants = [row["source_variants"] for row in store.tables[ing.INSTITUTION_TABLE]
                    if row["source_variants"]]
        assert variants == [[CADASTRO[0], CADASTRO[0]]]
    current.pop()
    await runner.backfill(start=AM, end=AM)
    assert all(row["source_variants"] is None for row in store.tables[ing.INSTITUTION_TABLE])
    assert len(store.tables[ing.VALUE_TABLE]) == 78


def test_bank_recovery_entry_point_propagates_failure():
    from unittest.mock import AsyncMock

    failure = ing.IfDataRunFailed([("202606", BacenFetchError("register unavailable"))], 0)
    with patch.object(ing, "IfDataIngestor") as factory:
        daily = factory.return_value.daily_update = AsyncMock(side_effect=failure)
        with pytest.raises(ing.IfDataRunFailed, match="202606"):
            ing.main()
        daily.assert_awaited_once_with()
        factory.return_value.backfill.assert_not_called()


async def test_daily_second_run_fetches_nothing_and_writes_nothing():
    from datetime import date

    store = FakeStore()
    calls = []

    async def counting_valores(ano_mes, tipo, relatorio):
        calls.append((ano_mes, tipo, relatorio))
        return await fake_valores(ano_mes, tipo, relatorio)

    today = date(2024, 9, 15)  # last closed quarters: 202403, 202406
    first = await _ingestor(store, fetch_valores=counting_valores).daily_update(today)
    assert first == {"bcb_ifdata": 78 + 3 + ACCOUNTS}
    n_first = len(calls)
    assert n_first == 2 * len(f.TIPOS) * len(f.RELATORIOS)
    before = {t: len(r) for t, r in store.tables.items() if t != "cvm_ingest_log"}

    calls.clear()
    second = await _ingestor(store, fetch_valores=counting_valores).daily_update(today)
    assert second == {"bcb_ifdata": 0}
    assert (AM, 1, "1") not in calls and (AM, 1, "2") not in calls
    assert {t: len(r) for t, r in store.tables.items() if t != "cvm_ingest_log"} == before

    by_period = {}
    for r in _log(store):
        by_period.setdefault((r["period_year"], r["period_month"]), []).append(r)
    # 202403 is not published in the fixtures: skipped, never an empty ok.
    assert [r["status"] for r in by_period[(2024, 3)]] == ["skipped", "skipped"]
    second_202406 = by_period[(2024, 6)][-1]
    assert second_202406["status"] == "ok" and second_202406["rows_upserted"] == 0
    assert "nothing new" in second_202406["error_msg"]


async def test_daily_refetches_every_slice_after_a_failed_run():
    """Chunks commit one by one, so a failed slice may be partly stored: never skip it."""
    from datetime import date

    store = FakeStore()
    today = date(2024, 9, 15)  # a Sunday
    fail = {"on": True}
    calls = []

    async def flaky(ano_mes, tipo, relatorio):
        calls.append((ano_mes, tipo, relatorio))
        if fail["on"] and (ano_mes, tipo, relatorio) == (AM, 1, "2"):
            # Half of report 2 is stored, then the call dies (synthetic).
            store.upsert_rows(ing.VALUE_TABLE, parse_half(), conflict_columns=ing.VALUE_CONFLICT)
            raise BacenFetchError("olinda: HTTP 503")
        return await fake_valores(ano_mes, tipo, relatorio)

    with pytest.raises(IfDataRunFailed):
        await _ingestor(store, fetch_valores=flaky).daily_update(today)
    assert StoreBackedIngestor(client=store).last_status(AM) == "error"
    partial = len(store.tables[ing.VALUE_TABLE])

    fail["on"] = False
    calls.clear()
    await _ingestor(store, fetch_valores=flaky).daily_update(today)
    assert (AM, 1, "2") in calls and (AM, 1, "1") in calls  # forced, not skipped
    assert len(store.tables[ing.VALUE_TABLE]) == 78 > partial
    assert _log(store)[-1]["status"] == "ok"


def parse_half():
    from src.parsers.bcb_ifdata import parse_valores

    rows, _, _ = parse_valores(PAGES[(1, "2")], ano_mes=AM, tipo=1, relatorio="2")
    return rows[: len(rows) // 2]


async def test_monday_refetches_every_slice_of_stored_quarters():
    from datetime import date

    store = FakeStore()
    sunday, monday = date(2024, 9, 15), date(2024, 9, 16)
    await _ingestor(store).daily_update(sunday)
    calls = []

    async def counting(ano_mes, tipo, relatorio):
        calls.append((ano_mes, tipo, relatorio))
        return await fake_valores(ano_mes, tipo, relatorio)

    await _ingestor(store, fetch_valores=counting).daily_update(monday)
    assert (AM, 1, "1") in calls and (AM, 1, "2") in calls
    assert len(calls) == 2 * len(f.TIPOS) * len(f.RELATORIOS)
    assert len(store.tables[ing.VALUE_TABLE]) == 78


async def test_the_last_status_query_is_bounded_to_this_source_and_quarter():
    store = FakeStore(cursor_results=[("error",)])
    assert IfDataIngestor(client=store).last_status(AM, exclude_run="r1") == "error"
    sql, params = store.executed_queries[-1]
    assert "FROM cvm_ingest_log" in sql and "LIMIT 1" in sql and "run_id <> %s" in sql
    assert params == ("bcb_ifdata", "ifdata", 2024, 6, "r1")


async def test_a_failed_status_lookup_is_recorded_as_the_quarters_error_row():
    store = FakeStore()

    class BrokenLookup(StoreBackedIngestor):
        def last_status(self, ano_mes, *, exclude_run=""):
            raise RuntimeError("connection reset")

    from datetime import date

    with pytest.raises(IfDataRunFailed) as info:
        await BrokenLookup(client=store, fetch_cadastro=fake_cadastro,
                           fetch_valores=fake_valores).daily_update(date(2024, 9, 15))
    assert len(info.value.failures) == 2  # both quarters tried
    assert [r["status"] for r in _log(store)] == ["error", "error"]


async def test_a_json_answer_without_a_value_list_raises_never_reads_as_unpublished(fast_olinda):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"@odata.context": "x"})

    with patch("src.fetchers.bacen_fetcher.httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(BacenFetchError, match="no 'value' list"):
            await f.fetch_valores(AM, 1, "1")


async def test_the_upsert_chunks_follow_pg_clients_chunk_size(monkeypatch):
    monkeypatch.delenv("CVM_UPSERT_CHUNK_SIZE", raising=False)
    store = FakeStore()
    rows = [{"cod_inst": f"{i:08d}", "ano_mes": AM} for i in range(1201)]
    landed = [0]
    IfDataIngestor(client=store)._upsert(ing.INSTITUTION_TABLE, rows, ing.INSTITUTION_CONFLICT, landed)
    assert [len(c[1]) for c in store.calls] == [500, 500, 201] and landed == [1201]


async def test_dropped_rows_are_counted_on_the_audit_row():
    store = FakeStore()
    bad = dict(PAGES[(1, "1")][0], CodInst="bad")  # synthetic

    async def valores(ano_mes, tipo, relatorio):
        rows = await fake_valores(ano_mes, tipo, relatorio)
        return rows + [bad] if (tipo, relatorio) == (1, "1") else rows

    await _ingestor(store, fetch_valores=valores).backfill(start=AM, end=AM)
    row = _log(store)[-1]
    assert row["status"] == "ok"
    assert row["error_msg"] == "1 row(s) failed validation and were dropped"


# --- AC2: a failed Olinda call raises, writes an error audit row, lands no fallback ---

def _client_factory(handler):
    transport = httpx.MockTransport(handler)
    orig = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = transport
        return orig(*args, **kwargs)

    return factory


@pytest.fixture
def fast_olinda(monkeypatch):
    monkeypatch.setenv("BACEN_OLINDA_MAX_RETRIES", "2")
    monkeypatch.setenv("BACEN_OLINDA_RETRY_DELAY", "0")
    monkeypatch.setenv("BCB_IFDATA_MAX_RETRIES", "2")
    monkeypatch.setenv("BCB_IFDATA_RETRY_DELAY", "0")
    monkeypatch.setenv("BCB_IFDATA_PACE_SECONDS", "0")


async def test_failed_olinda_call_raises_and_writes_an_error_row(fast_olinda):
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        return httpx.Response(503, text="<html>503 Service Temporarily Unavailable</html>")

    store = FakeStore()
    with patch("src.fetchers.bacen_fetcher.httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(IfDataRunFailed) as info:
            await StoreBackedIngestor(client=store).backfill(start=AM, end=AM)

    (am, exc), = info.value.failures
    assert am == AM and isinstance(exc, BacenFetchError)
    assert len(hits) == 2  # the shared Olinda retry ran, then raised
    assert "IfDataCadastro" in hits[0] and "%40AnoMes=202406" in hits[0]
    assert ing.VALUE_TABLE not in store.tables and ing.INSTITUTION_TABLE not in store.tables
    (row,) = _log(store)
    assert row["status"] == "error"
    assert row["rows_upserted"] == 0
    assert "BacenSourceUnavailable" in row["error_msg"]  # an HTML 503 page: the source is down


_HTML_200 = '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"></head><body>BCB</body></html>'


async def test_an_html_page_with_200_is_retried_then_lands(fast_olinda):
    answers = [httpx.Response(200, text=_HTML_200),
               httpx.Response(200, json={"value": CADASTRO})]

    def handler(request: httpx.Request) -> httpx.Response:
        return answers.pop(0)

    with patch("src.fetchers.bacen_fetcher.httpx.AsyncClient", _client_factory(handler)):
        assert await f.fetch_cadastro(AM) == CADASTRO
    assert answers == []


async def test_an_html_page_every_time_uses_only_the_ifdata_budget(fast_olinda):
    """The shared Olinda retry (2 here) must not multiply this module's own (2 here)."""
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(1)
        return httpx.Response(200, text=_HTML_200)

    with patch("src.fetchers.bacen_fetcher.httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(BacenSourceUnavailable, match="IF.data .*failed after 2 attempts"):
            await f.fetch_cadastro(AM)
    assert len(hits) == 2


@pytest.mark.parametrize("response", [
    httpx.Response(403, text="Forbidden"), httpx.Response(200, text=_HTML_200),
])
async def test_a_transient_answer_that_persists_raises(fast_olinda, response):
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(1)
        return response

    with patch("src.fetchers.bacen_fetcher.httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(BacenFetchError, match="failed after 2 attempts"):
            await f.fetch_valores(AM, 1, "1")
    assert len(hits) == 2


async def test_an_olinda_error_envelope_is_not_retried(fast_olinda):
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(1)
        return httpx.Response(400, text='/*{"codigo":400,"mensagem":"Parametro invalido"}*/')

    with patch("src.fetchers.bacen_fetcher.httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(BacenFetchError, match="Parametro invalido"):
            await f.fetch_valores(AM, 1, "1")
    assert len(hits) == 1


async def test_a_failure_after_rows_landed_records_them_and_still_raises():
    store = FakeStore()

    async def failing(ano_mes, tipo, relatorio):
        if (tipo, relatorio) == (1, "2"):
            raise BacenFetchError("olinda: HTTP 503")
        return await fake_valores(ano_mes, tipo, relatorio)

    with pytest.raises(IfDataRunFailed) as info:
        await _ingestor(store, fetch_valores=failing).backfill(start=AM, end=AM)
    (_, exc), = info.value.failures
    assert isinstance(exc, PartialIngestError)
    assert isinstance(exc.__cause__, BacenFetchError)
    row = _log(store)[-1]
    assert row["status"] == "error"
    assert row["rows_upserted"] == 3 + 9 + len(PAGES[(1, "1")])  # register, r1 labels, r1 values
    assert not any(r["relatorio"] == "2" for r in store.tables[ing.VALUE_TABLE])


async def test_one_failed_quarter_does_not_skip_the_next():
    store = FakeStore()

    async def cadastro(ano_mes):
        if ano_mes == "202403":
            raise BacenFetchError("olinda: HTTP 503")
        return await fake_cadastro(ano_mes)

    with pytest.raises(IfDataRunFailed):
        await _ingestor(store, fetch_cadastro=cadastro).backfill(start="202403", end=AM)
    statuses = {(r["period_month"]): r["status"] for r in _log(store)}
    assert statuses == {3: "error", 6: "ok"}
    assert len(store.tables[ing.VALUE_TABLE]) == 78


async def test_a_contract_violation_raises_and_lands_nothing():
    store = FakeStore()

    async def valores(ano_mes, tipo, relatorio):
        rows = await fake_valores(ano_mes, tipo, relatorio)
        return [dict(r, AnoMes="202403") for r in rows]  # synthetic

    with pytest.raises(IfDataRunFailed):
        await _ingestor(store, fetch_valores=valores).backfill(start=AM, end=AM)
    assert ing.VALUE_TABLE not in store.tables


# --- wiring: run_backfill --ifdata-only runs alone ---

async def test_run_backfill_ifdata_only_runs_the_ifdata_backfill_alone(monkeypatch):
    import sys
    from unittest.mock import AsyncMock, MagicMock

    import src.pipeline.run_backfill as rb

    monkeypatch.setattr(sys, "argv", ["run_backfill", "--ifdata-only", "--ifdata-start", "202403", "--ifdata-end", AM])
    args = rb.parse_args()
    ingestor = MagicMock()
    ingestor.backfill = AsyncMock(return_value={"bcb_ifdata": 5})
    cvm = MagicMock()
    with patch("src.pipeline.ingest_ifdata.IfDataIngestor", return_value=ingestor), \
            patch.object(rb, "CVMIngestor", cvm), patch.object(rb, "BacenIngestor", cvm):
        await rb.main(args)
    ingestor.backfill.assert_awaited_once_with(start="202403", end=AM)
    cvm.assert_not_called()


def test_run_backfill_ifdata_defaults_to_2014q1(monkeypatch):
    import sys

    import src.pipeline.run_backfill as rb

    monkeypatch.setattr(sys, "argv", ["run_backfill", "--ifdata-only"])
    args = rb.parse_args()
    assert args.ifdata_start == f.FIRST_ANO_MES == "201403" and args.ifdata_end is None


async def test_a_batch_that_fails_mid_slice_leaves_the_committed_batches_counted(monkeypatch):
    monkeypatch.setenv("CVM_UPSERT_CHUNK_SIZE", "10")

    class FailsOnThirdValueBatch(FakeStore):
        n = 0
        sizes = []

        def replace_scoped_rows(self, table, rows, conflict_columns, **kw):
            FailsOnThirdValueBatch.sizes.append(len(rows))
            FailsOnThirdValueBatch.n += 1
            if FailsOnThirdValueBatch.n == 3:
                raise RuntimeError("server closed the connection")
            return super().replace_scoped_rows(table, rows, conflict_columns, **kw)

    store = FailsOnThirdValueBatch()
    with pytest.raises(IfDataRunFailed):
        await _ingestor(store).backfill(start=AM, end=AM)
    # Report 1 has 9 rows per institution: one whole institution per batch of <= 10.
    assert FailsOnThirdValueBatch.sizes == [9, 9, 9]
    stored = sum(len(store.tables[t]) for t in (ing.VALUE_TABLE, ing.INSTITUTION_TABLE, ing.ACCOUNT_TABLE))
    assert stored == 18 + 3 + 9  # two value batches, the register, report 1's labels
    row = _log(store)[-1]
    assert row["status"] == "error" and row["rows_upserted"] == stored


async def test_a_revised_page_replaces_each_institutions_rows_and_drops_stale_ones():
    store = FakeStore()
    await _ingestor(store).backfill(start=AM, end=AM)
    r1 = PAGES[(1, "1")]
    inst = "01604998"
    # Revision (synthetic): the institution drops account 78182 and moves 78183
    # under a group. Another institution vanishes from the page entirely.
    revised = []
    for rec in r1:
        if rec["CodInst"] == inst and rec["Conta"] == "78182":
            continue
        if rec["CodInst"] == inst and rec["Conta"] == "78183":
            rec = dict(rec, Grupo="Novo grupo")
        if rec["CodInst"] == "10013534":
            continue
        revised.append(rec)
    revised_rows = [r for r in revised]

    async def valores(ano_mes, tipo, relatorio):
        if (tipo, relatorio) == (1, "1"):
            return list(revised_rows)
        return await fake_valores(ano_mes, tipo, relatorio)

    await _ingestor(store, fetch_valores=valores).backfill(start=AM, end=AM)
    stored = [r for r in store.tables[ing.VALUE_TABLE] if r["relatorio"] == "1"]
    mine = {(r["conta"], r["grupo"]) for r in stored if r["cod_inst"] == inst}
    assert ("78182", None) not in mine          # removed balance is gone
    assert ("78183", None) not in mine          # moved balance is not double-counted
    assert ("78183", "Novo grupo") in mine
    # The institution absent from the page keeps every stored row.
    assert len([r for r in stored if r["cod_inst"] == "10013534"]) == 9


async def test_a_page_with_no_valid_rows_deletes_nothing():
    store = FakeStore()
    await _ingestor(store).backfill(start=AM, end=AM)
    before = len(store.tables[ing.VALUE_TABLE])

    async def valores(ano_mes, tipo, relatorio):
        rows = await fake_valores(ano_mes, tipo, relatorio)
        return [dict(r, CodInst="bad") for r in rows]  # synthetic: every row invalid

    await _ingestor(store, fetch_valores=valores).backfill(start=AM, end=AM)
    assert len(store.tables[ing.VALUE_TABLE]) == before


async def test_one_valid_and_one_rejected_balance_of_an_institution_keeps_the_stored_row():
    store = FakeStore()
    await _ingestor(store).backfill(start=AM, end=AM)
    inst = "01604998"
    key = lambda r: (r["cod_inst"], r["relatorio"], r["conta"], r["grupo"])
    stored_78183 = next(r for r in store.tables[ing.VALUE_TABLE] if key(r) == (inst, "1", "78183", None))

    async def valores(ano_mes, tipo, relatorio):
        rows = await fake_valores(ano_mes, tipo, relatorio)
        if (tipo, relatorio) != (1, "1"):
            return rows
        out = []
        for r in rows:
            if r["CodInst"] == inst and r["Conta"] == "78183":
                r = dict(r, Saldo="not a number")  # synthetic: the new version is rejected
            elif r["CodInst"] == inst and r["Conta"] == "78182":
                r = dict(r, Saldo=1.0)  # synthetic: a valid revision
            out.append(r)
        return out

    await _ingestor(store, fetch_valores=valores).backfill(start=AM, end=AM)
    now = {key(r): r for r in store.tables[ing.VALUE_TABLE]}
    assert now[(inst, "1", "78183", None)]["saldo"] == stored_78183["saldo"]  # kept, not deleted
    assert now[(inst, "1", "78182", None)]["saldo"] == Decimal("1.0")      # valid row upserted
    assert len(store.tables[ing.VALUE_TABLE]) == 78
    assert _log(store)[-1]["error_msg"] == "1 row(s) failed validation and were dropped"


async def test_a_rejected_row_with_no_usable_code_replaces_no_scope_of_the_slice():
    store = FakeStore()
    await _ingestor(store).backfill(start=AM, end=AM)

    async def valores(ano_mes, tipo, relatorio):
        rows = await fake_valores(ano_mes, tipo, relatorio)
        if (tipo, relatorio) != (1, "1"):
            return rows
        # synthetic: one institution's 78182 vanishes, and a row with a bad code appears
        rows = [r for r in rows if not (r["CodInst"] == "01604998" and r["Conta"] == "78182")]
        return rows + [dict(rows[0], CodInst="??")]

    await _ingestor(store, fetch_valores=valores).backfill(start=AM, end=AM)
    assert any(r["cod_inst"] == "01604998" and r["conta"] == "78182" and r["relatorio"] == "1"
               for r in store.tables[ing.VALUE_TABLE])


async def test_a_paged_answer_raises_and_fails_the_slice_without_replacing(fast_olinda):
    store = FakeStore()
    await _ingestor(store).backfill(start=AM, end=AM)
    before = sorted(map(repr, store.tables[ing.VALUE_TABLE]))

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "IfDataCadastro" in url:
            return httpx.Response(200, json={"value": CADASTRO})
        if "%40TipoInstituicao=1" in url and "%40Relatorio=%271%27" in url:
            # synthetic: the first page of report 1 only, with a page link
            return httpx.Response(200, json={
                "value": PAGES[(1, "1")][:5],
                "@odata.nextLink": "https://olinda.example/next?$skip=5",
            })
        return httpx.Response(200, json={"value": []})

    with patch("src.fetchers.bacen_fetcher.httpx.AsyncClient", _client_factory(handler)):
        with pytest.raises(IfDataRunFailed) as info:
            await StoreBackedIngestor(client=store).backfill(start=AM, end=AM)
    (_, exc), = info.value.failures
    cause = exc.__cause__ if isinstance(exc, PartialIngestError) else exc
    assert isinstance(cause, BacenFetchError) and "nextLink" in str(cause)
    assert sorted(map(repr, store.tables[ing.VALUE_TABLE])) == before  # nothing replaced
    assert _log(store)[-1]["status"] == "error"


async def test_a_published_quarter_with_no_valid_row_is_an_error_not_an_empty_ok():
    store = FakeStore()

    async def cadastro(ano_mes):
        return [dict(r, CodInst="bad") for r in await fake_cadastro(ano_mes)]  # synthetic

    async def valores(ano_mes, tipo, relatorio):
        return [dict(r, CodInst="bad") for r in await fake_valores(ano_mes, tipo, relatorio)]  # synthetic

    with pytest.raises(IfDataRunFailed) as info:
        await _ingestor(store, fetch_cadastro=cadastro, fetch_valores=valores).backfill(start=AM, end=AM)
    (_, exc), = info.value.failures
    assert isinstance(exc, ing.IfDataNoValidRows)
    row = _log(store)[-1]
    assert row["status"] == "error" and row["rows_upserted"] == 0
    assert f"({3 + 78} dropped)" in row["error_msg"]
    assert ing.VALUE_TABLE not in store.tables

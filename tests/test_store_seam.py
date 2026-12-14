"""Tests for the Store seam, COPY FROM STDIN staging fast-path, and ingestor DI."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, List, Tuple
from unittest.mock import AsyncMock

import pytest

import src.store.pg_client as pg
from src.pipeline.anbima_pipeline import AnbimaIngestor
from src.pipeline.bacen_pipeline import BacenIngestor
from src.pipeline.ibge_pipeline import IbgeIngestor
from src.pipeline.tesouro_pipeline import TesouroIngestor
from tests.fake_store import FakeStore


# ---------------------------------------------------------------------------
# Fake COPY-capable cursor & client
# ---------------------------------------------------------------------------


class CopyCursor:
    """Fake cursor recording SQL statements and COPY FROM STDIN payloads."""

    def __init__(self, fail_on_copy: Exception | None = None) -> None:
        self.statements: List[str] = []
        self.copies: List[Tuple[str, str]] = []
        self._fail_on_copy = fail_on_copy
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> None:
        self.statements.append(sql)

    def copy_expert(self, sql: str, file: Any) -> None:
        payload = file.read()
        self.copies.append((sql, payload))
        if self._fail_on_copy is not None:
            raise self._fail_on_copy

    def close(self) -> None:
        self.closed = True


class PlainCursor:
    """Fake cursor without ``copy_expert`` to verify safe fallback."""

    def __init__(self) -> None:
        self.statements: List[str] = []
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> None:
        self.statements.append(sql)

    def close(self) -> None:
        self.closed = True


class CopyClient:
    """Minimal client yielding queued cursors for COPY staging tests."""

    def __init__(self, cursors: List[Any]) -> None:
        self._cursors = list(cursors)
        self.reconnects = 0

    @contextmanager
    def cursor(self):
        cur = self._cursors.pop(0)
        try:
            yield cur
        finally:
            cur.close()

    def reconnect(self) -> None:
        self.reconnects += 1


# ---------------------------------------------------------------------------
# Store Protocol & _PgClient seam
# ---------------------------------------------------------------------------


class TestStoreSeam:
    def test_fake_store_and_pg_client_satisfy_store_protocol(self, monkeypatch):
        from tests.test_pg_pool import FakePool

        monkeypatch.setattr(pg.psycopg2.pool, "ThreadedConnectionPool", FakePool)
        pg_client = pg._PgClient("postgresql://stub", pool_size=2)
        fake = FakeStore()

        assert isinstance(pg_client, pg.Store)
        assert isinstance(fake, pg.Store)

    def test_module_upsert_rows_delegates_to_store_method(self):
        store = FakeStore()
        n = pg.upsert_rows(
            store,
            "my_table",
            [{"k": 1, "v": "a"}, {"k": 1, "v": "b"}],
            conflict_columns="k",
        )
        assert n == 1
        assert store.rows("my_table") == [{"k": 1, "v": "b"}]

    def test_module_replace_scoped_rows_delegates_to_store_method(self):
        store = FakeStore()
        store.upsert_rows(
            "cda",
            [
                {"cnpj": "1", "period": "2026-01-01", "asset": "A", "v": 10},
                {"cnpj": "1", "period": "2026-01-01", "asset": "B", "v": 20},
                {"cnpj": "2", "period": "2026-01-01", "asset": "C", "v": 30},
            ],
            conflict_columns="cnpj,period,asset",
        )
        stats: dict = {}
        n = pg.replace_scoped_rows(
            store,
            "cda",
            [{"cnpj": "1", "period": "2026-01-01", "asset": "A", "v": 15}],
            "cnpj,period,asset",
            nulls_distinct=False,
            stats=stats,
        )
        assert n == 1
        assert stats["rows_deleted"] == 1
        assert store.rows("cda") == [
            {"cnpj": "1", "period": "2026-01-01", "asset": "A", "v": 15},
            {"cnpj": "2", "period": "2026-01-01", "asset": "C", "v": 30},
        ]

    def test_pg_client_methods_match_module_wrappers(self, monkeypatch):
        from tests.test_pg_pool import FakePool

        monkeypatch.setattr(pg.psycopg2.pool, "ThreadedConnectionPool", FakePool)
        executed = []
        monkeypatch.setattr(
            pg.psycopg2.extras,
            "execute_values",
            lambda cur, sql, values, page_size=None: executed.append((sql, values)),
        )
        client = pg._PgClient("postgresql://stub", pool_size=2)
        n = client.upsert_rows(
            "demo",
            [{"id": 1, "val": "x"}, {"id": 2, "val": "y"}],
            conflict_columns="id",
        )
        assert n == 2
        assert len(executed) == 1
        assert "ON CONFLICT (id) DO UPDATE SET" in executed[0][0]
        assert "IS DISTINCT FROM" in executed[0][0]


# ---------------------------------------------------------------------------
# COPY FROM STDIN staging fast-path
# ---------------------------------------------------------------------------


class TestCopyStagingUpsert:
    def test_copy_upsert_streams_to_temp_stage_and_merges_with_is_distinct_from(self):
        cur = CopyCursor()
        client = CopyClient([cur])
        rows = [
            {
                "cnpj": "00017024000153",
                "dt": date(2026, 11, 30),
                "vl": Decimal("123.45"),
                "flag": True,
                "note": "line1\nline2\t\\slash",
                "empty_val": None,
                "raw": {"CNPJ_FUNDO": "00.017.024/0001-53", "EXTRA": "kept"},
            },
            # Duplicate conflict key: last write wins
            {
                "cnpj": "00017024000153",
                "dt": date(2026, 11, 30),
                "vl": Decimal("999.99"),
                "flag": False,
                "note": "line1\nline2\t\\slash",
                "empty_val": None,
                "raw": {"CNPJ_FUNDO": "00.017.024/0001-53", "EXTRA": "kept2"},
            },
        ]

        n = pg.copy_upsert_rows(client, "cvm_fi_diario", rows, conflict_columns="cnpj,dt")
        assert n == 1
        assert cur.statements[0] == "BEGIN"
        assert "CREATE TEMP TABLE _copy_stage ON COMMIT DROP AS" in cur.statements[1]
        assert "INSERT INTO cvm_fi_diario" in cur.statements[2]
        assert "SELECT cnpj, dt, vl, flag, note, empty_val, raw FROM _copy_stage" in cur.statements[2]
        assert "ON CONFLICT (cnpj,dt) DO UPDATE SET" in cur.statements[2]
        assert "IS DISTINCT FROM" in cur.statements[2]
        assert cur.statements[3] == "COMMIT"

        assert len(cur.copies) == 1
        copy_sql, payload = cur.copies[0]
        assert copy_sql == "COPY _copy_stage (cnpj, dt, vl, flag, note, empty_val, raw) FROM STDIN"
        lines = payload.splitlines()
        assert len(lines) == 1
        fields = lines[0].split("\t")
        assert fields[0] == "00017024000153"
        assert fields[1] == "2026-11-30"
        assert fields[2] == "999.99"
        assert fields[3] == "f"
        assert fields[4] == "line1\\nline2\\t\\\\slash"
        assert fields[5] == "\\N"
        # CNPJ_FUNDO stripped from raw; EXTRA preserved
        assert fields[6] == '{"EXTRA": "kept2"}'

    def test_copy_upsert_falls_back_to_execute_values_when_cursor_lacks_copy_expert(
        self, monkeypatch
    ):
        captured = []
        monkeypatch.setattr(
            pg.psycopg2.extras,
            "execute_values",
            lambda cur, sql, values, page_size=None: captured.append((sql, values)),
        )
        cur = PlainCursor()
        client = CopyClient([cur])
        n = pg.upsert_rows(
            client,
            "demo",
            [{"k": 1, "v": "a"}],
            conflict_columns="k",
            use_copy=True,
        )
        assert n == 1
        assert len(captured) == 1
        assert "INSERT INTO demo (k, v) VALUES %s" in captured[0][0]
        assert captured[0][1] == [(1, "a")]

    def test_copy_and_execute_values_write_the_same_json_text(self, monkeypatch):
        """A Json value keeps its own dumps on the COPY path (Codex P1, #1258).

        A caller's serializer that handles Decimal must not succeed through
        execute_values and fail once the batch reaches the COPY threshold.
        """
        import json
        import re

        from psycopg2.extras import Json

        def dumps_decimal(obj):
            return json.dumps(obj, default=lambda o: str(o) if isinstance(o, Decimal) else o)

        def batch():
            return [
                {
                    "k": 1,
                    "doc": Json({"vl": Decimal("1.50"), "nome": "ação"}, dumps=dumps_decimal),
                    "meta": {"a": [1, 2], "nome": "ação"},
                }
            ]

        captured = []
        monkeypatch.setattr(
            pg.psycopg2.extras,
            "execute_values",
            lambda cur, sql, values, page_size=None: captured.append(values),
        )
        monkeypatch.delenv("CVM_COPY_THRESHOLD", raising=False)
        pg.upsert_rows(CopyClient([PlainCursor()]), "demo", batch(), conflict_columns="k")
        (values_row,) = captured[0]
        via_values = [v.dumps(v.adapted) for v in values_row[1:]]

        cur = CopyCursor()
        pg.copy_upsert_rows(CopyClient([cur]), "demo", batch(), conflict_columns="k")
        # Decode COPY TEXT escapes the way the server does before comparing.
        unescape = {"\\": "\\", "t": "\t", "n": "\n", "r": "\r"}
        via_copy = [
            re.sub(r"\\(.)", lambda m: unescape[m.group(1)], f)
            for f in cur.copies[0][1].rstrip("\n").split("\t")[1:]
        ]

        assert via_copy == via_values
        assert via_copy[0] == '{"vl": "1.50", "nome": "a\\u00e7\\u00e3o"}'

    def test_copy_upsert_retries_on_transient_error_and_rolls_back(self, monkeypatch):
        monkeypatch.setattr(pg, "_RETRY_DELAYS", (1,))
        monkeypatch.setattr(pg.time, "sleep", lambda _: None)

        bad_cur = CopyCursor(fail_on_copy=RuntimeError("SSL SYSCALL error: EOF detected"))
        good_cur = CopyCursor()
        client = CopyClient([bad_cur, good_cur])

        n = pg.copy_upsert_rows(
            client, "demo", [{"k": 1, "v": "ok"}], conflict_columns="k"
        )
        assert n == 1
        assert "ROLLBACK" in bad_cur.statements
        assert "COMMIT" not in bad_cur.statements
        assert good_cur.copies == bad_cur.copies
        assert good_cur.statements[-1] == "COMMIT"
        assert client.reconnects == 1

    def test_copy_upsert_non_transient_error_rolls_back_and_raises_immediately(self):
        bad_cur = CopyCursor(fail_on_copy=ValueError("bad column type"))
        client = CopyClient([bad_cur])
        with pytest.raises(ValueError, match="bad column type"):
            pg.copy_upsert_rows(client, "demo", [{"k": 1, "v": "x"}], conflict_columns="k")
        assert "ROLLBACK" in bad_cur.statements
        assert client.reconnects == 0

    def test_copy_upsert_all_key_columns_uses_do_nothing(self):
        cur = CopyCursor()
        client = CopyClient([cur])
        n = pg.copy_upsert_rows(client, "demo", [{"k": 1}], conflict_columns="k")
        assert n == 1
        assert "ON CONFLICT (k) DO NOTHING" in cur.statements[2]

    def test_copy_upsert_chunks_large_batches(self, monkeypatch):
        monkeypatch.setenv("CVM_UPSERT_CHUNK_SIZE", "2")
        curs = [CopyCursor(), CopyCursor(), CopyCursor()]
        client = CopyClient(curs)
        rows = [{"k": i, "v": f"v{i}"} for i in range(5)]
        n = pg.copy_upsert_rows(client, "demo", rows, conflict_columns="k")
        assert n == 5
        assert [len(c.copies[0][1].splitlines()) for c in curs] == [2, 2, 1]

    def test_copy_threshold_env_switches_upsert_rows_to_copy(self, monkeypatch):
        monkeypatch.setenv("CVM_COPY_THRESHOLD", "2")
        cur = CopyCursor()
        client = CopyClient([cur])

        n = pg.upsert_rows(
            client,
            "demo",
            [{"k": 1, "v": "a"}, {"k": 2, "v": "b"}],
            conflict_columns="k",
        )
        assert n == 2
        assert len(cur.copies) == 1

    def test_copy_upsert_empty_rows_is_noop(self):
        client = CopyClient([])
        assert pg.copy_upsert_rows(client, "demo", [], conflict_columns="k") == 0


# ---------------------------------------------------------------------------
# Uniform DI on the 4 ingestors using FakeStore (zero global monkeypatching)
# ---------------------------------------------------------------------------


class TestIngestorDependencyInjection:
    @pytest.mark.asyncio
    async def test_bacen_ingestor_di_with_fake_store(self):
        store = FakeStore(cursor_results=[(None,)])
        fake_bacen = AsyncMock()
        fake_bacen.get_sgs_series = AsyncMock(
            side_effect=[
                [{"date": "2026-11-28", "SELIC_META": 11.25}],
                [{"date": "2026-10-01", "DBGG_PIB": 78.5}],
                [{"date": "2026-10-01", "ICBR": 410.2}],
            ]
        )
        ing = BacenIngestor(client=store, bacen_client=fake_bacen)

        n = await ing.ingest_sgs("2026-11-01", "2026-11-30")
        assert n == 3
        by_code = {r["series_code"]: r["value"] for r in store.rows("bacen_sgs")}
        assert by_code[432] == 11.25
        assert by_code[13762] == 78.5
        assert by_code[27574] == Decimal("410.2")

    @pytest.mark.asyncio
    async def test_anbima_ingestor_di_with_fake_store(self):
        store = FakeStore()
        sample_records = [{
            "reference_date": date(2026, 11, 1),
            "anbima_category": "ETF",
            "anbima_type_id": None,
            "anbima_type_name": "ETF",
            "metric": "pl_brl_mm",
            "value": 5000.0,
            "level": "category",
            "source_sheet": "Pág. 4 - PL por Classe",
            "boletim_ref": "boletim.xlsx",
        }]

        async def fake_url():
            return "https://example.test/boletim.xlsx", "boletim.xlsx"

        async def fake_download(url: str) -> bytes:
            assert url == "https://example.test/boletim.xlsx"
            return b"fake-xlsx"

        def fake_parse(data: bytes, ref: str):
            assert data == b"fake-xlsx"
            assert ref == "boletim.xlsx"
            return sample_records

        ing = AnbimaIngestor(
            client=store,
            fetch_url=fake_url,
            download=fake_download,
            parse=fake_parse,
        )
        result = await ing.daily_update()
        assert result == {"anbima_etf": 1}
        assert len(store.rows("anbima_class_monthly")) == 1
        # Audit row landed in FakeStore too without any global patching!
        audit = store.audit_rows()
        assert len(audit) == 1
        assert audit[0]["status"] == "ok"
        assert audit[0]["rows_upserted"] == 1

    @pytest.mark.asyncio
    async def test_ibge_ingestor_di_with_fake_store(self):
        store = FakeStore()

        async def fake_fetch(table: int, p_from: str, p_to: str):
            return [{"table": table, "from": p_from, "to": p_to}]

        def fake_parse(obs, table: int):
            return (
                [{
                    "reference_month": date(2026, 11, 1),
                    "item_code": "7169",
                    "item_name": "Índice geral",
                    "var_mom": 0.35,
                }],
                0,
            )

        ing = IbgeIngestor(
            client=store,
            fetch_items=fake_fetch,
            parse_items=fake_parse,
        )
        n = await ing.ingest_items(date(2026, 11, 1), date(2026, 11, 1))
        assert n == 1
        assert store.rows("ibge_ipca_item_monthly")[0]["item_code"] == "7169"

    @pytest.mark.asyncio
    async def test_tesouro_ingestor_di_with_fake_store(self):
        store = FakeStore(cursor_results=[(datetime(2026, 11, 29, tzinfo=timezone.utc),)])
        csv_bytes = (
            "Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;"
            "PU Compra Manha;PU Venda Manha;PU Base Manha\n"
            "Tesouro Selic;01/03/2031;28/11/2026;0,11;0,12;20211,26;20192,26;20192,26"
        ).encode("ascii")

        async def fake_fetch() -> bytes:
            return csv_bytes

        ing = TesouroIngestor(client=store, fetch=fake_fetch)
        result = await ing.backfill()
        assert result == {"tesouro_direto_daily": 1}
        assert len(store.rows("tesouro_direto_daily")) == 1
        audit = store.audit_rows()
        assert len(audit) == 1
        assert audit[0]["status"] == "ok"
        assert audit[0]["rows_upserted"] == 1

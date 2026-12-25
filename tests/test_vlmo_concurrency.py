"""Use two writers against disposable copies of both landing tables, with a third
session observing the actual PostgreSQL wait graph. Requires the same local
schema fixture as the credit tests, never a live database.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Event
import time
from urllib.parse import urlparse
from uuid import uuid4

from psycopg2.extensions import make_dsn
import pytest

from src.pipeline import ingest_vlmo as vlmo
from src.store.pg_client import _PgClient
from tests.test_cia_vlmo import _filings, _movements


def _fetch(client, query, params=()):
    with client.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall()


@pytest.fixture
def sessions():
    url = os.environ.get("SILO_TEST_CREDIT_DATABASE_URL")
    if not url:
        pytest.skip("requires a disposable loopback database with the test schema")
    target = urlparse(url)
    assert target.hostname in {"localhost", "127.0.0.1", "::1"}
    assert target.path == "/silo_credit_test" and not target.query
    schema = "vlmo_test_" + uuid4().hex
    observer = _PgClient(url, pool_size=1)
    writers = []
    try:
        with observer.cursor() as cur:
            cur.execute(f"CREATE SCHEMA {schema}")
            cur.execute(f"SET search_path TO {schema}")
            cur.execute("SET statement_timeout = 2000")
            for name in ("cvm_vlmo_filing", "cvm_vlmo_movement"):
                cur.execute(f"CREATE TABLE {schema}.{name} (LIKE public.{name} INCLUDING ALL)")
        dsn = make_dsn(url, options=f"-c search_path={schema} -c statement_timeout=15000")
        for _ in range(2):
            writers.append(_PgClient(dsn, pool_size=1))
        yield observer, writers
    finally:
        for writer in writers:
            writer.closeall()
        with observer.cursor() as cur:
            cur.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        observer.closeall()


def _race(sessions, monkeypatch, pause_after, write, payloads):
    """Hold writer A after its read. Require writer B to wait for A to commit."""
    observer, writers = sessions
    first, second = [_fetch(client, "SELECT pg_backend_pid()")[0][0] for client in writers]
    checked, release = Event(), Event()
    original = getattr(vlmo, pause_after)

    def pause(*args):
        result = original(*args)
        if not checked.is_set():
            checked.set()
            assert release.wait(timeout=10)
        return result

    monkeypatch.setattr(vlmo, pause_after, pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(write, writers[0], payloads[0])
        try:
            assert checked.wait(timeout=5)
            b = pool.submit(write, writers[1], payloads[1])
            blocked = False
            deadline = time.monotonic() + 5
            while not b.done() and time.monotonic() < deadline:
                if first in _fetch(observer, "SELECT pg_blocking_pids(%s)", (second,))[0][0]:
                    blocked = True
                    break
                time.sleep(0.01)
            if blocked:
                # Plain readers still see the last committed state while B waits.
                for name in ("cvm_vlmo_filing", "cvm_vlmo_movement"):
                    assert _fetch(observer, f"SELECT 1 FROM {name} LIMIT 1") == []
        finally:
            release.set()
        return [a.result(), b.result()], blocked


@pytest.mark.parametrize("partial_first", [True, False])
def test_partial_read_never_overwrites_concurrent_complete_movements(sessions, monkeypatch, partial_first):
    clean = [r for r in _movements() if r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2"]
    partial = [dict(clean[0], Quantidade="99"), dict(clean[1], Quantidade="bad")]

    def write(client, rows):
        try:
            return vlmo.ingest_vlmo_movement(client, rows, year=2025)
        except vlmo.PartialIngestError as exc:
            assert exc.rows == 0
            return "held"

    payloads = [partial, clean] if partial_first else [clean, partial]
    outcomes, blocked = _race(sessions, monkeypatch, "stored_vlmo_filings", write, payloads)
    client = sessions[1][0]
    read = "SELECT ordinal, quantidade FROM cvm_vlmo_movement ORDER BY ordinal"
    expected, _ = vlmo.parse_vlmo_movements(clean)
    assert _fetch(client, read) == [(r["ordinal"], r["quantidade"]) for r in expected]
    assert outcomes == ([1, 2] if partial_first else [2, "held"])
    assert blocked
    # A subsequent *clean* shrink still retires exactly the obsolete ordinal.
    stats = {}
    assert vlmo.ingest_vlmo_movement(client, clean[:1], stats, year=2025) == 1
    assert stats["rows_deleted"] == 1
    assert _fetch(client, read) == [(1, expected[0]["quantidade"])]


@pytest.mark.parametrize("versions", [(1, 2), (2, 1)])
def test_concurrent_filing_versions_leave_only_the_latest_current(sessions, monkeypatch, versions):
    row = _filings()[0]
    payloads = [[dict(row, Versao=str(v))] for v in versions]
    counts, blocked = _race(sessions, monkeypatch, "refresh_vlmo_current", vlmo.ingest_vlmo_filing, payloads)
    assert counts == [1, 1]
    assert _fetch(sessions[1][0], "SELECT versao, is_current FROM cvm_vlmo_filing ORDER BY versao") == [
        (1, False), (2, True)
    ]
    assert blocked


@pytest.mark.parametrize("cell", ["CNPJ_Companhia", "Data_Referencia", "Versao"])
def test_failed_key_reread_preserves_both_committed_movements(sessions, cell):
    observer, writers = sessions
    clean = [r for r in _movements() if r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2"]
    assert vlmo.ingest_vlmo_movement(writers[0], clean, year=2025) == 2
    read = "SELECT ordinal, quantidade, tipo_movimentacao FROM cvm_vlmo_movement ORDER BY ordinal"
    before = _fetch(observer, read)
    assert [r[0] for r in before] == [1, 2]
    stats = {}
    with pytest.raises(vlmo.PartialIngestError) as exc:
        vlmo.ingest_vlmo_movement(writers[1], [dict(clean[0], **{cell: "bad"}), clean[1]], stats, year=2025)
    assert exc.value.rows == 0 and stats["rows_deleted"] == 0
    assert _fetch(observer, read) == before

"""SGS versions keep revised data and distinguish unchanged refreshes from empty ones."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import AsyncMock
from urllib.parse import urlparse

import psycopg2
import pytest

from src.pipeline.bacen_pipeline import BacenIngestor
from src.pipeline.ingest_log import audited
from src.store.pg_client import SgsVersioningNotReady, get_pg_client, upsert_sgs_versions
from tests.fake_store import FakeStore

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "src/store/schema.sql"
MIGRATION = ROOT / "src/store/migrations/96_bacen_sgs_soft_versioning.sql"


def observation(value, series_code=12):
    return {
        "series_code": series_code,
        "series_name": "fixture",
        "reference_date": "2026-11-30",
        "value": value,
    }


async def test_unchanged_observations_are_a_successful_noop():
    store = FakeStore()
    fetcher = AsyncMock()
    fetcher.get_sgs_series.side_effect = [
        [{"date": "2026-11-30", "CDI": 0.05}], [], [],
        [{"date": "2026-11-30", "CDI": 0.05}], [], [],
        [], [], [],
    ]
    ingest = BacenIngestor(client=store, bacen_client=fetcher)
    await ingest.backfill(sources=["sgs"])
    await ingest.backfill(sources=["sgs"])
    await ingest.backfill(sources=["sgs"])

    written, unchanged, empty = store.rows("cvm_ingest_log")
    assert [row["status"] for row in (written, unchanged, empty)] == ["ok"] * 3
    assert [row["rows_upserted"] for row in (written, unchanged, empty)] == [1, 0, 0]
    assert unchanged["error_msg"] and empty["error_msg"] is None
    assert len(store.rows("bacen_sgs")) == 1


@pytest.fixture
def sgs_database(monkeypatch):
    url = os.getenv("SILO_TEST_SGS_DATABASE_URL")
    if not url:
        pytest.skip("requires a disposable loopback Postgres database")
    destination = urlparse(url)
    assert destination.hostname in {"localhost", "127.0.0.1", "::1"}
    assert destination.path == "/silo_sgs_test"
    monkeypatch.setenv("POSTGRES_URL", url)
    monkeypatch.setenv("CVM_DB_POOL_SIZE", "2")
    monkeypatch.setenv("CVM_UPSERT_CHUNK_SIZE", "1")
    client = get_pg_client()
    try:
        yield client
    finally:
        client.closeall()


def sgs_rows(client):
    with client.cursor() as cur:
        cur.execute(
            "SELECT series_code, value::text, ativo, fetched_at, loaded_at "
            "FROM bacen_sgs ORDER BY series_code, ativo, value"
        )
        return cur.fetchall()


async def test_real_sgs_upgrade_concurrency_and_audit(sgs_database):
    client = sgs_database
    with client.cursor() as cur:
        # A populated table with the old constraint and without either new
        # column. Bootstrap runs before migration 96, just as in daily ingest.
        cur.execute("SELECT to_regclass('public.bacen_sgs')")
        assert cur.fetchone() == (None,)
        cur.execute("""
            CREATE TABLE public.bacen_sgs (
                series_code INT NOT NULL,
                series_name TEXT NOT NULL,
                reference_date DATE NOT NULL,
                value NUMERIC(28,8),
                fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_bacen_sgs UNIQUE (series_code, reference_date)
            );
            INSERT INTO public.bacen_sgs
                (series_code, series_name, reference_date, value, fetched_at)
            VALUES (12, 'CDI', '2026-11-30', 1, '2026-12-01T00:00:00Z'),
                   (433, 'IPCA', '2026-11-30', 1, '2026-12-01T00:00:00Z');
        """)
        cur.execute(SCHEMA.read_text())
        cur.execute(MIGRATION.read_text())

    original = sgs_rows(client)
    old = original[0]
    assert old[:3] == (12, "1.00000000", True)
    assert old[3] == datetime(2026, 12, 1, tzinfo=timezone.utc)

    fetcher = AsyncMock()
    fetcher.get_sgs_series.side_effect = [
        [{"date": "2026-11-30", "CDI": 2, "IPCA": 3}], [], [],
        [{"date": "2026-11-30", "CDI": 2, "IPCA": 3}], [], [],
    ]
    ingest = BacenIngestor(client=client, bacen_client=fetcher)

    async def refresh():
        return await ingest.ingest_sgs("2026-11-30")

    # The ordinary first daily/backfill ordering is schema then ingest, while
    # the old readers still see the base table without an active-only filter.
    assert await audited(client, "bacen", "sgs", refresh) == 0
    assert sgs_rows(client) == original
    assert ingest._last_sgs_landing() is None
    with client.cursor() as cur:
        cur.execute("SELECT status, rows_upserted, error_msg FROM cvm_ingest_log")
        status, written, note = cur.fetchone()
        assert (status, written) == ("skipped", 0)
        assert "until the analytical readers are applied" in note
    with pytest.raises(SgsVersioningNotReady):
        upsert_sgs_versions(client, [observation(2)])

    db_env = {
        **os.environ, "PGOPTIONS": "-c silo.ci_smoke_bypass=on",
    }
    bootstrapped = subprocess.run(
        [sys.executable, "scripts/apply_schema.py"], cwd=ROOT, env=db_env,
        capture_output=True, text=True, timeout=120,
    )
    assert bootstrapped.returncode == 0, bootstrapped.stdout + bootstrapped.stderr
    applied = subprocess.run(
        ["bash", "scripts/apply_analytical.sh"], cwd=ROOT, env=db_env,
        capture_output=True, text=True, timeout=120,
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert upsert_sgs_versions(client, [observation(1.000000001)]) == 0
    assert sgs_rows(client) == original

    start = Barrier(2)

    def revise():
        start.wait(timeout=10)
        # A changed key and a key that has no previous row, even with a retry
        # on the same payload. The batch boundary must not commit either early.
        return upsert_sgs_versions(client, [
            observation(2),
            observation(3, series_code=433),
            observation(0, series_code=188),
            observation(None, series_code=188),
        ])

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = [executor.submit(revise), executor.submit(revise)]
        assert sorted(result.result(timeout=20) for result in results) == [0, 3]

    revised = sgs_rows(client)
    assert [row[:3] for row in revised] == [
        (12, "1.00000000", False), (12, "2.00000000", True),
        (188, None, True), (433, "1.00000000", False), (433, "3.00000000", True),
    ]
    assert revised[0][3:] == old[3:]

    with pytest.raises(psycopg2.errors.NumericValueOutOfRange):
        upsert_sgs_versions(client, [observation(3), observation(10**25, series_code=433)])
    assert sgs_rows(client) == revised

    with client.cursor() as cur:
        cur.execute(SCHEMA.read_text())
        cur.execute(MIGRATION.read_text())
    assert sgs_rows(client) == revised

    with client.cursor() as cur:
        cur.execute("SELECT value FROM api.macro_series('CDI', '2026-11-30', '2026-11-30')")
        assert cur.fetchall() == [(2,)]
        cur.execute("SELECT value FROM api.inflation('IPCA', NULL, '2026-11-30', '2026-11-30')")
        assert cur.fetchall() == [(3,)]
        cur.execute(
            "SELECT 1 FROM pg_constraint WHERE conrelid = 'public.bacen_sgs'::regclass "
            "AND conname = 'uq_bacen_sgs'"
        )
        assert cur.fetchall() == []

    # An ordinary reader would block a new AccessExclusiveLock on the table.
    # An already activated database must be able to replay the gate anyway.
    activation = ROOT / "src/store/analytical/enable_sgs_versioning.sql"
    with client.cursor() as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT value FROM bacen_sgs LIMIT 1")
        try:
            with client.cursor() as writer:
                writer.execute("SET statement_timeout = '250ms'")
                writer.execute(activation.read_text())
                writer.execute("RESET statement_timeout")
        finally:
            reader.execute("ROLLBACK")

    # An empty success is neither a historical landing nor a verified no-op.
    async def empty():
        return 0

    assert await audited(client, "bacen", "sgs", empty) == 0
    assert ingest._last_sgs_landing() is None
    assert await audited(client, "bacen", "sgs", refresh) == 0
    assert ingest._last_sgs_landing() == datetime.now(timezone.utc).date()

"""The BLC_5 rehearsal must never inherit a different libpq destination."""

import asyncio
from argparse import Namespace
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.pipeline import run_backfill
from src.pipeline.bank_month import local_target
from tests.test_cda_bancos import MEMBER, PERIOD, archive, audit, payload

URL = "postgresql://postgres@127.0.0.1:5432/silo_blc5_test"


@pytest.mark.parametrize("key,value", [
    ("PGHOSTADDR", "192.0.2.20"),
    ("PGHOSTADDR", "127.0.0.1,192.0.2.20"),
    ("PGHOSTADDR", "127.0.0.1"),
    ("PGSERVICE", "unexpected-service"),
])
def test_override_rejected_before_client_or_archive_io(monkeypatch, tmp_path, key, value):
    import json

    reviewed = archive(tmp_path, {MEMBER: payload()})
    args = Namespace(entity="fi", doc_type="cda_bancos", cvm_only=True,
                     start_year=2026, end_year=2026, months="2026-08",
                     blc5_receipt=json.dumps(audit(reviewed, PERIOD)),
                     blc5_archive=str(tmp_path / "must-not-read.zip"))
    constructor = Mock()
    monkeypatch.setattr(run_backfill, "CVMIngestor", constructor)
    monkeypatch.setenv("POSTGRES_URL", URL)
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit, match=key) as exc:
        asyncio.run(run_backfill.main(args))
    assert value not in str(exc.value)
    constructor.assert_not_called()


@pytest.mark.parametrize("target", [URL, URL.replace("127.0.0.1", "[::1]")])
def test_explicit_loopback_allowed(monkeypatch, target):
    monkeypatch.delenv("PGHOSTADDR", raising=False)
    monkeypatch.delenv("PGSERVICE", raising=False)
    local_target(target)


@pytest.mark.parametrize("override", [
    {"hostaddr": "192.0.2.20"}, {"host": "other"}, {"dbname": "other"},
])
def test_pooled_target_rechecked_before_audit_and_storage(monkeypatch, override):
    from src.pipeline.cvm_pipeline import CVMIngestor
    from src.store.cda_bancos import store_release

    monkeypatch.delenv("PGHOSTADDR", raising=False)
    monkeypatch.delenv("PGSERVICE", raising=False)
    # A pool created before an environment change can disagree with its URL.
    params = dict(host="127.0.0.1", dbname="silo_blc5_test") | override
    cur = Mock()
    cur.connection = nullcontext()
    cur.connection.info = SimpleNamespace(dsn_parameters=params)
    client = Mock(url=URL)
    client.cursor.return_value = nullcontext(cur)
    ingestor = CVMIngestor(client=client)
    ingestor._audited = Mock()
    with pytest.raises(ValueError, match="loopback"):
        asyncio.run(ingestor.ingest_fi_cda_bancos(PERIOD, {}, b""))
    ingestor._audited.assert_not_called()
    with pytest.raises(ValueError, match="loopback"):
        store_release(client, SimpleNamespace(period=PERIOD), b"")
    cur.execute.assert_not_called()


def test_isolated_cli_records_one_accepted_release(tmp_path, monkeypatch):
    import json
    import os

    from src.store.pg_client import _PgClient

    url = os.getenv("SILO_TEST_BLC5_DATABASE_URL")
    if not url:
        pytest.skip("requires a disposable PostgreSQL BLC_5 database")
    local_target(url)
    db = _PgClient(url)
    month = PERIOD.replace(year=2024)
    path = archive(tmp_path, {MEMBER.replace("2026", "2024"): payload().replace(b"2026", b"2024"),
                              MEMBER.replace("BLC_5", "BLC_1"): b"not a CSV"})
    args = Namespace(entity="fi", doc_type="cda_bancos", cvm_only=True,
                     start_year=2024, end_year=2024, months="2024-08",
                     blc5_receipt=json.dumps(audit(path, month)), blc5_archive=str(path))
    monkeypatch.setenv("POSTGRES_URL", url)
    try:
        with db.cursor() as cur:
            cur.execute("SELECT count(*) FROM cvm_fi_cda_bancos_release WHERE period=%s", (month,))
            assert cur.fetchone() == (0,)
            cur.execute("SELECT coalesce(max(id), 0) FROM cvm_ingest_log")
            start, = cur.fetchone()
        try:
            asyncio.run(run_backfill.main(args))
            with db.cursor() as cur:
                cur.execute("SELECT entity, doc_type, status, rows_upserted FROM cvm_ingest_log WHERE id>%s",
                            (start,))
                assert cur.fetchall() == [("fi", "cda_bancos", "ok", 1)]
                cur.execute("SELECT source_rows FROM cvm_fi_cda_bancos_release WHERE period=%s", (month,))
                assert cur.fetchall() == [(1,)]
        finally:
            with db.cursor() as cur, cur.connection:
                cur.execute("DELETE FROM cvm_fi_cda_bancos WHERE period=%s", (month,))
                cur.execute("DELETE FROM cvm_fi_cda_bancos_release WHERE period=%s", (month,))
                cur.execute("""DELETE FROM cvm_ingest_log WHERE id > %s AND entity='fi'
                               AND doc_type='cda_bancos' AND period_year=2024 AND period_month=8""", (start,))
    finally:
        db.closeall()

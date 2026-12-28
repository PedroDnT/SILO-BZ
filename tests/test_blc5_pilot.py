"""Only a guarded disposable database may exercise pilot writes."""

import json
import os
import sys
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from time import monotonic
from unittest.mock import Mock
from uuid import uuid4

import pytest

from scripts import blc5_pilot as pilot
from src.pipeline.bank_month import local_target
from src.pipeline.gaps import MonthGap, bank_release_health, missing_fi_months
from src.store import pg_client
from src.store.cda_bancos import store_release
from tests.test_cda_bancos import MEMBER, PERIOD, archive, payload

NAV = [[1, 1, "100.01"], [0, 0, "0.00"], [0, 0, "0.00"]]
SHA = "a" * 40


def plan(action="load", release_id=0):
    common = dict(action=action, scope="fi/cda_bancos/2026-08", approval_id=str(uuid4()), commit=SHA,
                  host="database.invalid", user="writer", release_id=release_id,
                  archive_sha256=pilot.RECEIPT.archive_sha256, budget=pilot.BUDGET,
                  health_ok=True, health_run=123, queue_clear=True, recovery_point="test",
                  checked_at=datetime.now(timezone.utc).isoformat(), free_bytes=512 * pilot.MIB)
    return common | ({"nav": NAV} if action == "load" else {"reason": "test withdrawal"})


def test_default_hold_before_archive_or_connection(monkeypatch, tmp_path):
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan()))
    monkeypatch.setattr(sys, "argv", ["pilot", "load", "--plan", str(path), "--archive", "absent"])
    monkeypatch.delenv("BLC5_LOAD_APPROVAL_SHA256", raising=False)
    connect = Mock()
    monkeypatch.setattr(pg_client, "connect", connect)
    with pytest.raises(ValueError, match="HOLD"):
        pilot.main()
    connect.assert_not_called()
    with pytest.raises(ValueError, match="digest"):
        pilot._payload(archive(tmp_path, {MEMBER: payload()}))


def test_approval_binds_action_commit_and_plan(monkeypatch):
    raw = json.dumps(plan()).encode()
    monkeypatch.setenv("BLC5_LOAD_APPROVAL_SHA256", sha256(raw).hexdigest())
    monkeypatch.delenv("BLC5_WITHDRAW_APPROVAL_SHA256", raising=False)
    monkeypatch.setenv("GITHUB_SHA", SHA)
    monkeypatch.setattr(pilot.subprocess, "check_output", Mock(side_effect=[SHA, b"", "b"*40, SHA, b"M file"]))
    assert pilot._authorize("load", raw)["commit"] == SHA
    for action, body in [("withdraw", raw), ("load", raw + b" ")]:
        with pytest.raises(ValueError, match="HOLD"):
            pilot._authorize(action, body)
    for _ in range(2):
        with pytest.raises(ValueError, match="revision"):
            pilot._authorize("load", raw)


@pytest.mark.parametrize("change", [
    {"scope": "fi/cda/2026-08"}, {"release_id": 1}, {"release_id": False},
    {"archive_sha256": "0"*64}, {"nav": []}, {"extra": "b3"}, {"health_ok": False},
    {"queue_clear": False}, {"budget": {}}, {"free_bytes": 512 * pilot.MIB - 1},
    {"recovery_point": " "}, {"checked_at": "2026-01-01"},
    {"checked_at": (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()},
    {"checked_at": (datetime.now(timezone.utc) + timedelta(minutes=6)).isoformat()},
])
def test_bad_plan_fails_even_with_matching_digest(change, monkeypatch):
    raw = json.dumps(plan() | change).encode()
    monkeypatch.setenv("BLC5_LOAD_APPROVAL_SHA256", sha256(raw).hexdigest())
    with pytest.raises(ValueError):
        pilot._authorize("load", raw)


def test_pilot_destination_is_pinned(monkeypatch):
    for key in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS"):
        monkeypatch.delenv(key, raising=False)
    url = "postgresql://writer@database.invalid:5432/postgres?sslmode=verify-full"
    monkeypatch.setenv("POSTGRES_URL", url)
    monkeypatch.delenv("BLC5_PILOT_URL", raising=False)
    with pytest.raises(ValueError):
        pilot._destination(plan())
    for bad in [url.replace("verify-full", "require"), url + "&hostaddr=127.0.0.1",
                url.replace("database.invalid", "other.invalid"), url.replace(":5432", ":6543"),
                url + "&options=-csearch_path%3Dpublic", url.replace("writer", "other")]:
        monkeypatch.setenv("BLC5_PILOT_URL", bad)
        with pytest.raises(ValueError):
            pilot._destination(plan())
    monkeypatch.setenv("BLC5_PILOT_URL", url)
    assert pilot._destination(plan()) == url
    for key in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS"):
        monkeypatch.setenv(key, "x")
        with pytest.raises(ValueError, match="inherited"):
            pilot._destination(plan())
        monkeypatch.delenv(key)


@pytest.mark.parametrize("size,wal,stage,seconds", [
    (81, 0, 0, 1), (0, 129, 0, 1), (0, 0, 65, 1), (0, 0, 0, 300), (0, -1, 0, 1)
])
def test_budget(size, wal, stage, seconds):
    with pytest.raises(ValueError, match="budget"):
        pilot._budget((0, 0, 0), (size*pilot.MIB, wal*pilot.MIB, stage*pilot.MIB), seconds)


@pytest.fixture
def local_db():
    url = os.getenv("SILO_TEST_BLC5_DATABASE_URL")
    if not url:
        pytest.skip("requires disposable local BLC_5 PostgreSQL with analytics")
    local_target(url)
    with closing(pg_client.connect(url)) as conn:
        yield url, conn


@pytest.mark.parametrize("ddl", [
    "ALTER TABLE public.cvm_fi_cda_bancos DISABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.cvm_fi_cda_bancos_withdrawal FORCE ROW LEVEL SECURITY",
    "ALTER TABLE public.cvm_fi_cda_bancos_withdrawal ALTER withdrawn_at DROP NOT NULL, ALTER withdrawn_at DROP DEFAULT",
    "ALTER TABLE public.cvm_fi_cda_bancos_withdrawal ALTER withdrawn_at DROP NOT NULL",
    "ALTER TABLE public.cvm_fi_cda_bancos_withdrawal ALTER withdrawn_at DROP DEFAULT",
    "ALTER TABLE public.cvm_fi_cda_bancos_withdrawal ALTER withdrawn_at TYPE timestamptz(0)",
    "ALTER TABLE public.cvm_fi_cda_bancos_release ALTER ingested_at DROP DEFAULT",
    "ALTER TABLE public.cvm_fi_cda_bancos_release ALTER first_observed_at TYPE timestamp",
    "ALTER TABLE public.cvm_fi_cda_bancos_release ALTER published_at SET DEFAULT clock_timestamp()",
    "GRANT SELECT (reason) ON public.cvm_fi_cda_bancos_withdrawal TO authenticated",
    "ALTER TABLE public.cvm_fi_cda_bancos DROP CONSTRAINT uq_bancos_occurrence",
    "ALTER TABLE public.cvm_fi_cda_bancos ALTER pr_cupom_posfx TYPE numeric(12,2)",
    "ALTER TABLE public.cvm_fi_cda_bancos ALTER pr_indexador_posfx TYPE real",
    "ALTER TABLE public.cvm_fi_cda_bancos ALTER pr_taxa_prefx TYPE numeric(9,0)",
    "ALTER TABLE public.cvm_fi_cda_bancos ALTER vl_merc_pos_final TYPE numeric(18,2)",
    "ALTER TABLE public.cvm_fi_cda_bancos_release ALTER reported_brl TYPE numeric(20,2)",
    "DROP INDEX public.idx_bancos_holder",
    "ALTER TABLE public.cvm_fi_cda_bancos_withdrawal DROP CONSTRAINT cvm_fi_cda_bancos_withdrawal_reason_check",
    "CREATE RULE block_audit AS ON INSERT TO public.cvm_ingest_log DO INSTEAD NOTHING",
    "GRANT EXECUTE ON FUNCTION api.portfolio_lookthrough(text[],date,integer) TO anon",
    "GRANT EXECUTE ON FUNCTION api.portfolio_lookthrough(text[],date,integer) TO authenticated",
    "GRANT USAGE ON SCHEMA api TO authenticated",
    "ALTER FUNCTION api.portfolio_lookthrough(text[],date,integer) RESET statement_timeout",
    "REVOKE EXECUTE ON FUNCTION api.portfolio_lookthrough(text[],date,integer) FROM api_gateway",
])
def test_drift_stops_pilot_before_audit(local_db, ddl):
    _, conn = local_db
    with conn.cursor() as cur:
        try:
            pilot.preflight(cur)
            cur.execute(ddl)
            with pytest.raises(ValueError, match="preflight"):
                pilot.preflight(cur)
        finally:
            conn.rollback()


def test_pilot_transaction_and_withdrawal(local_db, monkeypatch, tmp_path):
    url, conn = local_db
    member = payload()
    path = archive(tmp_path, {MEMBER: member})
    receipt = replace(pilot.RECEIPT, archive_sha256=sha256(path.read_bytes()).hexdigest(),
                      member_sha256=sha256(member).hexdigest(), source_rows=1, fund_count=1,
                      reported_brl=Decimal("100.01"))
    monkeypatch.setattr(pilot, "RECEIPT", receipt)
    monkeypatch.setattr(pilot, "PROFILE", (1, 0, 0, 1, 1, 1, 0, 0))
    monkeypatch.setattr(pilot, "ARCHIVE_BYTES", path.stat().st_size)
    monkeypatch.setattr(pilot, "MEMBER_BYTES", len(member))
    assert pilot._payload(path) == member
    ids = []

    def run(op, started=None):
        ids.append(op["approval_id"])
        return pilot._run(conn, op, member if op["action"] == "load" else None, started or monotonic())

    def history():
        with conn, conn.cursor() as cur:
            cur.execute("""SELECT status, rows_upserted FROM public.cvm_ingest_log
                           WHERE run_id = ANY(%s::uuid[]) ORDER BY id""", (ids,))
            return cur.fetchall()

    def read(as_of=None):
        with conn, conn.cursor() as cur:
            if as_of:
                cur.execute("SELECT set_config('silo.blc5_as_of', %s, true)", (as_of.isoformat(),))
            cur.execute("""SELECT value_brl FROM api.portfolio_lookthrough(
                        ARRAY['10406511000161'], %s, 1) WHERE block=5""", (PERIOD,))
            return cur.fetchall()

    db = pg_client._PgClient(url)
    assert bank_release_health(db, PERIOD) == {"status": "unloaded"}
    try:
        with closing(pg_client.connect(url)) as other, other, other.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(1523, %s)", (PERIOD.toordinal(),))
            with pytest.raises(ValueError, match="running"):
                run(plan())
        assert history() == []
        failed = plan()
        with pytest.raises(ValueError, match="budget"):
            run(failed, monotonic() - 301)
        assert bank_release_health(db, PERIOD) == {"status": "unloaded"}
        with pytest.raises(ValueError, match="already used"):
            run(failed)
        with pytest.raises(ValueError, match="NAV"):
            run(plan() | {"nav": [[0, 0, "0.00"]]*3})
        assert history() == [("error", 0), ("error", 0)]
        approved = plan()
        result = run(approved)
        release = result["release_id"]
        assert read() == [(Decimal("100.01"),)]
        with pytest.raises(ValueError, match="predecessor"):
            run(plan())
        with pytest.raises(ValueError, match="predecessor"):
            run(plan("withdraw", release + 1))
        with pytest.raises(ValueError, match="already used"):
            run(plan("withdraw", release) | {"approval_id": approved["approval_id"]})
        assert read() == [(Decimal("100.01"),)]
        # Simulate a missed deployment defect to test the independent write postcondition.
        with conn.cursor() as cur:
            try:
                cur.execute("""ALTER TABLE public.cvm_fi_cda_bancos_withdrawal
                               ALTER withdrawn_at DROP NOT NULL, ALTER withdrawn_at DROP DEFAULT""")
                with pytest.raises(ValueError, match="timestamp did not take effect"):
                    pilot._withdraw(cur, plan("withdraw", release))
            finally:
                conn.rollback()
        assert read() == [(Decimal("100.01"),)]
        run(plan("withdraw", release))
        assert bank_release_health(db, PERIOD) == {"status": "withdrawn", "release_id": release}
        assert MonthGap(2026, 8) in missing_fi_months(db, "cda_bancos", 2026, 2026, date(2026, 12, 28))
        with conn, conn.cursor() as cur:
            cur.execute("""SELECT first_observed_at, withdrawn_at FROM public.cvm_fi_cda_bancos_release r
                           JOIN public.cvm_fi_cda_bancos_withdrawal w ON w.release_id=r.id WHERE r.id=%s""",
                        (release,))
            accepted, withdrawn = cur.fetchone()
        assert read(accepted) == [(Decimal("100.01"),)]
        assert read(withdrawn) == read() == []
        assert history() == [("error", 0), ("error", 0), ("ok", 1), ("ok", 1)]
        with pytest.raises(ValueError, match="withdrawn"):
            store_release(db, receipt, member)
        with pytest.raises(ValueError, match="predecessor"):
            run(plan())
        with pytest.raises(ValueError, match="already withdrawn"):
            run(plan("withdraw", release))
    finally:
        db.closeall()
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM public.cvm_fi_cda_bancos_withdrawal WHERE approval_id=ANY(%s::uuid[])", (ids,))
            cur.execute("""DELETE FROM public.cvm_fi_cda_bancos WHERE release_id IN (
                           SELECT id FROM public.cvm_fi_cda_bancos_release WHERE period=%s AND member_sha256=%s)""",
                        (PERIOD, receipt.member_sha256))
            cur.execute("DELETE FROM public.cvm_fi_cda_bancos_release WHERE period=%s AND member_sha256=%s",
                        (PERIOD, receipt.member_sha256))
            cur.execute("DELETE FROM public.cvm_ingest_log WHERE run_id=ANY(%s::uuid[])", (ids,))

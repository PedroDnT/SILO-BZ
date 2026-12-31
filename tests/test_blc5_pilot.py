"""Only a guarded disposable database may exercise pilot writes."""

import json
import os
import sys
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from hashlib import sha256
from time import monotonic
from unittest.mock import Mock
from uuid import uuid4

import pytest
from psycopg2.errors import LockNotAvailable

from scripts import blc5_pilot as pilot
from src.pipeline.bank_month import local_target
from src.pipeline.gaps import MonthGap, bank_release_health, missing_fi_months
from src.store import blc5_preflight, pg_client
from src.store.cda_bancos import store_release
from tests.test_cda_bancos import MEMBER, PERIOD, ROW, archive, payload

NAV = [[1, 1, "100.01"], [0, 0, "0.00"], [0, 0, "0.00"]]
SHA = "a" * 40
FIRST, SECOND = "10406511000161", "00000000000191"
LAST_DAY = date(2026, 8, 31)
DAILY = ("d"*64, "inf_diario_fi_202608.csv", "e"*64, 11, 1, 1, 1)


def plan(action="load", release_id=0, daily_revision_id=1):
    common = dict(action=action, scope="fi/cda_bancos/2026-08", approval_id=str(uuid4()), commit=SHA,
                  host="database.invalid", user="writer", release_id=release_id,
                  archive_sha256=pilot.RECEIPT.archive_sha256, budget=pilot.BUDGET,
                  health_ok=True, health_run=123, queue_clear=True, recovery_point="test",
                  checked_at=datetime.now(timezone.utc).isoformat(), free_bytes=512 * pilot.MIB)
    if action == "withdraw":
        return common | {"reason": "test withdrawal"}
    return common | dict(nav=NAV, daily_revision_id=daily_revision_id,
                         daily_archive_sha256=pilot.AUGUST_DAILY_SHA256,
                         nav_sha256=pilot.AUGUST_NAV_SHA256,
                         subclass_sha256=pilot.AUGUST_SUBCLASS_SHA256)


def test_reviewed_daily_receipt_pins_the_parser_in_use():
    from src.parsers.fi_diario import PARSER_VERSION as daily_version

    assert pilot.DAILY_RECEIPT[3] == daily_version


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
    {"daily_archive_sha256": "0"*64}, {"nav_sha256": "0"*64}, {"subclass_sha256": "0"*64},
    {"daily_revision_id": 0}, {"daily_revision_id": True}, {"daily_revision_id": "1"},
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


def test_aggregate_only_or_ambiguous_plan_is_refused(monkeypatch):
    old = plan()
    for name in ("daily_revision_id", "daily_archive_sha256", "nav_sha256", "subclass_sha256"):
        del old[name]
    duplicate = b'{"nav_sha256":"' + b"0"*64 + b'",' + json.dumps(plan()).encode()[1:]
    for raw in (json.dumps(old).encode(), duplicate):
        monkeypatch.setenv("BLC5_LOAD_APPROVAL_SHA256", sha256(raw).hexdigest())
        with pytest.raises(ValueError):
            pilot._authorize("load", raw)


def test_withdrawal_needs_no_daily_revision(monkeypatch):
    raw = json.dumps(plan("withdraw", 1)).encode()
    monkeypatch.setenv("BLC5_WITHDRAW_APPROVAL_SHA256", sha256(raw).hexdigest())
    monkeypatch.setenv("GITHUB_SHA", SHA)
    monkeypatch.setattr(pilot.subprocess, "check_output", Mock(side_effect=[SHA, b""]))
    assert pilot._authorize("withdraw", raw)["release_id"] == 1


def test_ordinary_nav_and_subclass_changes_cannot_hide_in_exception_totals(monkeypatch):
    # Two ordinary positive NAVs. All three exception totals stay zero.
    holders = [(FIRST, 1, Decimal("100.01"), Decimal("200")),
               (SECOND, 1, Decimal("100.01"), Decimal("300"))]
    daily = [(FIRST, "", LAST_DAY, Decimal("200")),
             (SECOND, "", LAST_DAY, Decimal("150")),
             (SECOND, "B", date(2026, 8, 28), Decimal("150"))]
    monkeypatch.setattr(pilot, "RECEIPT", replace(pilot.RECEIPT, fund_count=2))
    monkeypatch.setattr(pilot, "SUBCLASS_COUNT", len(daily))
    monkeypatch.setattr(pilot, "AUGUST_NAV_SHA256", pilot.nav_digest(holders))
    monkeypatch.setattr(pilot, "AUGUST_SUBCLASS_SHA256", pilot.subclass_digest(daily))

    def check(facts=holders, source=daily):
        cur = Mock()
        cur.fetchall.side_effect = [facts, source]
        return pilot._nav(cur, 1)

    assert check(holders[::-1], daily[::-1]) == [[0, 0, "0.00"]]*3
    first, second = holders
    for facts in (
        [(*first[:3], Decimal("200.000001")), second],
        [(SECOND, *first[1:]), (FIRST, *second[1:])],
        [(FIRST, 1, Decimal("100"), first[3]), (SECOND, 1, Decimal("100.02"), second[3])],
        [(FIRST, 2, first[2], first[3]), second],
        [first, first], [first], [first, second, second],
    ):
        with pytest.raises(ValueError):
            check(facts)
    for source in (daily[:2], daily[:2] + [(SECOND, "C", *daily[2][2:])],
                   daily[:2] + [(SECOND, "B", LAST_DAY, Decimal("150"))]):
        with pytest.raises(ValueError, match="subclass"):
            check(source=source)


def test_nav_preserves_missing_zero_negative_and_exceeded_amounts(monkeypatch):
    navs = [None, None, Decimal(0), Decimal("-1")] + [Decimal("100.00")]*4
    holders = [(f"{i:014}", 2, Decimal("100.01"), nav) for i, nav in enumerate(navs)]
    daily = [(holder, "", LAST_DAY, nav) for holder, _, _, nav in holders if nav is not None]
    monkeypatch.setattr(pilot, "RECEIPT", replace(pilot.RECEIPT, fund_count=len(holders)))
    monkeypatch.setattr(pilot, "SUBCLASS_COUNT", len(daily))
    monkeypatch.setattr(pilot, "AUGUST_NAV_SHA256", pilot.nav_digest(holders))
    monkeypatch.setattr(pilot, "AUGUST_SUBCLASS_SHA256", pilot.subclass_digest(daily))
    cur = Mock()
    cur.fetchall.side_effect = [holders, daily]
    with localcontext(prec=3):
        assert pilot._nav(cur, 1) == [[2, 4, "200.02"], [2, 4, "200.02"], [4, 8, "400.04"]]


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
    "ALTER FUNCTION api.portfolio_lookthrough(text[],date,integer) SET statement_timeout='9s'",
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


@pytest.mark.parametrize("ddl", [
    "ALTER TABLE public.cvm_fi_diario_revision DISABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.cvm_fi_diario_revision DROP CONSTRAINT uq_diario_successor",
    "ALTER TABLE public.cvm_fi_diario_revision DROP CONSTRAINT ck_diario_forward",
    "GRANT SELECT (prior) ON public.cvm_fi_diario_history TO authenticated",
])
def test_private_revision_chain_required_only_for_loading(local_db, ddl):
    _, conn = local_db
    with conn.cursor() as cur:
        try:
            pilot.preflight(cur, load=True)
            cur.execute(ddl)
            with pytest.raises(ValueError, match="125"):
                pilot.preflight(cur, load=True)
            pilot.preflight(cur, load=False)
        finally:
            conn.rollback()


def _revision(cur, previous=None, evidence=DAILY):
    cur.execute("""
        INSERT INTO public.cvm_fi_diario_revision
        (period, previous_id, source_url, archive_sha256, member_name, member_sha256,
         parser_version, source_rows, current_rows, fund_count, removed_rows, projection_sha256)
        VALUES (%s, %s, 'https://example.invalid/diario.zip', %s, %s, %s, %s, %s, %s, %s, 0, repeat('0', 64))
        RETURNING id
    """, (PERIOD, previous, *evidence))
    return cur.fetchone()[0]


def test_nav_preflight_rejects_incomplete_and_superseded_evidence(local_db):
    _, conn = local_db
    with conn.cursor() as cur:
        try:
            first = _revision(cur)
            pilot.check_nav_source(cur, PERIOD, first, DAILY)
            second = _revision(cur, first, (*DAILY[:4], 2, 1, 1))
            with pytest.raises(ValueError, match="daily revision"):
                pilot.check_nav_source(cur, PERIOD, second, DAILY)
            latest = _revision(cur, second)
            with pytest.raises(ValueError, match="daily revision"):
                pilot.check_nav_source(cur, PERIOD, first, DAILY)
            pilot.check_nav_source(cur, PERIOD, latest, DAILY)
            cur.execute("DROP INDEX public.ix_fact_fund_monthly_pk")
            with pytest.raises(ValueError, match="monthly facts"):
                pilot.check_nav_source(cur, PERIOD, latest, DAILY)
        finally:
            conn.rollback()


@pytest.fixture
def two_lots(monkeypatch, tmp_path):
    # Equal BRL. Swapping the two bank holders preserves all group totals.
    member = payload(ROW + ROW.replace("10.406.511/0001-61", "00.000.000/0001-91"))
    path = archive(tmp_path, {MEMBER: member})
    receipt = replace(pilot.RECEIPT, archive_sha256=sha256(path.read_bytes()).hexdigest(),
                      member_sha256=sha256(member).hexdigest(), source_rows=2, fund_count=2,
                      reported_brl=Decimal("200.02"))
    monkeypatch.setattr(pilot, "RECEIPT", receipt)
    monkeypatch.setattr(pilot, "PROFILE", (1, 0, 0, 2, 2, 2, 0, 0))
    monkeypatch.setattr(pilot, "ARCHIVE_BYTES", path.stat().st_size)
    monkeypatch.setattr(pilot, "MEMBER_BYTES", len(member))
    assert pilot._payload(path) == member
    return receipt, member


def test_equal_amount_holder_swap(local_db, two_lots):
    _, conn = local_db
    receipt, member = two_lots
    with conn.cursor() as cur:
        try:
            pilot._store_locked(cur, receipt, member)
            cur.execute("SELECT id FROM public.cvm_fi_cda_bancos_release WHERE period=%s", (PERIOD,))
            (release_id,), = cur.fetchall()
            pilot._check_lots(cur, release_id, member)
            cur.execute("""UPDATE public.cvm_fi_cda_bancos
                           SET cnpj = CASE WHEN cnpj = %s THEN %s ELSE %s END
                           WHERE release_id = %s""", (FIRST, SECOND, FIRST, release_id))
            with pytest.raises(ValueError, match="lot identity"):
                pilot._check_lots(cur, release_id, member)
        finally:
            conn.rollback()


@pytest.fixture
def daily_source(local_db, monkeypatch):
    _, conn = local_db
    monkeypatch.setattr(pilot, "AUGUST_DAILY_SHA256", DAILY[0])
    monkeypatch.setattr(pilot, "DAILY_RECEIPT", DAILY)
    monkeypatch.setattr(pilot, "AUGUST_NAV_SHA256", pilot.nav_digest([
        (FIRST, 1, Decimal("100.01"), None),
        (SECOND, 1, Decimal("100.01"), Decimal("300")),
    ]))
    monkeypatch.setattr(pilot, "SUBCLASS_COUNT", 1)
    monkeypatch.setattr(pilot, "AUGUST_SUBCLASS_SHA256", pilot.subclass_digest([
        (SECOND, "", LAST_DAY, Decimal("300")),
    ]))
    with conn, conn.cursor() as cur:
        revision = _revision(cur)
        cur.execute("""INSERT INTO public.cvm_fi_diario (cnpj, dt_comptc, vl_patrim_liq, raw)
                       VALUES (%s, %s, 300, '{}') RETURNING id""", (SECOND, LAST_DAY))
        record, = cur.fetchone()
        cur.execute("REFRESH MATERIALIZED VIEW public.fact_fund_monthly")
    try:
        yield revision
    finally:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM public.cvm_fi_diario WHERE id=%s AND dt_comptc=%s", (record, LAST_DAY))
            cur.execute("DELETE FROM public.cvm_fi_diario_revision WHERE id=%s", (revision,))
            cur.execute("REFRESH MATERIALIZED VIEW public.fact_fund_monthly")


def test_etf_exclusion_cannot_mask_daily_drift_or_stale_facts(local_db, two_lots, daily_source):
    _, conn = local_db
    receipt, member = two_lots
    with conn.cursor() as cur:
        try:
            pilot._store_locked(cur, receipt, member)
            cur.execute("SELECT id FROM public.cvm_fi_cda_bancos_release WHERE period=%s", (PERIOD,))
            (release_id,), = cur.fetchall()
            assert pilot._nav(cur, release_id) == NAV
            cur.execute("INSERT INTO public.cvm_etf_registry (ticker, cnpj) VALUES ('TEMP1', %s)", (SECOND,))
            with pytest.raises(ValueError, match="holder NAV"):
                pilot._nav(cur, release_id)
            cur.execute("UPDATE public.cvm_etf_registry SET cnpj=%s WHERE ticker='TEMP1'", (FIRST,))
            cur.execute("""INSERT INTO public.cvm_fi_diario (cnpj, dt_comptc, vl_patrim_liq, raw)
                           VALUES (%s, %s, 100, '{}')""", (FIRST, LAST_DAY))
            with pytest.raises(ValueError, match="daily NAV subclass"):
                pilot._nav(cur, release_id)
        finally:
            conn.rollback()


def test_wrong_partition_rejected_even_if_table_still_exists(local_db):
    _, conn = local_db
    with conn.cursor() as cur:
        try:
            cur.execute("ALTER TABLE public.cvm_fi_diario DETACH PARTITION public.cvm_fi_diario_2026")
            with pytest.raises(ValueError, match="daily partition"):
                pilot.lock_nav_inputs(cur)
        finally:
            conn.rollback()


def test_read_lock_alone_cannot_admit_the_pilot(local_db):
    _, conn = local_db
    with conn, conn.cursor() as cur:
        cur.execute("SELECT cnpj FROM public.fact_fund_monthly LIMIT 0")
        with pytest.raises(ValueError, match="refresh lock"):
            blc5_preflight._require_monthly_lock(cur)
        pilot.lock_nav_inputs(cur)
        blc5_preflight._require_monthly_lock(cur)


def test_refresh_from_older_snapshot_waits_through_end_of_transaction(local_db, two_lots, daily_source, monkeypatch):
    url, conn = local_db
    _, member = two_lots
    reconcile = pilot._nav

    def set_daily(amount):
        with conn, conn.cursor() as cur:
            cur.execute("UPDATE public.cvm_fi_diario SET vl_patrim_liq=%s WHERE cnpj=%s AND dt_comptc=%s",
                        (amount, SECOND, LAST_DAY))

    set_daily(301)
    with closing(pg_client.connect(url)) as old, old.cursor() as writer:
        writer.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        writer.execute("SELECT vl_patrim_liq FROM public.cvm_fi_diario WHERE cnpj=%s AND dt_comptc=%s",
                       (SECOND, LAST_DAY))
        assert writer.fetchone() == (Decimal("301"),)
        set_daily(300)

        def attempt_refresh():
            writer.execute("SET LOCAL lock_timeout='100ms'")
            writer.execute("SAVEPOINT refresh")
            with pytest.raises(LockNotAvailable):
                writer.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY public.fact_fund_monthly")
            writer.execute("ROLLBACK TO SAVEPOINT refresh")

        def refresh_after_read(cur, release_id):
            nav = reconcile(cur, release_id)
            attempt_refresh()
            return nav

        monkeypatch.setattr(pilot, "_nav", refresh_after_read)
        with conn.cursor() as cur:
            try:
                pilot.lock_month(cur, PERIOD)
                pilot._load(cur, member, plan(daily_revision_id=daily_source))
                attempt_refresh()  # After even the final receipt and version check.
                cur.execute("""SELECT vl_patrim_liq FROM public.fact_fund_monthly
                               WHERE cnpj=%s AND period=%s AND entity_type='fi'""", (SECOND, PERIOD))
                assert cur.fetchone() == (Decimal("300"),)
            finally:
                conn.rollback()
        # Prove that this real transaction would otherwise restore stale values.
        writer.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY public.fact_fund_monthly")
        writer.execute("""SELECT vl_patrim_liq FROM public.fact_fund_monthly
                          WHERE cnpj=%s AND period=%s AND entity_type='fi'""", (SECOND, PERIOD))
        assert writer.fetchone() == (Decimal("301"),)
        old.rollback()


def _attempt_late_writes(url, revision):
    # A second session could previously change ETF membership, then complete
    # REFRESH CONCURRENTLY between the digest and the final refresh check.
    with closing(pg_client.connect(url)) as other, other.cursor() as writer:
        for sql, params in (
            ("INSERT INTO public.cvm_etf_registry (ticker, cnpj) VALUES ('TEMP1', %s)", (SECOND,)),
            ("UPDATE public.cvm_fi_diario SET vl_patrim_liq=301 WHERE cnpj=%s AND dt_comptc=%s", (SECOND, LAST_DAY)),
            ("UPDATE public.cvm_fi_diario_2026 SET vl_patrim_liq=301 WHERE cnpj=%s", (SECOND,)),
            ("UPDATE public.cvm_fi_diario_revision SET fund_count=1 WHERE id=%s", (revision,)),
        ):
            writer.execute("SET LOCAL lock_timeout='100ms'")
            with pytest.raises(LockNotAvailable):
                writer.execute(sql, params)
            other.rollback()
        writer.execute("LOCK TABLE public.cvm_fi_diario_2025 IN ROW EXCLUSIVE MODE NOWAIT")
        other.rollback()


def _change_reader_during_action(url, monkeypatch, run, operation):
    name = "_" + operation["action"]
    original = getattr(pilot, name)

    def set_timeout(seconds):
        with closing(pg_client.connect(url)) as writer, writer, writer.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout='500ms'")
            cur.execute("""ALTER FUNCTION api.portfolio_lookthrough(text[],date,integer)
                           SET statement_timeout=%s""", (seconds,))

    def drift(*args):
        result = original(*args)
        set_timeout("9s")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(pilot, name, drift)
        try:
            with pytest.raises(ValueError, match="reader preflight"):
                run(operation)
        finally:
            set_timeout("8s")


def test_pilot_transaction_and_withdrawal(local_db, two_lots, daily_source, monkeypatch):
    url, conn = local_db
    receipt, member = two_lots
    ids = []

    def load():
        return plan(daily_revision_id=daily_source)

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
                run(load())
        with closing(pg_client.connect(url)) as other, other, other.cursor() as cur:
            pilot.lock_month(cur, PERIOD)
            with pytest.raises(ValueError, match="busy"):
                run(load())
        with closing(pg_client.connect(url)) as other, other, other.cursor() as cur:
            cur.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY public.fact_fund_monthly")
            with pytest.raises(ValueError, match="refresh"):
                run(load())
        with pytest.raises(ValueError, match="daily revision"):
            run(plan(daily_revision_id=daily_source + 1))
        assert history() == []
        with closing(pg_client.connect(url)) as other, other, other.cursor() as cur:
            cur.execute("LOCK TABLE public.cvm_etf_registry IN ROW EXCLUSIVE MODE NOWAIT")
            with pytest.raises(LockNotAvailable):
                run(load())
        assert history() == [("error", 0)]
        failed = load()
        with pytest.raises(ValueError, match="budget"):
            run(failed, monotonic() - 301)
        assert bank_release_health(db, PERIOD) == {"status": "unloaded"}
        with pytest.raises(ValueError, match="already used"):
            run(failed)
        with pytest.raises(ValueError, match="NAV"):
            run(load() | {"nav": [[0, 0, "0.00"]]*3})
        # No aggregate exception changes with a cent of ordinary NAV drift.
        with conn, conn.cursor() as cur:
            cur.execute("""UPDATE public.cvm_fi_diario SET vl_patrim_liq=300.01
                           WHERE cnpj=%s AND dt_comptc=%s AND id_subclasse=''""", (SECOND, LAST_DAY))
        with pytest.raises(ValueError, match="daily NAV subclass"):
            run(load())
        with conn, conn.cursor() as cur:
            cur.execute("REFRESH MATERIALIZED VIEW public.fact_fund_monthly")
        with pytest.raises(ValueError, match="holder NAV"):
            run(load())
        with conn, conn.cursor() as cur:
            cur.execute("""UPDATE public.cvm_fi_diario SET vl_patrim_liq=300
                           WHERE cnpj=%s AND dt_comptc=%s AND id_subclasse=''""", (SECOND, LAST_DAY))
            cur.execute("REFRESH MATERIALIZED VIEW public.fact_fund_monthly")
        assert history() == [("error", 0)]*5
        _change_reader_during_action(url, monkeypatch, run, load())
        assert history() == [("error", 0)]*6
        assert bank_release_health(db, PERIOD) == {"status": "unloaded"}
        approved = load()
        reconcile = pilot._nav

        def attempt_race(cur, release_id):
            result = reconcile(cur, release_id)
            _attempt_late_writes(url, daily_source)
            return result

        with monkeypatch.context() as patch:
            patch.setattr(pilot, "_nav", attempt_race)
            result = run(approved)
        release = result["release_id"]
        assert read() == [(Decimal("100.01"),)]
        with pytest.raises(ValueError, match="predecessor"):
            run(load())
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
        _change_reader_during_action(url, monkeypatch, run, plan("withdraw", release))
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
        assert history() == [("error", 0)]*6 + [("ok", 2), ("error", 0), ("ok", 1)]
        with pytest.raises(ValueError, match="withdrawn"):
            store_release(db, receipt, member)
        with pytest.raises(ValueError, match="predecessor"):
            run(load())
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

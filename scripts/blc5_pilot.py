"""Operator-only August pilot. No workflow, fetch, schema bootstrap or broad selector."""

import argparse
import json
import os
import re
import subprocess
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from time import monotonic
from uuid import UUID
from zipfile import ZipFile

from psycopg2 import ProgrammingError
from psycopg2.extensions import parse_dsn

from src.parsers.fi_cda_bancos import PARSER_VERSION, select_member
from src.pipeline import ingest_log
from src.store import pg_client
from src.store.blc5_preflight import preflight
from src.store.cda_bancos import Release, _store_locked

MIB = 1 << 20
PERIOD = date(2026, 8, 1)
ARCHIVE_BYTES = 27_191_012
MEMBER_BYTES = 31_382_439
RECEIPT = Release(
    PERIOD,
    "b03b2a8dd7eb02613570077c8509e156b1fc0c3970914c53ab138b6f933e7aa2",
    "eba51fb2c35fffd9d0c8db027429c1188b8043864970078e42c63f9a66a8bb1c",
    "cda_fi_BLC_5_202608.csv",
    "https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/cda_fi_202608.zip",
    95_884, 3_119, Decimal("941137119277.69"),
)
# Distinct issuers, explicit zeroes, invalid fields, compound keys, row hashes,
# then lots with no embargo, September embargo and November embargo.
PROFILE = (179, 401, 0, 62417, 95884, 34212, 1985, 59687)
BUDGET = dict(relation_mib=80, wal_mib=128, stage_mib=64, spill_mib=32, seconds=300)
ROOT = Path(__file__).resolve().parents[1]


def _payload(path):
    with path.open("rb") as source:
        data = source.read(ARCHIVE_BYTES + 1)
    if len(data) != ARCHIVE_BYTES or sha256(data).hexdigest() != RECEIPT.archive_sha256:
        raise ValueError("unexpected August archive size or digest")
    with ZipFile(BytesIO(data)) as zf:
        name, member = select_member(zf, PERIOD)
    if (PARSER_VERSION != 1 or name != RECEIPT.member or len(member) != MEMBER_BYTES
            or sha256(member).hexdigest() != RECEIPT.member_sha256):
        raise ValueError("unexpected August member or parser")
    return member


def _fresh(plan, now):
    checked = datetime.fromisoformat(plan["checked_at"])
    if checked.tzinfo is None or not 0 <= (now - checked).total_seconds() <= 300:
        raise ValueError("need fresh, offset-aware operational checks")


def _valid_nav(rows):
    return (isinstance(rows, list) and len(rows) == 3 and all(
        isinstance(row, list) and len(row) == 3 and type(row[0]) is int
        and type(row[1]) is int and 0 <= row[0] <= row[1] <= RECEIPT.source_rows
        and isinstance(row[2], str) and re.fullmatch(r"-?[0-9]+[.][0-9]{2}", row[2])
        for row in rows
    ))


def _authorize(action, raw):
    # The digest comes from the owner-controlled runner, never from a CLI flag.
    if sha256(raw).hexdigest() != os.environ.get(f"BLC5_{action.upper()}_APPROVAL_SHA256"):
        raise ValueError("HOLD: exact owner-approved plan required")
    plan = json.loads(raw)
    keys = {"action", "approval_id", "commit", "host", "user", "archive_sha256",
            "scope", "budget", "recovery_point", "checked_at", "free_bytes",
            "health_run", "health_ok", "queue_clear", "release_id"}
    keys |= {"nav"} if action == "load" else {"reason"}
    if (not isinstance(plan, dict) or set(plan) != keys or action not in ("load", "withdraw")
            or plan["action"] != action or plan["scope"] != "fi/cda_bancos/2026-08"
            or plan["archive_sha256"] != RECEIPT.archive_sha256 or plan["budget"] != BUDGET
            or str(UUID(plan["approval_id"])) != plan["approval_id"]
            or not re.fullmatch(r"[0-9a-f]{40}", plan["commit"])
            or not re.fullmatch(r"[a-zA-Z0-9.-]+", plan["host"]) or not plan["user"].strip()
            or not plan["recovery_point"].strip() or type(plan["health_run"]) is not int
            or plan["health_run"] <= 0 or plan["health_ok"] is not True or plan["queue_clear"] is not True
            or type(plan["free_bytes"]) is not int or plan["free_bytes"] < 512 * MIB
            or type(plan["release_id"]) is not int
            or (action == "load" and (plan["release_id"] != 0 or not _valid_nav(plan["nav"])))
            or (action == "withdraw" and (plan["release_id"] < 1 or not plan["reason"].strip()))):
        raise ValueError("invalid scope, recovery evidence, health or budget")
    _fresh(plan, datetime.now(timezone.utc))
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if (head != plan["commit"] or os.getenv("GITHUB_SHA", head) != head
            or subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)):
        raise ValueError("need clean approved revision")
    return plan


def _target(plan, params):
    if (params.get("host") != plan["host"] or params.get("user") != plan["user"]
            or params.get("port") != "5432" or params.get("dbname") != "postgres"
            or params.get("sslmode") != "verify-full" or params.get("hostaddr")
            or params.get("service") or params.get("options")):
        raise ValueError("unapproved pilot destination")


def _destination(plan):
    if any(k in os.environ for k in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS")):
        raise ValueError("inherited connection routing is forbidden")
    url = os.environ.get("BLC5_PILOT_URL", "")
    try:
        params = parse_dsn(url)
    except ProgrammingError:
        raise ValueError("invalid pilot destination") from None
    if set(params) - {"user", "password", "host", "port", "dbname", "sslmode", "sslrootcert"}:
        raise ValueError("unexpected pilot connection options")
    _target(plan, params)
    return url


def _nav(cur, release_id):
    """Return holder / lot counts and BRL for missing, nonpositive and exceeded NAV."""
    cur.execute("""
        WITH b AS (
            SELECT cnpj, count(*) lots, sum(vl_merc_pos_final) brl
            FROM public.cvm_fi_cda_bancos WHERE release_id = %s GROUP BY cnpj
        ), classified AS (
            SELECT lots, brl, CASE WHEN f.vl_patrim_liq IS NULL THEN 1
                                  WHEN f.vl_patrim_liq <= 0 THEN 2
                                  WHEN brl > f.vl_patrim_liq THEN 3 ELSE 0 END AS kind
            FROM b LEFT JOIN public.fact_fund_monthly f
              ON f.entity_type = 'fi' AND f.period = %s AND f.cnpj = b.cnpj
        )
        SELECT kind, count(*), sum(lots), sum(brl) FROM classified GROUP BY kind
    """, (release_id, PERIOD))
    counts = [[0, 0, "0.00"] for _ in range(4)]
    for kind, holders, lots, brl in cur:
        counts[kind] = [holders, int(lots), format(brl, ".2f")]
    if sum(row[0] for row in counts) != RECEIPT.fund_count:
        raise ValueError("NAV join multiplied holders")
    return counts[1:]


def _load(cur, payload, plan):
    _store_locked(cur, RECEIPT, payload)
    cur.execute("""SELECT id FROM public.cvm_fi_cda_bancos_release
                   WHERE period = %s AND unresolved_rows = 0 AND published_at IS NULL""", (PERIOD,))
    (release_id,), = cur.fetchall()
    cur.execute("""
        SELECT count(DISTINCT cnpj_emissor), count(*) FILTER (WHERE vl_merc_pos_final = 0),
               count(*) FILTER (WHERE vl_merc_pos_final IS NULL OR dt_venc IS NULL
                    OR dt_comptc <> DATE '2026-08-31' OR cnpj_emissor IS NULL),
               count(DISTINCT (cnpj, cnpj_emissor, dt_venc)), count(DISTINCT row_hash),
               count(*) FILTER (WHERE dt_confid_aplic IS NULL),
               count(*) FILTER (WHERE dt_confid_aplic = DATE '2026-09-30'),
               count(*) FILTER (WHERE dt_confid_aplic = DATE '2026-11-29')
        FROM public.cvm_fi_cda_bancos WHERE release_id = %s
    """, (release_id,))
    if cur.fetchone() != PROFILE:
        raise ValueError("August issuer, occurrence or embargo reconciliation failed")
    if _nav(cur, release_id) != plan["nav"]:
        raise ValueError("August NAV exceptions changed")
    return release_id


def _withdraw(cur, plan):
    # Match the original receipt even when its positions failed a later check.
    cur.execute("""
        INSERT INTO public.cvm_fi_cda_bancos_withdrawal (release_id, period, reason, approval_id)
        SELECT id, period, %s, %s::uuid FROM public.cvm_fi_cda_bancos_release
        WHERE period = %s AND id = %s AND archive_sha256 = %s AND member_sha256 = %s
          AND member_name = %s AND parser_version = 1 AND source_rows = %s
          AND fund_count = %s AND reported_brl = %s AND unresolved_rows = 0
          AND source_url = %s AND published_at IS NULL AND first_observed_at < clock_timestamp()
        ON CONFLICT ON CONSTRAINT uq_bancos_withdrawal DO NOTHING RETURNING release_id
    """, (plan["reason"], plan["approval_id"], PERIOD, plan["release_id"], RECEIPT.archive_sha256,
          RECEIPT.member_sha256, RECEIPT.member, RECEIPT.source_rows, RECEIPT.fund_count,
          RECEIPT.reported_brl, RECEIPT.source_url))
    if cur.fetchone() != (plan["release_id"],):
        raise ValueError("receipt mismatch or already withdrawn")
    # Confirm the same visibility boundary the reader will use before logging success.
    cur.execute("""
        SELECT 1 FROM public.cvm_fi_cda_bancos_withdrawal w
        JOIN public.cvm_fi_cda_bancos_release r ON r.id = w.release_id AND r.period = w.period
        WHERE w.release_id = %s AND w.approval_id = %s::uuid AND w.period = %s
          AND w.withdrawn_at > r.first_observed_at AND w.withdrawn_at <= statement_timestamp()
    """, (plan["release_id"], plan["approval_id"], PERIOD))
    if cur.fetchone() != (1,):
        raise ValueError("withdrawal timestamp did not take effect")
    return plan["release_id"]


def _usage(cur):
    cur.execute("""
        SELECT pg_total_relation_size('public.cvm_fi_cda_bancos')
             + pg_total_relation_size('public.cvm_fi_cda_bancos_release')
             + pg_total_relation_size('public.cvm_fi_cda_bancos_withdrawal'),
               pg_wal_lsn_diff(pg_current_wal_insert_lsn(), '0/0'),
               coalesce(pg_total_relation_size(to_regclass('pg_temp.bank_stage')), 0)
    """)
    return tuple(map(int, cur.fetchone()))


def _budget(before, after, seconds):
    size, wal, stage = after
    growth = size - before[0]
    written = wal - before[1]
    if (not 0 <= growth <= BUDGET["relation_mib"] * MIB or not 0 <= written <= BUDGET["wal_mib"] * MIB
            or stage > BUDGET["stage_mib"] * MIB or seconds >= BUDGET["seconds"]):
        raise ValueError("pilot exceeded budget")
    return dict(relation_bytes=growth, wal_bytes=written, stage_bytes=stage, seconds=round(seconds, 3))


def _run(conn, plan, payload, started):
    """One transaction, including the terminal audit. No retries on ambiguous commit."""
    load = plan["action"] == "load"
    if plan["action"] not in ("load", "withdraw") or load != (payload is not None):
        raise ValueError("invalid pilot operation")
    if load and sha256(payload).hexdigest() != RECEIPT.member_sha256:
        raise ValueError("member changed")
    audit = (plan["approval_id"], "fi", "cda_bancos" if load else "cda_bancos_withdrawal")
    failure = None
    with conn, conn.cursor() as cur:
        cur.execute("""SET LOCAL lock_timeout = '2s';
                       SET LOCAL statement_timeout = '60s';
                       SET LOCAL search_path = pg_catalog, pg_temp;
                       SET LOCAL max_parallel_workers_per_gather = 0;
                       SET LOCAL temp_file_limit = '32MB'""")
        cur.execute("SELECT pg_try_advisory_xact_lock(1523, %s)", (PERIOD.toordinal(),))
        if cur.fetchone() != (True,):
            raise ValueError("August writer already running")
        cur.execute("""LOCK TABLE public.cvm_fi_cda_bancos_release, public.cvm_fi_cda_bancos,
                       public.cvm_fi_cda_bancos_withdrawal IN SHARE ROW EXCLUSIVE MODE NOWAIT""")
        preflight(cur)
        cur.execute("SELECT clock_timestamp()")
        _fresh(plan, cur.fetchone()[0])
        cur.execute("SELECT id FROM public.cvm_fi_cda_bancos_release WHERE period = %s LIMIT 2", (PERIOD,))
        if cur.fetchall() != ([] if load else [(plan["release_id"],)]):
            raise ValueError("expected only the approved August predecessor")
        before = _usage(cur)

        def write(cursor, table, rows, conflict_columns):
            row, = rows
            row["git_sha"] = plan["commit"]
            if row["status"] == "running":
                # Consume a run ID once, even when the member later rolls back.
                cols = ", ".join(row)
                values = ", ".join(["%s"] * len(row))
                cursor.execute(f"""INSERT INTO public.cvm_ingest_log ({cols}) VALUES ({values})
                                    ON CONFLICT (run_id) DO NOTHING""", tuple(row.values()))
                if cursor.rowcount != 1:
                    raise ValueError("pilot approval already used")
                return 1
            pg_client.execute_upsert(cursor, "public.cvm_ingest_log", rows, conflict_columns)
            if cursor.rowcount != 1:
                raise ValueError("missing terminal audit record")
            return 1

        ingest_log.start(cur, *audit, period_year=2026, period_month=8, upsert=write)
        cur.execute("SAVEPOINT pilot")
        try:
            release_id = _load(cur, payload, plan) if load else _withdraw(cur, plan)
            ingest_log.finish(cur, *audit, status="ok", rows=RECEIPT.source_rows if load else 1, upsert=write)
            cur.execute("SELECT clock_timestamp()")
            _fresh(plan, cur.fetchone()[0])
            usage = _budget(before, _usage(cur), monotonic() - started)
        except BaseException as exc:
            cur.execute("ROLLBACK TO SAVEPOINT pilot")
            ingest_log.finish(cur, *audit, status="error", rows=0, error=type(exc).__name__, upsert=write)
            failure = exc
    if failure is not None:
        raise failure
    return dict(approval_id=plan["approval_id"], release_id=release_id, action=plan["action"], **usage)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("load", "withdraw"))
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    if (args.action == "load") != (args.archive is not None):
        parser.error("only load requires an archive")
    started = monotonic()
    plan = _authorize(args.action, args.plan.read_bytes())
    url = _destination(plan)
    payload = _payload(args.archive) if args.archive else None
    with closing(pg_client.connect(url, connect_timeout=10, gssencmode="disable")) as conn:
        _target(plan, conn.info.dsn_parameters)
        if not conn.info.ssl_in_use:
            raise ValueError("pilot requires TLS")
        result = _run(conn, plan, payload, started)
    print(json.dumps(result))


if __name__ == "__main__":
    main()

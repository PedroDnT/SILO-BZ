"""Convert the legacy ``fact_credit_market`` rows to the once-per-row layout (#1395).

PR #1393 (#1388) made new B3 credit captures store each fact once, in
``fact_credit_observation``, with one ``b3_credit_capture_row`` link per source
row a capture held. Rows written before it are still in ``fact_credit_market``,
each unchanged observation once per capture. This script moves them, following
the plan in the body of PR #1393:

* Captures are converted oldest ``observed_at`` first, ``--batch-size`` (20) at a
  time, each batch in ONE transaction: a capture present in both layouts would
  read twice through the ``UNION ALL`` view ``fact_credit_market_full``.
* Per batch: (1) the hash-clash pre-check, within the batch and against the
  observations already stored; (2) insert the observations and (3) the links,
  both ``ON CONFLICT DO NOTHING``; (4) before the delete, every capture must read
  twice its legacy count through the view, and its linked rows must equal its
  legacy rows exactly (``EXCEPT ALL`` both ways); (5) delete the legacy rows;
  (6) after the delete each capture must read exactly its legacy rows, and the
  row counts are printed.
* Any failed check raises, the batch rolls back, and the run exits non-zero.

Resumable: a batch is "the captures that still have legacy rows", so a rerun
continues where the last committed batch stopped. Idempotent: every write is
``ON CONFLICT DO NOTHING`` on the natural key, and a converted capture has no
legacy rows left to select.

Modes (exactly one):

``--dry-run``  one batch inside a transaction that is ROLLED BACK. Prints the
               counts and the estimated size gain. Changes nothing.
``--full``     every batch, each committed on its own. Stops before a batch that
               would pass ``--max-minutes`` and exits 0 with the captures left;
               rerun to continue.
``--vacuum``   ``VACUUM FULL fact_credit_market`` (AccessExclusiveLock), then
               ``ANALYZE`` of the new tables. Refuses unless the legacy table is
               empty. Run it outside the daily window, 03:00 UTC-3 (06:00 UTC).

Connects only through ``src.store.pg_client`` (``POSTGRES_URL``).

    python scripts/convert_credit_legacy.py --dry-run
    python scripts/convert_credit_legacy.py --full --max-minutes 330
    python scripts/convert_credit_legacy.py --vacuum
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.store import pg_client  # noqa: E402

DEFAULT_BATCH = 20
# The Actions job cap is 360 min; the workflow's timeout sits above this.
DEFAULT_MAX_MINUTES = 330

KEY = "instrument_code, trade_date, settlement_date, trade_classification, metric, row_sha256"
COLS = ("source, instrument_code, trade_date, settlement_date, trade_classification, "
        "isin, issuer_name, metric, unit, value, row_sha256")
PAYLOAD = "source, isin, issuer_name, unit, value"
# The legacy table holds row_sha256 as 64 hex characters, the new tables as its
# 32 raw bytes (migration 106, #1431). Every read of the legacy rows that meets
# the new tables decodes the hex, so joins compare bytes and use their indexes.
LEGACY_SHA = "decode(row_sha256, 'hex') AS row_sha256"
LEGACY_KEY = KEY.replace("row_sha256", LEGACY_SHA)
LEGACY_COLS = COLS.replace("row_sha256", LEGACY_SHA)


class ConversionCheckFailed(RuntimeError):
    """A check of the PR #1393 plan failed: the batch is rolled back."""


class _DryRunRollback(Exception):
    """Raised inside the dry-run transaction so ``transaction()`` rolls it back."""


def _log(msg: str) -> None:
    print(msg, flush=True)


def _mb(n: float) -> str:
    return f"{n / 2**20:,.1f} MB"


def require_tables(cur) -> None:
    for rel in ("fact_credit_market", "fact_credit_observation",
                "b3_credit_capture_row", "fact_credit_market_full"):
        cur.execute("SELECT to_regclass(%s) IS NOT NULL", (f"public.{rel}",))
        if not cur.fetchone()[0]:
            raise ConversionCheckFailed(
                f"public.{rel} is missing: apply migration 103 first")
    for rel in ("fact_credit_observation", "b3_credit_capture_row"):
        cur.execute("SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                    "WHERE attrelid = %s::regclass AND attname = 'row_sha256'",
                    (f"public.{rel}",))
        if cur.fetchone()[0] != "bytea":
            raise ConversionCheckFailed(
                f"public.{rel}.row_sha256 is not bytea: apply migration 106 first")


def next_batch(cur, size: int) -> List[str]:
    """The oldest ``size`` captures that still hold legacy rows, any status."""
    cur.execute(
        "SELECT c.capture_id::text FROM b3_credit_capture c "
        "WHERE EXISTS (SELECT 1 FROM fact_credit_market f WHERE f.capture_id = c.capture_id) "
        "ORDER BY c.observed_at, c.capture_id LIMIT %s",
        (size,),
    )
    return [r[0] for r in cur.fetchall()]


def _per_capture(cur, relation: str, ids: Sequence[str]) -> Dict[str, int]:
    cur.execute(
        f"SELECT capture_id::text, count(*) FROM {relation} "
        "WHERE capture_id = ANY(%s::uuid[]) GROUP BY 1",
        (list(ids),),
    )
    return {k: int(v) for k, v in cur.fetchall()}


def _count(cur, sql: str, params: Any = None) -> int:
    cur.execute(sql, params)
    return int(cur.fetchone()[0])


def convert_batch(cur, ids: Sequence[str]) -> Dict[str, Any]:
    """Convert one batch on ``cur``, which must already be inside a transaction.

    Raises ``ConversionCheckFailed`` on any failed check; the caller's
    transaction then rolls the whole batch back.
    """
    ids = list(ids)
    cur.execute("SET LOCAL statement_timeout = 0")
    cur.execute("SET LOCAL lock_timeout = '5min'")
    # Hold the batch's captures still: nothing else may write their rows meanwhile.
    cur.execute("SELECT 1 FROM b3_credit_capture WHERE capture_id = ANY(%s::uuid[]) "
                "ORDER BY capture_id FOR UPDATE", (ids,))

    legacy = _per_capture(cur, "fact_credit_market", ids)
    missing = [i for i in ids if not legacy.get(i)]
    if missing:
        raise ConversionCheckFailed(f"captures with no legacy rows in the batch: {missing}")
    legacy_rows = sum(legacy.values())

    linked = _count(cur, "SELECT count(*) FROM b3_credit_capture_row "
                         "WHERE capture_id = ANY(%s::uuid[])", (ids,))
    if linked:
        raise ConversionCheckFailed(
            f"{linked} link rows already exist for captures that still hold legacy rows")

    # (1) Pre-check. Within the batch: one key + hash, one payload.
    clashes = _count(cur, f"""
        SELECT count(*) FROM (
            SELECT 1 FROM fact_credit_market
            WHERE capture_id = ANY(%s::uuid[])
            GROUP BY {KEY}
            HAVING count(DISTINCT jsonb_build_array({PAYLOAD})) > 1
        ) x""", (ids,))
    if clashes:
        raise ConversionCheckFailed(
            f"hash clash: {clashes} key+row_sha256 groups carry more than one payload")
    # Against what is stored: DO NOTHING would keep the stored payload.
    stored_clashes = _count(cur, f"""
        SELECT count(*) FROM (
            SELECT DISTINCT {LEGACY_COLS} FROM fact_credit_market
            WHERE capture_id = ANY(%s::uuid[])
        ) b
        JOIN fact_credit_observation o USING ({KEY})
        WHERE (b.source, b.isin, b.issuer_name, b.unit, b.value)
              IS DISTINCT FROM (o.source, o.isin, o.issuer_name, o.unit, o.value)""", (ids,))
    if stored_clashes:
        raise ConversionCheckFailed(
            f"hash clash: {stored_clashes} legacy rows differ from the stored observation "
            "with the same key and row_sha256")
    # Against captures outside the batch: a fact new to a (trade_date, row_sha256)
    # that another capture already links would join into that capture's rows too.
    leaks = _count(cur, f"""
        SELECT count(*) FROM (
            SELECT DISTINCT {LEGACY_KEY} FROM fact_credit_market
            WHERE capture_id = ANY(%(ids)s::uuid[])
        ) b
        WHERE EXISTS (SELECT 1 FROM b3_credit_capture_row r
                      WHERE r.trade_date = b.trade_date AND r.row_sha256 = b.row_sha256
                        AND NOT r.capture_id = ANY(%(ids)s::uuid[]))
          AND NOT EXISTS (SELECT 1 FROM fact_credit_observation o
                          WHERE (o.instrument_code, o.trade_date, o.settlement_date,
                                 o.trade_classification, o.metric, o.row_sha256)
                              = (b.instrument_code, b.trade_date, b.settlement_date,
                                 b.trade_classification, b.metric, b.row_sha256))""",
                   {"ids": ids})
    if leaks:
        raise ConversionCheckFailed(
            f"metric-set clash: {leaks} legacy facts are new to a source row that captures "
            "outside the batch already link; inserting them would change what those read")

    sizes_before = _new_table_bytes(cur)

    # (2) Observations, once per source row and metric.
    cur.execute(f"""
        INSERT INTO fact_credit_observation ({COLS})
        SELECT DISTINCT {LEGACY_COLS} FROM fact_credit_market
        WHERE capture_id = ANY(%s::uuid[])
        ON CONFLICT ON CONSTRAINT uq_fact_credit_observation DO NOTHING""", (ids,))
    obs_inserted = cur.rowcount
    # (3) One link per source row each capture held.
    cur.execute(f"""
        INSERT INTO b3_credit_capture_row (capture_id, trade_date, row_sha256)
        SELECT DISTINCT capture_id, trade_date, {LEGACY_SHA} FROM fact_credit_market
        WHERE capture_id = ANY(%s::uuid[])
        ON CONFLICT ON CONSTRAINT uq_b3_credit_capture_row DO NOTHING""", (ids,))
    links_inserted = cur.rowcount
    # The view's join plans on these; before the first batch they were never analysed.
    cur.execute("ANALYZE fact_credit_observation")
    cur.execute("ANALYZE b3_credit_capture_row")

    # (4) Check before delete: legacy plus linked is twice the legacy count ...
    both = _per_capture(cur, "fact_credit_market_full", ids)
    bad = {i: (legacy[i], both.get(i, 0)) for i in ids if both.get(i, 0) != 2 * legacy[i]}
    if bad:
        raise ConversionCheckFailed(
            f"count check before delete failed (capture: legacy, view): {bad}")
    # ... and the linked rows are the legacy rows, value for value, the hash
    # compared as hex text, the form the legacy table and the view hold.
    linked_arm = """
        SELECT r.capture_id, o.source, o.instrument_code, o.trade_date, o.settlement_date,
               o.trade_classification, o.isin, o.issuer_name, o.metric, o.unit, o.value,
               encode(o.row_sha256, 'hex') AS row_sha256
        FROM b3_credit_capture_row r
        JOIN fact_credit_observation o
          ON o.trade_date = r.trade_date AND o.row_sha256 = r.row_sha256
        WHERE r.capture_id = ANY(%(ids)s::uuid[])"""
    legacy_arm = f"""
        SELECT capture_id, {COLS} FROM fact_credit_market
        WHERE capture_id = ANY(%(ids)s::uuid[])"""
    for left, right, what in ((legacy_arm, linked_arm, "legacy rows missing from the links"),
                              (linked_arm, legacy_arm, "linked rows not in the legacy rows")):
        diff = _count(cur, f"SELECT count(*) FROM (({left}) EXCEPT ALL ({right})) d",
                      {"ids": ids})
        if diff:
            raise ConversionCheckFailed(f"content check before delete failed: {diff} {what}")

    sizes_after = _new_table_bytes(cur)

    # (5) Delete the legacy rows.
    cur.execute("DELETE FROM fact_credit_market WHERE capture_id = ANY(%s::uuid[])", (ids,))
    deleted = cur.rowcount
    if deleted != legacy_rows:
        raise ConversionCheckFailed(f"deleted {deleted} legacy rows, expected {legacy_rows}")

    # (6) After: each capture reads exactly what it held.
    after = _per_capture(cur, "fact_credit_market_full", ids)
    bad = {i: (legacy[i], after.get(i, 0)) for i in ids if after.get(i, 0) != legacy[i]}
    if bad:
        raise ConversionCheckFailed(
            f"count check after delete failed (capture: legacy before, view after): {bad}")

    return {
        "captures": len(ids),
        "legacy_rows": legacy_rows,
        "observations_inserted": obs_inserted,
        "links_inserted": links_inserted,
        "deleted": deleted,
        "view_rows_for_batch": sum(after.values()),
        "new_bytes_growth": sizes_after - sizes_before,
    }


def _new_table_bytes(cur) -> int:
    return _count(cur, "SELECT pg_total_relation_size('fact_credit_observation') "
                       "+ pg_total_relation_size('b3_credit_capture_row')")


def _legacy_bytes(cur) -> Dict[str, float]:
    return {"bytes": float(_count(cur, "SELECT pg_total_relation_size('fact_credit_market')"))}


def _new_totals(cur) -> Dict[str, int]:
    """Exact counts of the new tables, once per run; batches add their inserts."""
    return {"observations": _count(cur, "SELECT count(*) FROM fact_credit_observation"),
            "links": _count(cur, "SELECT count(*) FROM b3_credit_capture_row")}


def _print_batch(n: int, stats: Dict[str, Any], legacy_left: int, seconds: float,
                 totals: Dict[str, int]) -> None:
    totals["observations"] += stats["observations_inserted"]
    totals["links"] += stats["links_inserted"]
    _log(f"batch {n}: {stats['captures']} captures, {stats['legacy_rows']:,} legacy rows "
         f"-> {stats['observations_inserted']:,} observations + "
         f"{stats['links_inserted']:,} links inserted, {stats['deleted']:,} legacy deleted; "
         f"view rows for the batch {stats['view_rows_for_batch']:,} "
         f"(= legacy before); totals: legacy left {legacy_left:,}, "
         f"observations {totals['observations']:,}, links {totals['links']:,}; "
         f"{seconds:.1f} s")


def dry_run(client, batch_size: int) -> Dict[str, Any] | None:
    """Run one batch and roll it back. Returns the batch counts, or None."""
    result: Dict[str, Any] = {}
    try:
        with pg_client.transaction(client) as cur:
            cur.execute("SET LOCAL statement_timeout = 0")
            require_tables(cur)
            legacy_total = _count(cur, "SELECT count(*) FROM fact_credit_market")
            totals = _new_totals(cur)
            ids = next_batch(cur, batch_size)
            if not ids:
                _log("dry-run: no legacy rows left; nothing to convert")
                return None
            stats = _legacy_bytes(cur)
            started = time.monotonic()
            result = convert_batch(cur, ids)
            seconds = time.monotonic() - started
            _print_batch(1, result, legacy_total - result["deleted"], seconds, totals)
            result.update(legacy_total=legacy_total, seconds=seconds, **stats)
            raise _DryRunRollback()
    except _DryRunRollback:
        pass
    _log("dry-run: ROLLED BACK; nothing was changed")
    _print_size_estimate(result)
    return result


def _print_size_estimate(r: Dict[str, Any]) -> None:
    if not r.get("legacy_total"):
        return
    # Bytes per legacy row, heap plus indexes, from the exact row count.
    per_row = r["bytes"] / r["legacy_total"]
    freed = r["legacy_rows"] * per_row
    grown = r["new_bytes_growth"]
    _log(f"size estimate (this batch): {r['legacy_rows']:,} legacy rows x "
         f"{per_row:,.0f} B = {_mb(freed)} freed after VACUUM FULL; the new tables grew "
         f"{_mb(grown)}; net gain {_mb(freed - grown)}")
    scale = r["legacy_total"] / r["legacy_rows"]
    _log(f"size estimate (whole table, scaled from this batch): {_mb(r['bytes'])} legacy "
         f"-> about {_mb(grown * scale)} in the new tables; gain about "
         f"{_mb(r['bytes'] - grown * scale)}. Batch-local: the oldest captures may "
         "dedupe differently from the rest, and the rolled-back rows leave reusable "
         "dead space in the new tables")
    batches = -(-r.get("legacy_total", 0) // max(r["legacy_rows"], 1))
    _log(f"full run estimate: about {batches} batches of this size, about "
         f"{batches * r['seconds'] / 60:.0f} min at this batch's speed")


def full_run(client, batch_size: int, max_minutes: float) -> int:
    """Convert every batch. Returns the legacy rows left (0 when done)."""
    budget = max_minutes * 60
    started = time.monotonic()
    with client.cursor() as cur:
        # The whole-table scans here run outside a batch: no role default may cut them.
        cur.execute("SET statement_timeout = 0")
        require_tables(cur)
        legacy_left = _count(cur, "SELECT count(*) FROM fact_credit_market")
        totals = _new_totals(cur)
    _log(f"full: {legacy_left:,} legacy rows to convert, batches of {batch_size} captures, "
         f"budget {max_minutes:g} min")
    slowest = 0.0
    n = 0
    while legacy_left:
        elapsed = time.monotonic() - started
        if n and elapsed + 1.5 * slowest > budget:
            with client.cursor() as cur:
                cur.execute("SET statement_timeout = 0")
                cur.execute("SELECT count(DISTINCT capture_id) FROM fact_credit_market")
                captures_left = int(cur.fetchone()[0])
            _log(f"::warning::full: stopped at the time budget after {n} batches "
                 f"({elapsed / 60:.1f} min); {legacy_left:,} legacy rows in "
                 f"{captures_left} captures left. Rerun --full to continue.")
            return legacy_left
        t0 = time.monotonic()
        with pg_client.transaction(client) as cur:
            ids = next_batch(cur, batch_size)
            if not ids:
                raise ConversionCheckFailed(
                    f"{legacy_left:,} legacy rows counted but no capture holds any")
            stats = convert_batch(cur, ids)
        seconds = time.monotonic() - t0
        slowest = max(slowest, seconds)
        n += 1
        legacy_left -= stats["deleted"]
        _print_batch(n, stats, legacy_left, seconds, totals)

    with client.cursor() as cur:
        cur.execute("SET statement_timeout = 0")
        cur.execute("SELECT EXISTS (SELECT 1 FROM fact_credit_market)")
        if cur.fetchone()[0]:
            raise ConversionCheckFailed("legacy rows remain after the last batch")
        cur.execute("ANALYZE fact_credit_observation")
        cur.execute("ANALYZE b3_credit_capture_row")
    _log(f"full: done, {n} batches in {(time.monotonic() - started) / 60:.1f} min; "
         "fact_credit_market is empty. Next: --vacuum outside the daily window.")
    return 0


def vacuum(client) -> None:
    """VACUUM FULL the empty legacy table. Refuses while it holds any row."""
    with client.cursor() as cur:  # autocommit: VACUUM cannot run in a transaction
        require_tables(cur)
        cur.execute("SELECT EXISTS (SELECT 1 FROM fact_credit_market)")
        if cur.fetchone()[0]:
            raise ConversionCheckFailed(
                "fact_credit_market still holds legacy rows: run --full to the end first")
        before = _count(cur, "SELECT pg_total_relation_size('fact_credit_market')")
        cur.execute("SET statement_timeout = 0")
        # Give up rather than queue every reader of the view behind the lock;
        # re-dispatch once the long reader is gone.
        cur.execute("SET lock_timeout = '15s'")
        cur.execute("VACUUM FULL fact_credit_market")
        cur.execute("ANALYZE fact_credit_observation")
        cur.execute("ANALYZE b3_credit_capture_row")
        after = _count(cur, "SELECT pg_total_relation_size('fact_credit_market')")
        new = _new_table_bytes(cur)
    _log(f"vacuum: fact_credit_market {_mb(before)} -> {_mb(after)} "
         f"({_mb(before - after)} returned); new tables {_mb(new)}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true",
                      help="one batch inside a transaction that is rolled back")
    mode.add_argument("--full", action="store_true", help="every batch, each committed")
    mode.add_argument("--vacuum", action="store_true",
                      help="VACUUM FULL the legacy table; refuses unless it is empty")
    p.add_argument("--batch-size", type=int, default=DEFAULT_BATCH,
                   help=f"captures per batch (default {DEFAULT_BATCH})")
    p.add_argument("--max-minutes", type=float, default=DEFAULT_MAX_MINUTES,
                   help=f"--full stops before a batch past this (default {DEFAULT_MAX_MINUTES})")
    args = p.parse_args(argv)
    if args.batch_size < 1:
        p.error("--batch-size must be at least 1")
    if args.max_minutes <= 0:
        p.error("--max-minutes must be positive")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    client = pg_client.get_pg_client()
    try:
        if args.dry_run:
            dry_run(client, args.batch_size)
        elif args.full:
            full_run(client, args.batch_size, args.max_minutes)
        else:
            vacuum(client)
    finally:
        client.closeall()
    return 0


if __name__ == "__main__":
    sys.exit(main())

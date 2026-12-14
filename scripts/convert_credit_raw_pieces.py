"""Move the stored B3 credit raw files from inline raw_csv to pieces (migration 102).

Captures stored before migration 102 hold their whole raw file in
b3_credit_capture.raw_csv. New captures store it once per trade-date piece
(b3_credit_raw_piece) with an ordered manifest (b3_credit_capture_piece), so a
session repeated across daily captures is stored once (#1364). This script does
the same for the old rows, one capture per transaction (#1427):

1. split raw_csv with the ingest's own split_by_trade_date;
2. upsert the pieces, then the manifest;
3. rebuild the file from the manifest in SQL;
4. only when the rebuilt file has the capture's payload_sha256 and the inline
   file's length, set raw_csv = NULL and raw_pieces = n.

Any check that fails rolls the capture back and leaves it inline; the run fails
at the end and names it. A run that stops midway is resumed by running it again:
converted captures are skipped. The default is a dry run that writes nothing.

An UPDATE frees nothing on disk, and the pieces are new rows, so the database
grows by the deduplicated pieces until --vacuum-full-only rewrites
b3_credit_capture under an ACCESS EXCLUSIVE lock.

    python scripts/convert_credit_raw_pieces.py               # dry run
    python scripts/convert_credit_raw_pieces.py --apply
    python scripts/convert_credit_raw_pieces.py --vacuum-full-only

Runs in GitHub Actions as `daily_ingest` mode=credit-raw-pieces (dry run) and
mode=credit-raw-pieces-apply; the rewrite is mode=credit-raw-vacuum-full.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.parsers.b3_credit import sha256_text, split_by_trade_date  # noqa: E402

logger = logging.getLogger("convert_credit_raw_pieces")

TABLE = "b3_credit_capture"
BATCH = 10

PENDING_SQL = (
    f"SELECT capture_id FROM {TABLE} WHERE raw_csv IS NOT NULL ORDER BY observed_at, capture_id"
)
COUNT_SQL = f"SELECT count(*) FROM {TABLE} WHERE raw_csv IS NOT NULL"
LOCK_SQL = (
    f"SELECT raw_csv, payload_sha256 FROM {TABLE} "
    "WHERE capture_id = %s AND raw_csv IS NOT NULL FOR UPDATE"
)
# DO UPDATE with a WHERE that is false for an identical piece: a piece already
# stored (same hash, so same bytes) is not written again.
PIECE_SQL = """
INSERT INTO b3_credit_raw_piece (piece_sha256, byte_length, body)
VALUES (%s, %s, %s)
ON CONFLICT ON CONSTRAINT uq_b3_credit_raw_piece DO UPDATE
    SET byte_length = EXCLUDED.byte_length
    WHERE b3_credit_raw_piece.byte_length IS DISTINCT FROM EXCLUDED.byte_length
"""
MANIFEST_SQL = """
INSERT INTO b3_credit_capture_piece (capture_id, ordinal, piece_sha256, trade_date)
VALUES (%s, %s, %s, %s)
ON CONFLICT ON CONSTRAINT uq_b3_credit_capture_piece DO UPDATE
    SET piece_sha256 = EXCLUDED.piece_sha256, trade_date = EXCLUDED.trade_date
"""
REBUILT_SQL = """
SELECT count(*),
       encode(sha256(convert_to(string_agg(p.body, '' ORDER BY m.ordinal), 'UTF8')), 'hex'),
       coalesce(sum(p.byte_length), 0)
FROM b3_credit_capture_piece m
JOIN b3_credit_raw_piece p USING (piece_sha256)
WHERE m.capture_id = %s
"""
CLEAR_SQL = f"""
UPDATE {TABLE} SET raw_csv = NULL, raw_pieces = %s
WHERE capture_id = %s AND raw_csv IS NOT NULL AND payload_sha256 = %s
"""


class ConversionRefused(Exception):
    """A capture whose rebuilt file would not equal its inline file."""


def plan(raw: str, payload_sha256: str) -> list[tuple]:
    """The (sha256, byte_length, body, trade_date) pieces of one inline file.

    Refuses a file whose own hash is not its payload_sha256: the stored text is
    then not the file the capture recorded, and pieces would not rebuild it.
    """
    if sha256_text(raw) != payload_sha256:
        raise ConversionRefused("inline raw_csv does not hash to payload_sha256")
    pieces = [(sha256_text(body), len(body.encode("utf-8")), body, day)
              for day, body in split_by_trade_date(raw)]
    if "".join(p[2] for p in pieces) != raw:
        raise ConversionRefused("pieces do not join back to the inline file")
    return pieces


def convert_one(cur, capture_id, apply: bool) -> Optional[list[tuple]]:
    """Convert one capture in the caller's transaction; its pieces, or None if gone."""
    cur.execute(LOCK_SQL, (capture_id,))
    row = cur.fetchone()
    if row is None:
        return None  # converted by an earlier or concurrent run
    raw, payload_sha256 = row
    pieces = plan(raw, payload_sha256)
    if not apply:
        return pieces
    for sha, length, body, _ in pieces:
        cur.execute(PIECE_SQL, (sha, length, body))
    for ordinal, (sha, _, _, day) in enumerate(pieces):
        cur.execute(MANIFEST_SQL, (capture_id, ordinal, sha, day))
    cur.execute(REBUILT_SQL, (capture_id,))
    count, rebuilt_sha, rebuilt_len = cur.fetchone()
    if count != len(pieces):
        raise ConversionRefused(f"manifest holds {count} pieces, expected {len(pieces)}")
    if rebuilt_sha != payload_sha256 or int(rebuilt_len) != len(raw.encode("utf-8")):
        raise ConversionRefused("the file rebuilt from the manifest differs from raw_csv")
    cur.execute(CLEAR_SQL, (len(pieces), capture_id, payload_sha256))
    if cur.rowcount != 1:
        raise ConversionRefused(f"cleared {cur.rowcount} rows, expected 1")
    return pieces


def convert(client, apply: bool, batch: int = BATCH) -> dict:
    """Every inline capture, in batches; counts of what was (or would be) done."""
    with client.cursor() as cur:
        cur.execute(PENDING_SQL)
        ids = [r[0] for r in cur.fetchall()]
    logger.info("%d captures hold an inline raw_csv", len(ids))
    done = pieces = inline_bytes = 0
    distinct: dict[str, int] = {}
    refused: dict[str, str] = {}
    for start in range(0, len(ids), batch):
        for capture_id in ids[start:start + batch]:
            with client.cursor() as cur:
                cur.execute("SET statement_timeout = '30min'")
                cur.execute("BEGIN")
                try:
                    result = convert_one(cur, capture_id, apply)
                    cur.execute("COMMIT" if apply else "ROLLBACK")
                except ConversionRefused as exc:
                    cur.execute("ROLLBACK")
                    refused[str(capture_id)] = str(exc)
                    logger.error("%s: left inline: %s", capture_id, exc)
                    continue
                except Exception:
                    cur.execute("ROLLBACK")
                    raise
            if result is not None:
                done += 1
                pieces += len(result)
                inline_bytes += sum(p[1] for p in result)
                distinct.update((p[0], p[1]) for p in result)
        with client.cursor() as cur:
            cur.execute(COUNT_SQL)
            left = cur.fetchone()[0]
            if apply:
                cur.execute("SET statement_timeout = 0")
                cur.execute(f"VACUUM {TABLE}")
        logger.info("%s %d captures: %.1f MB inline -> %d pieces, %.1f MB distinct; "
                    "%d captures still inline",
                    "converted" if apply else "would convert", done, inline_bytes / 2**20,
                    pieces, sum(distinct.values()) / 2**20, left)
    return {"converted": done, "pieces": pieces, "inline_bytes": inline_bytes,
            "distinct_bytes": sum(distinct.values()), "refused": refused}


def rewrite(client) -> None:
    """VACUUM FULL b3_credit_capture, logging its size before and after."""
    with client.cursor() as cur:
        cur.execute("SELECT pg_total_relation_size(%s::regclass)", (TABLE,))
        before = int(cur.fetchone()[0])
        cur.execute("SET statement_timeout = 0")
        cur.execute(f"VACUUM FULL {TABLE}")
        cur.execute("SELECT pg_total_relation_size(%s::regclass)", (TABLE,))
        after = int(cur.fetchone()[0])
    logger.info("%s: rewritten, %.1f MB -> %.1f MB (%.1f MB returned)",
                TABLE, before / 2**20, after / 2**20, (before - after) / 2**20)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="write; without it nothing is written")
    ap.add_argument("--batch", type=int, default=BATCH, help="captures per batch")
    ap.add_argument("--vacuum-full-only", action="store_true",
                    help=f"skip the conversion; VACUUM FULL {TABLE}")
    args = ap.parse_args(argv)
    if args.batch < 1:
        ap.error("--batch must be 1 or more")
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from src.store.pg_client import get_pg_client

    client = get_pg_client()
    try:
        if args.vacuum_full_only:
            rewrite(client)
            return 0
        result = convert(client, apply=args.apply, batch=args.batch)
    finally:
        client.closeall()
    if result["refused"]:
        raise SystemExit(f"{len(result['refused'])} captures left inline: {result['refused']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

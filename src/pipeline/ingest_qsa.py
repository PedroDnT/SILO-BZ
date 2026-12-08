"""Archive direct QSA corporate shareholder relationships for a watchlist."""

import argparse
import asyncio
import json
import logging
from datetime import date
from pathlib import Path

from src.fetchers.receita_qsa import SHARDS, download_shareholders
from src.parsers.pgfn import watchlist_roots
from src.parsers.receita_qsa import parse_shareholders
from src.pipeline.ingest_log import PartialIngestError, audited
from src.store.pg_client import get_pg_client, upsert_rows

LOGGER = logging.getLogger(__name__)


def collect(snapshot: date, shards: list[int], roots: set[str]) -> tuple[list[dict], int]:
    rows = []
    invalid = 0
    for shard in shards:
        with download_shareholders(snapshot, shard) as (path, source_url):
            records, counts = parse_shareholders(path, snapshot, source_url, roots)
        LOGGER.info(
            "QSA shard %d: %s", shard,
            json.dumps({**counts, "edges": len(records), "source_url": source_url}, sort_keys=True),
        )
        rows.extend(records)
        invalid += counts["invalid_scoped"]
    return rows, invalid


async def ingest(snapshot: date, shards: list[int], roots: set[str]) -> int:
    client = get_pg_client()

    async def work() -> int:
        rows, invalid = await asyncio.to_thread(collect, snapshot, shards, roots)
        written = await asyncio.to_thread(
            upsert_rows, client, "credit_entity_graph", rows, "source_url,source_member,row_sha256",
        )
        if invalid:
            raise PartialIngestError(f"QSA rejected {invalid} scoped corporate rows", rows=written)
        return written

    return await audited(
        client, "receita", "qsa", work, period_year=snapshot.year, period_month=snapshot.month,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, help="Receipt directory month in YYYY-MM format")
    parser.add_argument("--watchlist", required=True, type=Path, help="One corporate CNPJ or root per line")
    parser.add_argument("--shards", nargs="+", type=int, choices=SHARDS, default=SHARDS)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        snapshot = date.fromisoformat(f"{args.snapshot}-01")
        roots = watchlist_roots([line for line in args.watchlist.read_text(encoding="utf-8").splitlines() if line.strip()])
    except ValueError as exc:
        parser.error(str(exc))
    shards = sorted(set(args.shards))
    logging.basicConfig(level=logging.INFO)
    if args.dry_run:
        rows, invalid = collect(snapshot, shards, roots)
        print(json.dumps({"edges": len(rows), "invalid_scoped": invalid, "shards": shards}))
        if invalid:
            raise SystemExit(1)
    else:
        asyncio.run(ingest(snapshot, shards, roots))


if __name__ == "__main__":
    main()

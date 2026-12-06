"""Ingest one complete official PGFN quarterly release for exact corporate roots.

A watchlist is a UTF-8 file with one CNPJ or eight-digit root per nonblank line.
Dry-run checks the full release and prints scope counts without connecting to Postgres.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path

from src.fetchers.pgfn import ARCHIVE_NAMES, download_archive
from src.parsers.pgfn import parse_archive, watchlist_roots
from src.pipeline.ingest_log import PartialIngestError, audited
from src.store.pg_client import execute_upsert, get_pg_client, transaction

LOGGER = logging.getLogger(__name__)
TABLE = "pgfn_group_arrears"
EDITION_TABLE = "pgfn_archive_editions"
EDITION_CONFLICT = "system,release_year,release_quarter,archive_sha256"
CONFLICT = f"cnpj_root,{EDITION_CONFLICT}"


def collect(year: int, quarter: int, system: str, roots: set[str]) -> tuple[list[dict], dict]:
    with download_archive(year, quarter, system) as (path, url, sha256):
        records, counts = parse_archive(
            path, roots, system=system, year=year, quarter=quarter, url=url, sha256=sha256,
        )
    summary = {
        **counts, "scoped_roots": len(roots), "complete_roots": len(records),
        "source_url": url, "archive_sha256": sha256,
    }
    LOGGER.info("PGFN %s %sQ%s: %s", system, year, quarter, json.dumps(summary, sort_keys=True))
    return records, summary


def _store_release(
    client, year: int, quarter: int, system: str, roots: set[str], records: list[dict], summary: dict,
) -> int:
    edition = {
        "system": system, "release_year": year, "release_quarter": quarter,
        "archive_sha256": summary["archive_sha256"], "source_url": summary["source_url"],
        "source_rows": summary["source_rows"],
    }
    # A fully scanned edition supersedes older bytes even if no root is publishable.
    with transaction(client) as cur:
        execute_upsert(cur, EDITION_TABLE, [edition], EDITION_CONFLICT)
        withheld = sorted(roots - {record["cnpj_root"] for record in records})
        if withheld:
            # Preserve evidence from older parsers while withdrawing its completeness claim.
            cur.execute(
                """
                UPDATE public.pgfn_group_arrears
                SET is_complete = FALSE
                WHERE system = %s AND release_year = %s AND release_quarter = %s AND archive_sha256 = %s
                  AND cnpj_root = ANY(%s) AND is_complete
                """,
                (system, year, quarter, edition["archive_sha256"], withheld),
            )
        return execute_upsert(cur, TABLE, [record | {"is_complete": True} for record in records], CONFLICT)


async def ingest(client, year: int, quarter: int, system: str, roots: set[str]) -> int:
    async def work() -> int:
        scoped_roots = watchlist_roots(sorted(roots))
        records, summary = await asyncio.to_thread(collect, year, quarter, system, scoped_roots)
        written = await asyncio.to_thread(_store_release, client, year, quarter, system, scoped_roots, records, summary)
        if summary["incomplete_roots"]:
            raise PartialIngestError(
                f"PGFN {system}: {summary['incomplete_roots']} scoped roots withheld "
                f"({summary.get('invalid_scoped', 0)} invalid, {summary.get('conflicting_scoped', 0)} conflicts)",
                rows=written,
            )
        return written

    return await audited(client, "pgfn", system, work, period_year=year, period_month=quarter * 3)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", required=True, type=int)
    parser.add_argument("--quarter", required=True, type=int, choices=range(1, 5))
    parser.add_argument("--system", required=True, choices=sorted(ARCHIVE_NAMES))
    parser.add_argument("--watchlist", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    roots = watchlist_roots([line for line in args.watchlist.read_text().splitlines() if line.strip()])
    if args.dry_run:
        _, summary = collect(args.year, args.quarter, args.system, roots)
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
        if summary["incomplete_roots"]:
            raise SystemExit(1)
    else:
        asyncio.run(ingest(get_pg_client(), args.year, args.quarter, args.system, roots))


if __name__ == "__main__":
    main()

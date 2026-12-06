"""Collect exact CVM certificate party edges or output an exact PGFN root watchlist."""

from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import date

from src.fetchers.cvm_config import DatasetConfig, FetcherConfig
from src.fetchers.cvm_fetcher import CVMFetcher
from src.parsers.credit_entities import party_edges
from src.pipeline.ingest_log import audited
from src.store.pg_client import get_pg_client, upsert_rows

LOGGER = logging.getLogger(__name__)
TABLE = "credit_entity_graph"
CONFLICT = "source_url,source_member,row_sha256"


async def collect(instrument_type: str, as_of: date) -> list[dict]:
    doc_type = f"{instrument_type}_cedente_devedor"
    year = as_of.year
    cfg = DatasetConfig.get_dataset_config("securit", doc_type)
    url = cfg["url_pattern"].format(base_url=FetcherConfig.CVM_BASE_URL, year=year)
    member = cfg["csv_name_pattern"].format(year=year)
    raw = await CVMFetcher().fetch("securit", doc_type, year)
    edges, invalid = party_edges(
        raw, instrument_type=instrument_type, as_of=as_of, source_url=url, source_member=member,
    )
    LOGGER.info("%s: %d exact corporate edges, %d rejected rows", member, len(edges), invalid)
    if not edges:
        raise ValueError(f"{member}: no exact corporate party edges by {as_of.isoformat()}")
    return edges


async def ingest(client, instrument_type: str, as_of: date) -> int:
    async def work() -> int:
        return await asyncio.to_thread(upsert_rows, client, TABLE, await collect(instrument_type, as_of), CONFLICT)

    return await audited(client, "credit_entity", instrument_type, work, period_year=as_of.year)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset", required=True, choices=("cri", "cra", "ots"))
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--watchlist", action="store_true", help="Print debtor roots without writing to Postgres")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if args.watchlist:
        edges = asyncio.run(collect(args.asset, args.as_of))
        for root in sorted({edge["cnpj_root"] for edge in edges if edge["edge_type"] == "underlying_debtor"}):
            print(root)
    else:
        asyncio.run(ingest(get_pg_client(), args.asset, args.as_of))


if __name__ == "__main__":
    main()

"""Load exact DJEN-discovered cases for authorized noncommercial research."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

from src.fetchers.datajud import DataJudClient
from src.parsers.legal import process_court, process_number
from src.pipeline.ingest_log import Outcome, audited
from src.store.pg_client import get_pg_client, upsert_rows

LOGGER = logging.getLogger(__name__)


def sync(pg, processes: list[str], api_key: str, *, authorized: bool) -> Outcome:
    client = DataJudClient(api_key, research_authorized=authorized)
    try:
        with pg.cursor() as cursor:
            cursor.execute(
                """
                SELECT numero_processo FROM public.legal_djen_notice WHERE numero_processo = ANY(%s)
                UNION
                SELECT numero_processo FROM public.rj_case
                WHERE source = 'djen' AND numero_processo = ANY(%s)
                """,
                (processes, processes),
            )
            found = {row[0] for row in cursor.fetchall()}
        if found != set(processes):
            raise ValueError("each requested process needs an exact DJEN discovery record")
        rows = []
        invalid = 0
        for process in processes:
            parsed, dropped = client.process(process)
            rows.extend(parsed)
            invalid += dropped
    finally:
        client.close()
    count = upsert_rows(pg, "legal_process_enriched", rows, conflict_columns="tribunal,datajud_id")
    note = f"queried_processes={len(processes)} rows={count} invalid_rows={invalid}"
    LOGGER.info("DataJud %s", note)
    return Outcome(count, error=note)


async def run(processes: list[str], api_key: str, *, authorized: bool) -> int:
    pg = get_pg_client()
    return await audited(
        pg, "rj", "datajud:authorized_research",
        lambda: asyncio.to_thread(sync, pg, processes, api_key, authorized=authorized),
        upsert=upsert_rows,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--process", action="append", required=True)
    args = parser.parse_args()
    if os.getenv("CNJ_DATAJUD_RESEARCH_AUTHORIZED") != "1":
        parser.error("set CNJ_DATAJUD_RESEARCH_AUTHORIZED only for authorized noncommercial use")
    try:
        processes = sorted({process_number(value) for value in args.process})
        for process in processes:
            process_court(process)
    except ValueError as exc:
        parser.error(str(exc))
    if len(processes) > 25:
        parser.error("submit at most 25 already-discovered cases")
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run(processes, os.getenv("CNJ_DATAJUD_API_KEY", ""), authorized=True))


if __name__ == "__main__":
    main()

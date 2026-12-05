"""Read DJEN for exact watched cases and corporate identifier mentions."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from lxml import html

from src.fetchers.rj.djen import DjenClient, DjenError, certidao_url
from src.parsers.legal import (
    PRIORITY_COURTS,
    corporate_id,
    formatted_cnpj,
    process_court,
    process_number,
)
from src.parsers.validation import validate_date
from src.pipeline.ingest_log import Outcome, audited
from src.store.pg_client import get_pg_client, upsert_rows

LOGGER = logging.getLogger(__name__)
_METADATA_FIELDS = {
    "numero_processo", "siglaTribunal", "codigoClasse", "nomeClasse",
    "data_disponibilizacao", "hash", "link", "tipoComunicacao", "tipoDocumento",
}
# Source: the CNJ TPU class table. A class identifies a proceeding type.
_STRESS_CLASSES = {81, 108, 128, 129, 159, 990, 1116, 1117, 12084, 12134, 12154}


def notice_row(raw: dict, court: str, day: date, *, cnpj: str | None, process: str | None) -> dict | None:
    """Return an exact matched notice, using only published metadata as raw."""
    number = process_number(raw.get("numero_processo"))
    source_court = raw.get("siglaTribunal")
    filed = raw.get("data_disponibilizacao")
    source_hash = raw.get("hash")
    class_value = raw.get("codigoClasse")
    class_name = raw.get("nomeClasse")
    if (
        source_court != court
        or not isinstance(filed, str)
        or not validate_date(filed)
        or date.fromisoformat(filed) != day
        or not isinstance(source_hash, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]+", source_hash)
        or not re.fullmatch(r"[1-9][0-9]*", str(class_value))
        or not isinstance(class_name, str)
        or not class_name.strip()
    ):
        raise ValueError("invalid DJEN notice metadata")
    class_code = int(class_value)
    if process is not None and number != process:
        return None
    if cnpj is not None:
        if class_code not in _STRESS_CLASSES:
            return None
        body = raw.get("texto")
        if not isinstance(body, str):
            raise ValueError("DJEN notice missing text for CNPJ verification")
        # Parse for the exact corporate identifier and discard the text. No
        # party role is inferred from a corporate identifier in the notice.
        printed = html.fragment_fromstring(body, create_parent=True).text_content()
        literal = f"(?:{cnpj}|{re.escape(formatted_cnpj(cnpj))})"
        if not re.search(r"(?<![0-9])" + literal + r"(?![0-9])", printed):
            return None
    return {
        "communication_hash": source_hash,
        "numero_processo": number,
        "tribunal": source_court,
        "data_disponibilizacao": filed,
        "class_code": class_code,
        "class_name": class_name,
        "matched_cnpj": cnpj,
        "source_url": certidao_url(source_hash),
        "raw": {key: raw[key] for key in _METADATA_FIELDS if key in raw},
    }


def collect(client: DjenClient, start: date, end: date, cnpjs: list[str], processes: list[str]) -> tuple[list[dict], int]:
    rows: dict[tuple[str, str | None], dict] = {}
    invalid = 0

    def add(court: str, day: date, *, cnpj: str | None = None, process: str | None = None,
            text: str | None = None) -> None:
        nonlocal invalid
        for raw in client.raw_day(court, day, text=text, process=process):
            try:
                row = notice_row(raw, court, day, cnpj=cnpj, process=process)
            except (ValueError, TypeError, AttributeError):
                invalid += 1
                continue
            if row is not None:
                key = (row["communication_hash"], row["matched_cnpj"])
                if rows.setdefault(key, row) != row:
                    raise DjenError("conflicting metadata for one watched DJEN communication")

    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        for number in processes:
            add(process_court(number), day, process=number)
        for court in PRIORITY_COURTS:
            for cnpj in cnpjs:
                for literal in (cnpj, formatted_cnpj(cnpj)):
                    add(court, day, cnpj=cnpj, text=literal)
    return list(rows.values()), invalid


def sync(pg, start: date, end: date, cnpjs: list[str], processes: list[str]) -> Outcome:
    client = DjenClient()
    try:
        rows, invalid = collect(client, start, end, cnpjs, processes)
    finally:
        client.close()
    count = upsert_rows(pg, "legal_djen_notice", rows, conflict_columns="communication_hash,matched_cnpj")
    note = f"matched_rows={count} invalid_rows={invalid}"
    LOGGER.info("DJEN watchlist %s", note)
    return Outcome(count, error=note)


async def run(start: date, end: date, cnpjs: list[str], processes: list[str]) -> int:
    pg = get_pg_client()
    return await audited(
        pg, "rj", "djen:watchlist",
        lambda: asyncio.to_thread(sync, pg, start, end, cnpjs, processes),
        period_year=start.year, period_month=start.month, upsert=upsert_rows,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--cnpjs", default=os.getenv("DJEN_WATCHLIST_CNPJS", ""))
    parser.add_argument("--processes", default=os.getenv("DJEN_WATCHLIST_PROCESSES", ""))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        cnpjs = sorted({corporate_id(c) for c in args.cnpjs.split(",") if c.strip()})
        processes = sorted({process_number(p) for p in args.processes.split(",") if p.strip()})
        for process in processes:
            process_court(process)
    except ValueError as exc:
        parser.error(str(exc))
    if not cnpjs and not processes:
        parser.error("configure at least one watched CNPJ or process")
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    end = args.end or today - timedelta(days=1)
    start = args.start or end - timedelta(days=2)
    days = (end - start).days + 1
    if not 1 <= days <= 30 or days * (len(processes) + 2 * len(PRIORITY_COURTS) * len(cnpjs)) > 500:
        parser.error("use a 1..30 day window with at most 500 initial watchlist requests")
    asyncio.run(run(start, end, cnpjs, processes))


if __name__ == "__main__":
    main()

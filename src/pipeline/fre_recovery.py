"""Land independently verified FRE sections for holes in the annual export.

The CSV transaction already committed. Require evidence for the entire set
of missing editions before committing any native sections. Never delete or
relabel the older CSV rows. The original slice owns the audit in both cases.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from src.fetchers.fre_native import fetch_submission
from src.parsers.fre_native import SUPPORTED, archive_rows, extract_section, successors
from src.store.pg_client import execute_upsert, transaction

logger = logging.getLogger(__name__)
TABLE = "cvm_fre_native_section"
CONFLICT = "doc_type,cnpj_companhia,id_documento,versao,xml_sha256,archive_sha256"


def _plan(archive, doc_type, year, raw_rows, missing, today):
    if (doc_type not in SUPPORTED or not raw_rows or not missing
            or any(ref.year != year for _, _, _, ref in missing)):
        raise ValueError("expected a supported, nonempty FRE member with missing documents")
    member = f"fre_cia_aberta_{doc_type.removeprefix('fre_')}_{year}.csv"
    if list(archive_rows(archive, member)) != raw_rows:
        raise ValueError("FRE archive changed during reconciliation")
    targets = successors(archive, missing, today)
    if len(targets) > 32:
        raise ValueError("FRE gap exceeds the single-slice verification budget")
    return targets, hashlib.sha256(archive).hexdigest()


def _save(conn, records):
    with transaction(conn) as cur:
        n = execute_upsert(cur, TABLE, records, CONFLICT)
        if n != len(records):
            raise ValueError("incomplete FRE native section write")
    return n


async def recover(service, conn, doc_type, year, raw_rows, missing):
    archive = await service.fre_archive(year)
    targets, source_hash = await asyncio.to_thread(
        _plan, archive, doc_type, year, raw_rows, missing,
        datetime.now(ZoneInfo("America/Sao_Paulo")).date(),
    )
    records = []
    async with httpx.AsyncClient(timeout=60) as client:
        for key, (code, published) in sorted(targets.items()):
            cnpj, document, version, reference = key
            body = await fetch_submission(client, document)
            rows, digest = await asyncio.to_thread(extract_section, body, doc_type, key, code)
            records.append({
                "doc_type": doc_type, "cnpj_companhia": cnpj, "cd_cvm": code,
                "data_referencia": reference, "id_documento": document, "versao": version,
                "dt_receb": published, "xml_sha256": digest, "archive_sha256": source_hash,
                "section_rows": rows,
            })
    n = await asyncio.to_thread(_save, conn, records)
    logger.info("%s %s: verified %d missing editions with %d native sections (%d rows), document ids %s",
                doc_type, year, len(missing), n, sum(len(r["section_rows"]) for r in records),
                [r["id_documento"] for r in records])
    return n

"""Capture a bounded set of registered filings in a local, immutable evidence bundle."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import psycopg2

from src.fetchers.fnet_fetcher import (
    DEFAULT_BASE_URL,
    FnetFetcher,
    FnetFetchError,
    parse_documents,
)
from src.parsers.filing_page_evidence import has_pdf_envelope
from src.store.pg_client import get_pg_client

MAX_DOCS = 50
MAX_BODY_BYTES = 32 * 1024 * 1024
_REGISTER_SQL = """
SELECT d.fnet_id, d.delivered_at, d.versao, d.status, d.raw, d.fetched_at, d.tipo_documento,
       ARRAY(SELECT f.filter_value FROM public.fnet_document_filter f
             WHERE f.fnet_id = d.fnet_id AND f.filter_name = 'cnpjFundo'
             ORDER BY f.filter_value) AS cnpj_filters
FROM public.fnet_document d WHERE d.fnet_id = ANY(%s)
"""


def parse_ids(value: str) -> list[int]:
    tokens = [v.strip() for v in value.split(",")]
    if not 1 <= len(tokens) <= MAX_DOCS:
        raise argparse.ArgumentTypeError(f"Supply between 1 and {MAX_DOCS} distinct FNET ids")
    if any(not re.fullmatch(r"[1-9][0-9]{0,18}", token) for token in tokens):
        raise argparse.ArgumentTypeError("Each FNET id must be a positive integer")
    ids = [int(token) for token in tokens]
    if max(ids) > 2**63 - 1 or len(set(ids)) != len(ids):
        raise argparse.ArgumentTypeError("FNET ids must be distinct positive bigint values")
    return ids


def read_register(ids: list[int]) -> dict:
    db = get_pg_client()
    try:
        with db.cursor() as cur:
            cur.execute(_REGISTER_SQL, (ids,))
            return {
                doc_id: {
                    "delivered_at": delivered.replace(tzinfo=ZoneInfo("America/Sao_Paulo")).isoformat(),
                    "versao": version,
                    "status": status,
                    "raw": raw,
                    "fetched_at": fetched.isoformat(),
                    "cnpj_filters": filters, "tipo_documento": document_type,
                }
                for doc_id, delivered, version, status, raw, fetched, document_type, filters in cur.fetchall()
            }
    finally:
        db.closeall()


class BoundedDownload:
    """Supply FnetFetcher.download with a size-limited GET, preserving its retry logic."""

    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def get(self, url: str, **kwargs) -> httpx.Response:
        # An identity response can be bounded before any decompressor allocates memory.
        kwargs["headers"] = {**kwargs["headers"], "Accept-Encoding": "identity"}
        async with self.client.stream("GET", url, **kwargs) as response:
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise FnetFetchError("Unexpected content encoding for identity download")
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                if len(body) + len(chunk) > MAX_BODY_BYTES:
                    raise FnetFetchError(f"Download exceeds {MAX_BODY_BYTES} bytes")
                body.extend(chunk)
            return httpx.Response(response.status_code, headers=response.headers, content=bytes(body))


def store_content(directory: Path, data: bytes, suffix: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()
    target = directory / (digest + suffix)
    with tempfile.NamedTemporaryFile(dir=directory) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, target)
        except FileExistsError:
            with target.open("rb") as existing:
                if hashlib.file_digest(existing, "sha256").hexdigest() != digest:
                    raise OSError(f"Content-addressed artifact failed verification: {target}")
    return target


def write_manifest(output: Path, documents: list[dict], discovery: dict | None = None) -> tuple[Path, bool]:
    complete = all(doc["status"] == "captured" for doc in documents)
    manifest = {"version": 1, "documents": documents}
    if discovery is not None:
        complete = complete and discovery["status"] == "ok"
        manifest["discovery"] = discovery
    manifest["complete"] = complete
    encoded = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    return store_content(output, encoded, ".json"), complete


async def capture(
    ids: list[int], output: Path, register: dict, fetcher: FnetFetcher, discovery: dict | None = None,
) -> tuple[Path, bool]:
    documents = []
    async with fetcher.client() as client:
        bounded = BoundedDownload(client)
        for doc_id in ids:
            row = register.get(doc_id)
            doc = {
                "fnet_id": doc_id,
                "source_url": f"{DEFAULT_BASE_URL}/exibirDocumento?id={doc_id}",
                "download_url": f"{DEFAULT_BASE_URL}/downloadDocumento?id={doc_id}",
                "register": row,
                "delivered_at": row["delivered_at"] if row else None,
            }
            if row is None:
                doc["status"] = "absent_from_selection" if discovery is not None else "absent_from_register"
            else:
                try:
                    data, mime, filename = await fetcher.download(bounded, doc_id)
                    doc.update(content_type=mime, filename=filename, byte_length=len(data))
                    if not data[:1024].lstrip().startswith(b"%PDF-"):
                        doc["status"] = "unsupported_format"
                    elif not has_pdf_envelope(data):
                        doc["status"] = "incomplete_pdf"
                    else:
                        path = store_content(output / "bodies", data, ".pdf")
                        doc.update(status="captured", sha256=path.stem, pdf_path=str(path.relative_to(output)))
                    if doc["status"] != "captured":
                        unsupported = store_content(output / "rejected-bodies", data, ".bin")
                        doc.update(sha256=unsupported.stem, body_path=str(unsupported.relative_to(output)))
                except (FnetFetchError, httpx.HTTPError) as exc:
                    doc.update(status="download_error", error=str(exc))
                except OSError as exc:
                    doc.update(status="archive_error", error=str(exc))
            doc["observed_at"] = datetime.now(UTC).isoformat()
            documents.append(doc)

    return write_manifest(output, documents, discovery)


async def capture_day(
    day: date, document_type: str, ids: list[int] | None, after_id: int, limit: int, output: Path, fetcher: FnetFetcher,
) -> tuple[Path, bool]:
    """Enumerate the full public delivery day before taking a bounded page in ID order."""
    if ids is not None and any(v <= after_id for v in ids):
        raise ValueError("explicit FNET IDs must be above the cursor")
    discovery = {
        "source": f"{DEFAULT_BASE_URL}/pesquisarGerenciadorDocumentosDados",
        "delivery_day": day.isoformat(), "document_type": document_type,
        "after_id": after_id, "limit": limit, "requested_ids": ids,
    }
    try:
        raw = await fetcher.search(day=day)
    except (FnetFetchError, httpx.HTTPError) as exc:
        discovery.update(status="register_error", error=str(exc), observed_at=datetime.now(UTC).isoformat())
        return write_manifest(output, [], discovery)
    observed = datetime.now(UTC).isoformat()
    rows, dropped = parse_documents(raw)
    frequencies = Counter(row["fnet_id"] for row in rows)
    duplicates = [row["raw"] for row in rows if frequencies[row["fnet_id"]] > 1]
    if duplicates:
        discovery["duplicate_register_rows"] = duplicates
    register = {}
    for row in rows:
        if frequencies[row["fnet_id"]] > 1:
            dropped += 1
            continue
        if row["delivered_at"].date() != day:
            dropped += 1
            continue
        if row["tipo_documento"] == document_type:
            register[row["fnet_id"]] = {
                "delivered_at": row["delivered_at"].replace(tzinfo=ZoneInfo("America/Sao_Paulo")).isoformat(),
                "versao": row["versao"], "status": row["status"], "raw": row["raw"],
                "fetched_at": observed, "cnpj_filters": [], "tipo_documento": row["tipo_documento"],
            }
    eligible = sorted(register)
    candidates = [v for v in (eligible if ids is None else sorted(ids)) if v > after_id]
    batch = candidates[:limit]
    remaining = len(candidates) - len(batch)
    discovery.update(
        status="invalid_register_rows" if dropped else "ok", observed_at=observed,
        register_rows=len(raw), rejected_register_rows=dropped, eligible_count=len(eligible),
        eligible_ids_sha256=hashlib.sha256(json.dumps(eligible).encode()).hexdigest(),
        remaining=remaining, next_after_id=batch[-1] if remaining else None,
    )
    return await capture(batch, output, register, fetcher, discovery)


def capture_registered_ids(ids: list[int], output: Path, fetcher: FnetFetcher) -> tuple[Path, bool]:
    try:
        register = read_register(ids)
    except (psycopg2.Error, OSError) as exc:
        # Source connectivity errors can contain sensitive connection details.
        observed = datetime.now(UTC).isoformat()
        failures = [
            {"fnet_id": doc_id, "status": "register_error", "error": type(exc).__name__, "observed_at": observed}
            for doc_id in ids
        ]
        return write_manifest(output, failures)
    return asyncio.run(capture(ids, output, register, fetcher))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", type=parse_ids, help="Exact FNET ids to capture (up to 50)")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--public-day", type=date.fromisoformat, help="Use the public delivery register for YYYY-MM-DD")
    parser.add_argument("--document-type", help="Exact public-day document type (default: Relatório Gerencial)")
    parser.add_argument("--after-id", type=int, help="Continue after this FNET id in the public-day selection")
    parser.add_argument("--limit", type=int, help="Maximum public-day documents in this batch (1..50)")
    args = parser.parse_args()
    if args.public_day is None and (
        args.ids is None or any(arg is not None for arg in (args.after_id, args.document_type, args.limit))
    ):
        parser.error("Supply --public-day for day discovery, or --ids alone for database lookup")
    if args.limit is not None and not 1 <= args.limit <= MAX_DOCS:
        parser.error(f"--limit must be between 1 and {MAX_DOCS}")
    if args.after_id is not None and args.ids and min(args.ids) <= args.after_id:
        parser.error("explicit FNET IDs must be above the cursor")
    if args.after_id is not None and args.after_id < 0:
        parser.error("--after-id must be nonnegative")
    fetcher = FnetFetcher(base_url=DEFAULT_BASE_URL)
    if args.public_day is None:
        path, complete = capture_registered_ids(args.ids, args.output, fetcher)
    else:
        path, complete = asyncio.run(capture_day(
            args.public_day, args.document_type or "Relatório Gerencial", args.ids,
            args.after_id or 0, args.limit or MAX_DOCS, args.output, fetcher,
        ))
    print(path)
    if not complete:
        print("Incomplete document capture. Inspect discovery and per-document statuses in the manifest.", file=sys.stderr)
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())

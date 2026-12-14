"""Capture one shared daily docket for the prospective CRI comparison, without a model or database."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from src.fetchers.fnet_fetcher import (
    DEFAULT_BASE_URL,
    PAGE_SIZE,
    FnetFetcher,
    FnetFetchError,
    parse_documents,
)
from src.parsers import filing_page_evidence as pdf
from src.parsers.cri_registry_evidence import _valid_isin
from src.pipeline.capture_filing_evidence import MAX_DOCS, capture, store_content

ZONE = ZoneInfo("America/Sao_Paulo")
EXCLUDED = ("Informes Periódicos", "Informe Mensal de CRI")
ISIN = re.compile(r"(?<!\w)BR[0-9A-Z]{9}\d(?!\w)")
REGISTER = f"{DEFAULT_BASE_URL}/pesquisarGerenciadorDocumentosDados"


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode()


def now():
    return datetime.now(UTC).isoformat()


def identifiers(label):
    """The official certificate register names its subject. Only use a unique literal ISIN in that label."""
    matches = list(ISIN.finditer(label or ""))
    if not matches:
        return [], "not_reported"
    if any(not _valid_isin(m[0]) for m in matches):
        return [], "invalid_isin"
    if len({m[0] for m in matches}) != 1:
        return [], "ambiguous_label"
    return [{"scheme": "ISIN", "value": m[0], "field": "descricaoFundo", "raw_value": label,
             "start": m.start(), "end": m.end()} for m in matches], "exact_registered_label"


def native_pages(data):
    # One look-ahead page distinguishes a full final chunk from a continuation.
    # The existing decoder enforces time and byte ceilings on every subprocess.
    batch = 50
    pages = []
    size = 0
    while True:
        first = len(pages) + 1
        chunk = pdf._native_text(data, first_page=first, last_page=first + batch).split("\f")
        if chunk.pop() != "" or not 1 <= len(chunk) <= batch + 1:
            raise ValueError("incomplete physical PDF page window")
        accepted = chunk[:batch]
        pages.extend(accepted)
        size += sum(len(page.encode()) for page in accepted)
        if size > 64 * 1024 * 1024 or len(pages) > 5000:
            raise ValueError("complete document exceeds the bounded shadow text archive")
        if len(chunk) <= batch:
            return pages


def pages_receipt(body, digest, root):
    version = pdf.extractor_version() + "/shadow-window-1"
    directory = root / "text-cache" / version.replace("/", "_")
    directory.mkdir(parents=True, exist_ok=True)
    alias = directory / (digest + ".json")
    if not alias.exists():
        data = body.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest or len(data) > pdf.MAX_PDF_BYTES or not pdf.has_pdf_envelope(data):
            raise ValueError("PDF digest, envelope or size failed validation")
        pages = native_pages(data)
        content = store_content(directory, encoded({"pdf_sha256": digest, "version": version, "pages": pages}), ".json")
        try:
            os.link(content, alias)
        except FileExistsError:
            if alias.read_bytes() != content.read_bytes():
                raise ValueError("conflicting text for the same PDF and extractor") from None
    with body.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("archived PDF digest mismatch")
    packet = alias.read_bytes()
    key = hashlib.sha256(packet).hexdigest()
    content = directory / (key + ".json")
    if not content.is_file() or content.read_bytes() != packet:
        raise ValueError("cached page receipt digest mismatch")
    result = json.loads(packet)
    if result["pdf_sha256"] != digest or result["version"] != version:
        raise ValueError("cached text source mismatch")
    return result["pages"], content


def observation(row, document, root, capture_dir):
    raw = row["raw"]
    label = raw.get("descricaoFundo")
    evidence, resolution = identifiers(label)
    publication = raw.get("dataEntrega")
    precision = "minute_or_second" if isinstance(publication, str) and ":" in publication else "day"
    obs = {
        "id": row["fnet_id"], "published_at": document["delivered_at"] if precision != "day" else None,
        "publication_date": row["delivered_at"].date().isoformat(), "publication_precision": precision,
        "observed_at": document["observed_at"], "source_url": document["source_url"], "sha256": document.get("sha256"),
        "category": row["categoria"], "type": row["tipo_documento"], "species": row["especie"],
        "title": raw.get("assuntos"), "fund_name": label, "version": row["versao"], "source_status": row["status"],
        "certificate_ids": sorted({e["value"] for e in evidence}), "identifier_evidence": evidence,
        "identifier_status": resolution, "metadata": raw, "pages": [], "blank_pages": [],
        "status": document["status"], "capture_status": document["status"],
    }
    if "error" in document:
        obs["error"] = document["error"]
    if document["status"] != "captured":
        if "body_path" in document:
            obs["body_path"] = str((capture_dir / document["body_path"]).relative_to(root))
        return obs
    source = capture_dir / document["pdf_path"]
    obs["body_path"] = str(source.relative_to(root))
    try:
        pages, receipt = pages_receipt(source, document["sha256"], root)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        obs.update(status="parse_error", error=str(exc))
        return obs
    obs.update(status="ok" if any(p.strip() for p in pages) else "no_native_text", pages=pages,
               blank_pages=[i for i, page in enumerate(pages, 1) if not page.strip()],
               text_receipt=str(receipt.relative_to(root)), text_receipt_sha256=receipt.stem)
    return obs


def previous_captures(root, day_dir):
    """Index complete immutable observations for this delivery day, newest verified body first."""
    manifests = set()
    for day_receipt in day_dir.glob("*.json"):
        data = day_receipt.read_bytes()
        if hashlib.sha256(data).hexdigest() != day_receipt.stem:
            raise ValueError("prior daily receipt digest mismatch")
        manifests.update(json.loads(data)["capture_manifests"])
    index = {}
    for filename in sorted(manifests):
        path = root / filename
        if path.parent != root / "capture":
            raise ValueError("prior capture manifest is outside the capture store")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != path.stem:
            raise ValueError("prior capture manifest digest mismatch")
        for doc in json.loads(data)["documents"]:
            if doc["status"] not in ("captured", "unsupported_format"):
                continue
            key = doc["fnet_id"], hashlib.sha256(encoded(doc["register"]["raw"])).hexdigest()
            if key not in index or doc["observed_at"] > index[key][0]["observed_at"]:
                index[key] = doc, filename
    return index


async def collect(day: date, root: Path, fetcher=None, *, after_id=0, limit=None, refresh_bodies=False):
    """Archive a fresh observation. A bounded cursor page can succeed without covering the whole day."""
    root = Path(root)
    fetcher = fetcher or FnetFetcher(base_url=DEFAULT_BASE_URL)
    if after_id < 0 or limit is not None and limit < 1:
        raise ValueError("use a nonnegative cursor and positive limit")
    directory = root / day.isoformat()
    starts = now()
    window = day.strftime("%d/%m/%Y")
    audit = {
        "format": "cri-shadow-day/1", "day": day.isoformat(), "zone": ZONE.key, "started_at": starts,
        "query": {"url": REGISTER, "params": {"dataInicial": window, "dataFinal": window, "tipoFundo": 5,
                   "paginaCertificados": "true", "o[0][dataEntrega]": "asc", "l": PAGE_SIZE}},
        "excluded_category_type": list(EXCLUDED), "after_id": after_id, "limit": limit,
        "capture_manifests": [], "register_count": None, "eligible_count": None,
        "pagination": "FnetFetcher.search reconciles stable sorted page walks against recordsTotal",
    }
    observations = []
    try:
        raw = await fetcher.search(day=day, certificados=True, tipo_fundo=5)
    except (FnetFetchError, httpx.HTTPError, ValueError) as exc:
        audit.update(status="register_error", error=str(exc), remaining=None)
    else:
        observed = now()
        register_file = store_content(directory / "registers", encoded({
            "query": audit["query"], "observed_at": observed, "rows": raw,
        }), ".json")
        rows, rejected = parse_documents(raw)
        in_day = [r for r in rows if r["delivered_at"].date() == day]
        rejected += len(rows) - len(in_day)
        excluded = [r["fnet_id"] for r in in_day if (r["categoria"], r["tipo_documento"]) == EXCLUDED]
        excluded_ids = set(excluded)
        keyed = {r["fnet_id"]: r for r in in_day}
        duplicate_keys = len(in_day) - len(keyed)
        eligible = sorted(keyed.keys() - excluded_ids)
        eligible_after = [i for i in eligible if i > after_id]
        chosen = eligible_after[:limit]
        remaining = len(eligible_after) - len(chosen)
        audit.update(
            register_count=len(raw), register_rejected=rejected, duplicate_ids=duplicate_keys,
            register_path=str(register_file.relative_to(directory)), register_sha256=register_file.stem,
            register_observed_at=observed, excluded_ids=sorted(excluded), eligible_count=len(eligible),
            eligible_ids_sha256=hashlib.sha256(encoded(eligible)).hexdigest(), selected_ids=chosen,
            remaining=remaining, next_after_id=chosen[-1] if remaining and chosen else None,
        )
        cache = {} if refresh_bodies else previous_captures(root, directory)
        needed = []
        sources = {}
        manifests = set()
        for fid in chosen:
            entry = cache.get((fid, hashlib.sha256(encoded(keyed[fid]["raw"])).hexdigest()))
            if entry is None:
                needed.append(fid)
            else:
                doc, filename = entry
                artifact = root / "capture" / (doc.get("pdf_path") or doc["body_path"])
                if artifact.is_file():
                    with artifact.open("rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != doc["sha256"]:
                            raise ValueError("prior captured bytes failed digest verification")
                    sources[fid] = doc
                    manifests.add(filename)
                else:
                    needed.append(fid)
        audit.update(reused_document_ids=sorted(sources), download_ids=needed, refresh_bodies=refresh_bodies)
        for start in range(0, len(needed), MAX_DOCS):
            ids = needed[start:start + MAX_DOCS]
            records = {fid: {"raw": keyed[fid]["raw"], "versao": keyed[fid]["versao"],
                             "status": keyed[fid]["status"], "fetched_at": observed, "cnpj_filters": [],
                             "delivered_at": keyed[fid]["delivered_at"].replace(tzinfo=ZONE).isoformat()}
                       for fid in ids}
            manifest, _ = await capture(ids, root / "capture", records, fetcher)
            manifests.add(str(manifest.relative_to(root)))
            for d in json.loads(manifest.read_bytes())["documents"]:
                sources[d["fnet_id"]] = d
        audit["capture_manifests"] = sorted(manifests)
        observations.extend(observation(keyed[fid], sources[fid], root, root / "capture") for fid in chosen)
        failures = [o["id"] for o in observations if o["status"] not in ("ok", "no_native_text")]
        audit.update(failed_ids=failures, status="incomplete" if failures or rejected or duplicate_keys else "ok")
    evidence = store_content(directory, b"".join(encoded(o) for o in observations), ".jsonl")
    audit.update(
        observations_path=evidence.name, observations_sha256=evidence.stem, observation_count=len(observations),
        no_native_text_ids=[o["id"] for o in observations if o["status"] == "no_native_text"],
        day_docket_complete=(audit["status"] == "ok" and not after_id and audit["remaining"] == 0),
        finished_at=now(),
    )
    receipt = store_content(directory, encoded(audit), ".json")
    return receipt, audit["status"] == "ok"


async def run(args):
    day = args.day or args.start
    end = args.day or args.end
    fetcher = FnetFetcher(base_url=DEFAULT_BASE_URL)
    ok = True
    while day <= end:
        receipt, complete = await collect(day, args.output, fetcher, after_id=args.after_id, limit=args.limit, refresh_bodies=args.refresh_bodies)
        print(receipt, flush=True)
        ok = ok and complete
        day += timedelta(days=1)
    return 0 if ok else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    by = parser.add_mutually_exclusive_group(required=True)
    by.add_argument("--day", type=date.fromisoformat)
    by.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--after-id", type=int, default=0)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--refresh-bodies", action="store_true", help="Redownload even unchanged register ids and versions")
    args = parser.parse_args()
    if bool(args.start) != bool(args.end) or args.start and args.end < args.start:
        parser.error("use --day or both --start and --end in chronological order")
    if args.after_id < 0 or args.limit is not None and args.limit < 1:
        parser.error("use a nonnegative cursor and positive limit")
    if args.start and (args.after_id or args.limit):
        parser.error("per-day cursors apply to --day only")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())

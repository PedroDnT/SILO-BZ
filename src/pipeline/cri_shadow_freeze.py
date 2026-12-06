"""Freeze the two preselected funds and their independently inspected CRI positions.

Capture writes only a new evidence directory. Freeze consumes those original bytes
and the hash-bound portfolio review, then publishes a write-once watchlist. Replay
uses the stored start timestamp and compares the complete machine input bytewise.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import tempfile
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from src.fetchers.fnet_fetcher import DEFAULT_BASE_URL, FnetFetcher
from src.parsers.cri_registry_evidence import load_cri_registry
from src.parsers.filing_page_evidence import extract_filing_pages
from src.pipeline.capture_cri_registry import capture, read_registry_receipt

FUNDS = {"41076710000182": "SNCI11", "30982880000100": "JPPA11"}
REVIEW = Path(__file__).parents[2] / "research_examples/cri_shadow/holdings_review.json"
BRASILIA = ZoneInfo("America/Sao_Paulo")


def encoded(value):
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def instant(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("observation requires an offset")
    return stamp


def publish(path, data):
    """Atomic no-clobber publication, including concurrent writers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
        os.link(temp.name, path)


def delivery(row):
    return datetime.strptime(row["dataEntrega"], "%d/%m/%Y %H:%M").replace(
        tzinfo=BRASILIA
    )


def reference(row):
    return datetime.strptime(row["dataReferencia"], "%d/%m/%Y").date()


def latest(rows, observed_at):
    active = [
        r
        for r in rows
        if r["tipoDocumento"] == "Relatório Gerencial"
        and r["status"] == "AC"
        and delivery(r) <= observed_at
    ]
    if not active:
        raise ValueError("no active published Portuguese manager report")

    def key(row):
        return reference(row), int(row["versao"]), delivery(row)

    chosen = max(active, key=key)
    if sum(key(row) == key(chosen) for row in active) != 1:
        raise ValueError(
            "multiple current manager reports with tied reference, version and delivery"
        )
    return chosen


async def capture_sources(base):
    base.mkdir(parents=True, exist_ok=False)
    fnet = FnetFetcher(base_url=DEFAULT_BASE_URL)
    for cnpj in FUNDS:
        rows = await fnet.search(cnpj=cnpj)
        observed_at = datetime.now(UTC)
        register = {
            "cnpjFundo": cnpj,
            "rows": rows,
            "observed_at": observed_at.isoformat(),
        }
        publish(base / f"fund-{cnpj}.json", encoded(register))
        filing_id = latest(rows, observed_at)["id"]
        async with fnet.client() as client:
            pdf, _, _ = await fnet.download(client, filing_id)
        publish(base / f"{filing_id}.pdf", pdf)
    year = datetime.now(BRASILIA).year
    with httpx.Client() as client:
        capture(year, base / "registry", client)
        capture(year - 1, base / "registry-history", client)


def reviewed_positions(pdf, review):
    if digest(pdf) != review["pdf_sha256"]:
        raise ValueError("filing bytes differ from the reviewed PDF")
    parsed = extract_filing_pages(pdf)
    result = []
    manual = review["manual_rows"]
    if review["unidentified_direct_cris"]:
        raise ValueError("unidentified direct rows require explicit selection review")
    for table in review["tables"]:
        page = parsed["pages"][table["page"] - 1]
        mentions = [
            m
            for m in page["mentions"]
            if table["first_line"] <= m["line"] <= table["last_line"]
        ]
        if [m["code"] for m in mentions] != table["ordered_cetips"]:
            raise ValueError("reviewed direct CRI table rows disagree with the filing")
        for row in mentions:
            code = row["code"]
            if row["kind"] == "reported_holding":
                nav = row["nav_pct"]
                method = "recognized_table"
            else:
                proof = manual[code]
                nav = proof["nav_pct"]
                cell = nav.replace(".", ",") + "%"
                offset = proof["nav_column"] - 1
                if (
                    row["quote"] != proof["quote"]
                    or row["line"] != proof["line"]
                    or page["page"] != proof["page"]
                    or row["quote"][offset : offset + len(cell)] != cell
                ):
                    raise ValueError("manual CRI row disagrees with sourced table cell")
                method = "reviewed_table_row"
            result.append(
                {
                    "cetip": code,
                    "page": page["page"],
                    "line": row["line"],
                    "nav_pct": nav,
                    "source_line_sha256": digest(row["quote"].encode()),
                    "holding_method": method,
                }
            )
    if len({r["cetip"] for r in result}) != len(result):
        raise ValueError("duplicate direct position within the same portfolio")
    return result, parsed["parser_version"]


def registry(base, codes):
    receipts = list(base.glob("*.json"))
    if len(receipts) != 1:
        raise ValueError("expected one immutable registry receipt per archive")
    receipt = receipts[0]
    archive, row = read_registry_receipt(receipt)
    index = load_cri_registry(archive, codes)
    if row["archive_sha256"] != index.archive_sha256:
        raise ValueError("registry archive digest mismatch")
    return index, {
        k: row[k] for k in ("year", "source_url", "archive_sha256", "observed_at")
    } | {
        "receipt_sha256": receipt.stem,
        "records_scanned": index.records_scanned,
        "source_member": index.source_member,
    }


def build(base, review_path, starts):
    start = instant(starts)
    review_bytes = review_path.read_bytes()
    review = json.loads(review_bytes)
    funds, positions, observations = [], [], []
    for cnpj, label in FUNDS.items():
        raw = (base / f"fund-{cnpj}.json").read_bytes()
        register = json.loads(raw)
        observed = instant(register["observed_at"])
        observations.append(observed)
        if register["cnpjFundo"] != cnpj:
            raise ValueError("incorrect fund register query key")
        rows = register["rows"]
        if len({r["id"] for r in rows}) != len(rows):
            raise ValueError("duplicate FNET register document")
        filing = latest(rows, observed)
        fnet_id = filing["id"]
        audited = review[str(fnet_id)]
        pdf = (base / f"{fnet_id}.pdf").read_bytes()
        held, parser_version = reviewed_positions(pdf, audited)
        positions.extend(p | {"fund_cnpj": cnpj, "fnet_id": fnet_id} for p in held)
        funds.append(
            {
                "fund_cnpj": cnpj,
                "fund_label": label,
                "fnet_id": fnet_id,
                "reference_date": reference(filing).isoformat(),
                "delivered_at": delivery(filing).isoformat(),
                "version": filing["versao"],
                "modality": filing["descricaoModalidade"],
                "source_url": f"{DEFAULT_BASE_URL}/exibirDocumento?id={fnet_id}",
                "download_url": f"{DEFAULT_BASE_URL}/downloadDocumento?id={fnet_id}",
                "pdf_sha256": digest(pdf),
                "register_sha256": digest(raw),
                "register_observed_at": observed.isoformat(),
                "register_url": f"{DEFAULT_BASE_URL}/pesquisarGerenciadorDocumentosDados?cnpjFundo={cnpj}",
                "register_documents": len(rows),
                "direct_rows": len(held),
                "report_age_days_at_start": (
                    start.astimezone(BRASILIA).date() - reference(filing)
                ).days,
                "unidentified_direct_cris": audited["unidentified_direct_cris"],
                "excluded": audited["excluded"],
            }
        )
    codes = {p["cetip"] for p in positions}
    primary, primary_receipt = registry(base / "registry", codes)
    missing = {c for c in codes if primary.lookup(c)["status"] == "unmatched"}
    history, history_receipt = registry(base / "registry-history", missing)
    observations.extend(
        instant(r["observed_at"]) for r in (primary_receipt, history_receipt)
    )
    if max(observations) >= start:
        raise ValueError("freeze must follow all source observations")
    for p in positions:
        code = p["cetip"]
        row = primary.lookup(code)
        archive = primary_receipt
        if code in missing and history.lookup(code)["status"] != "unmatched":
            row, archive = history.lookup(code), history_receipt
        proof = row["evidence"][0] if row["status"] == "matched" else {}
        p.update(
            {
                key: proof.get(key)
                for key in ("isin", "issuer_cnpj", "certificate", "series", "class")
            }
        )
        p.update(
            mapping_status=row["status"],
            mapping_reference_date=proof.get("reference_date"),
            mapping_version=proof.get("version"),
            mapping_record_number=proof.get("record_number"),
            registry_year=archive["year"] if row["evidence"] else None,
        )
        if row["status"] == "ambiguous":
            p["conflicting_records"] = [
                {
                    key: evidence[key]
                    for key in (
                        "isin",
                        "issuer_cnpj",
                        "certificate",
                        "series",
                        "class",
                        "reference_date",
                        "version",
                        "record_number",
                    )
                }
                for evidence in row["evidence"]
            ]
    catalogs = list((base / "catalog").glob("*.json"))
    if len(catalogs) != 1:
        raise ValueError(
            "place one completed content-addressed FNET catalog in evidence/catalog"
        )
    catalog_path = catalogs[0]
    catalog_bytes = catalog_path.read_bytes()
    catalog = json.loads(catalog_bytes)
    if (
        catalog_path.stem != digest(catalog_bytes)
        or catalog["format"] != "cri-shadow-catalog/1"
        or instant(catalog["observed_at"]) >= start
        or set(catalog["mappings"]) != {p["isin"] for p in positions if p["isin"]}
    ):
        raise ValueError(
            "catalog does not match frozen identifiers, hash or time window"
        )
    return {
        "catalog": {"sha256": catalog_path.stem, "observed_at": catalog["observed_at"]},
        "schema_version": 1,
        "trial_id": "silo-cri-shadow-2026-12",
        "starts_at": starts,
        "ends_at": (start.astimezone(UTC) + timedelta(days=30)).isoformat(),
        "funds": funds,
        "positions": positions,
        "registry": primary_receipt,
        "prior_registry_for_unmatched_only": history_receipt,
        "review_sha256": digest(review_bytes),
        "parser_version": parser_version,
        "mapping_counts": dict(Counter(p["mapping_status"] for p in positions)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("capture", "freeze", "replay"))
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--review", type=Path, default=REVIEW)
    parser.add_argument("--watchlist", type=Path)
    args = parser.parse_args()
    if args.operation == "capture":
        asyncio.run(capture_sources(args.evidence))
        return
    if not args.watchlist:
        parser.error("freeze/replay requires --watchlist")
    if args.operation == "freeze":
        data = encoded(build(args.evidence, args.review, datetime.now(UTC).isoformat()))
        publish(args.watchlist, data)
    else:
        data = args.watchlist.read_bytes()
        reproduced = encoded(
            build(args.evidence, args.review, json.loads(data)["starts_at"])
        )
        if reproduced != data:
            raise ValueError("watchlist differs from immutable evidence replay")
    print(f"{digest(data)}  {args.watchlist}")


if __name__ == "__main__":
    main()

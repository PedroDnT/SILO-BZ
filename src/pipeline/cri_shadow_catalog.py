"""Capture exact certificate catalog identities and intersect official registers with a shared docket."""

import argparse
import asyncio
import hashlib
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from src.fetchers.fnet_fetcher import (
    DEFAULT_BASE_URL,
    FnetFetcher,
    FnetFetchError,
    parse_documents,
)
from src.parsers.cri_registry_evidence import _valid_isin
from src.pipeline.capture_filing_evidence import store_content
from src.pipeline.filing_certificate_sources import catalog_status, fetch_catalog

CATALOG = "cri-shadow-catalog/1"
MEMBERSHIP = "cri-shadow-membership/1"
FETCH_ERRORS = (FnetFetchError, httpx.HTTPError)
REGISTER = DEFAULT_BASE_URL + "/pesquisarGerenciadorDocumentosDados"
# A sentinel near the integer maximum. A nonempty response disqualifies the scoped query.
NEGATIVE_CONTROL_ID = 2_147_483_647


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def stamp():
    return datetime.now(UTC).isoformat()


def instant(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError("observation must carry a UTC offset")
    return dt


def save(root, value):
    return store_content(root, encoded(value), ".json")


def verified(path):
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != path.stem:
        raise ValueError("content-addressed shadow evidence mismatch")
    return json.loads(body)


async def freeze_catalog(isins, output, fetcher):
    codes = sorted(set(isins))
    if not codes or any(not isinstance(code, str) or not _valid_isin(code) for code in codes):
        raise ValueError("expected checksum-valid exact ISINs")
    mappings = {}
    for isin in codes:
        params = {"term": isin, "page": 1, "idTipoFundo": 5, "idAdm": 0, "paraCerts": "true"}
        source = {"url": DEFAULT_BASE_URL + "/listarFundos", "params": params}
        try:
            raw = await fetch_catalog(fetcher, params)
            source["raw"] = raw
            status, catalog_id = catalog_status(raw, isin)
        except FETCH_ERRORS as exc:
            status, catalog_id = "catalog_error", None
            source["error"] = str(exc)
        source["observed_at"] = stamp()
        path = save(output / "catalog-queries", source)
        mappings[isin] = {
            "status": status, "catalog_id": catalog_id, "observed_at": source["observed_at"],
            "receipt": str(path.relative_to(output)), "receipt_sha256": path.stem,
        }
        await asyncio.sleep(fetcher.min_interval)
    counts = {}
    for mapping in mappings.values():
        catalog_id = mapping["catalog_id"]
        counts[catalog_id] = counts.get(catalog_id, 0) + 1
    for mapping in mappings.values():
        if mapping["catalog_id"] and counts[mapping["catalog_id"]] > 1:
            mapping["status"] = "catalog_shared_id"
    return save(output, {"format": CATALOG, "mappings": mappings, "observed_at": stamp()})


def indexed(raw, *, day=None, catalog_id=None):
    rows, rejected = parse_documents(raw)
    indexed_rows = {row["fnet_id"]: row for row in rows}
    if rejected or len(indexed_rows) != len(raw):
        raise ValueError("invalid or duplicate official register rows")
    if day and any(r["delivered_at"].date() != day for r in rows):
        raise ValueError("register did not honor the delivery day")
    if catalog_id and any(r["raw"].get("idFundo") is not None
                          and str(r["raw"]["idFundo"]) != str(catalog_id) for r in rows):
        raise ValueError("register returned a conflicting certificate id")
    return indexed_rows


async def scoped_query(fetcher, output, catalog_id, day, *, expected_isin=None):
    params = {"idFundo": catalog_id, "tipoFundo": 5, "paginaCertificados": "true"}
    if day:
        params["dataInicial"] = params["dataFinal"] = day.strftime("%d/%m/%Y")
    record = {"url": REGISTER, "params": params}
    try:
        raw = await fetcher.search(day=day, certificados=True, tipo_fundo=5, id_fundo=catalog_id)
        record["rows"] = raw
        rows = indexed(raw, day=day, catalog_id=catalog_id)
        if expected_isin:
            for row in rows.values():
                label = row["fund_name"] or ""
                tokens = re.findall(r"(?<!\w)[A-Z]{2}[A-Z0-9]{9}[0-9](?!\w)", label)
                isins = {token for token in tokens if _valid_isin(token)}
                if isins and expected_isin not in isins:
                    raise ValueError("register label names a different ISIN than its catalog filter")
    except (*FETCH_ERRORS, ValueError) as exc:
        record["error"] = str(exc)
        rows = None
    record["observed_at"] = stamp()
    path = save(output / "register-queries", record)
    return rows, record["observed_at"], path


def read_mappings(catalog_path):
    snapshot = verified(catalog_path)
    if snapshot.get("format") != CATALOG:
        raise ValueError("unexpected certificate catalog format")
    ids = set()
    for isin, mapping in snapshot["mappings"].items():
        if not _valid_isin(isin):
            raise ValueError("invalid ISIN in catalog snapshot")
        record_path = catalog_path.parent / "catalog-queries" / (mapping["receipt_sha256"] + ".json")
        if record_path != catalog_path.parent / mapping["receipt"]:
            raise ValueError("invalid catalog receipt locator")
        source = verified(record_path)
        if (source["params"] != {"term": isin, "page": 1, "idTipoFundo": 5, "idAdm": 0, "paraCerts": "true"}
                or source["url"] != DEFAULT_BASE_URL + "/listarFundos"
                or source["observed_at"] != mapping["observed_at"]):
            raise ValueError("catalog proof differs from frozen mapping")
        if mapping["status"] == "catalog_exact":
            status, catalog_id = catalog_status(source["raw"], isin)
            if status != "catalog_exact" or catalog_id != mapping["catalog_id"] or catalog_id in ids:
                raise ValueError("expected unique exact catalog identity")
            ids.add(catalog_id)
    return snapshot


async def enrich_docket(catalog_path, day, docket_raw, output, fetcher, *, docket_observed_at, selected_ids=None):
    """Return exact official register membership. Every timestamp is time of observation.

    Catalog gaps and scope-query failures are reported distinctly. The caller decides whether
    each link was observable by the alert cutoff. A document registered to a grouped
    certificate is not, by that fact alone, a decision about any particular tranche.
    """
    catalog_path, output = Path(catalog_path), Path(output)
    snapshot = read_mappings(catalog_path)
    baseline = indexed(docket_raw, day=day)
    chosen = list(baseline) if selected_ids is None else list(selected_ids)
    if len(set(chosen)) != len(chosen) or any(type(fid) is not int or fid not in baseline for fid in chosen):
        raise ValueError("selected ids must be distinct exact ids from the daily docket")
    docket_time = instant(docket_observed_at)
    summary = {
        "format": MEMBERSHIP, "day": day.isoformat(), "catalog_sha256": catalog_path.stem,
        "docket_rows_sha256": hashlib.sha256(encoded(docket_raw)).hexdigest(),
        "docket_observed_at": docket_observed_at, "selected_ids": sorted(chosen),
        "docket_count": len(baseline), "catalog_frozen_at": snapshot["observed_at"],
        "coverage": {}, "controls": {}, "links": [], "complete": True,
    }
    eligible = set(chosen)
    controls = {}

    async def controlled(window):
        mode = "day_filter" if window else "full_history"
        if mode not in controls:
            rows, at, path = await scoped_query(fetcher, output, NEGATIVE_CONTROL_ID, window)
            summary["controls"][mode] = {
                "passed": rows == {}, "observed_at": at, "query_sha256": path.stem,
            }
            controls[mode] = rows == {}
        return controls[mode]

    for isin, mapping in snapshot["mappings"].items():
        coverage = {"catalog_status": mapping["status"], "catalog_id": mapping["catalog_id"],
                    "query_receipts": []}
        summary["coverage"][isin] = coverage
        if not eligible:
            coverage["status"] = "empty_docket"
            continue
        if mapping["status"] != "catalog_exact":
            coverage["status"] = "unresolved_catalog"
            if mapping["status"] in ("catalog_error", "catalog_incomplete"):
                summary["complete"] = False
            continue
        rows = None
        catalog_id = mapping["catalog_id"]
        for window in (day, None):
            mode = "day_filter" if window else "full_history"
            if not await controlled(window):
                continue
            rows, at, proof = await scoped_query(fetcher, output, catalog_id, window, expected_isin=isin)
            coverage["query_receipts"].append(proof.stem)
            if rows is None:
                continue
            rows = {fid: row for fid, row in rows.items() if row["delivered_at"].date() == day}
            # Docket and scoped register are retrieved separately. Never join a row whose
            # version or delivery timestamp differs, or issue an all-clear for a moving docket.
            if any(fid not in baseline or row["delivered_at"] != baseline[fid]["delivered_at"]
                   or row["versao"] != baseline[fid]["versao"] for fid, row in rows.items()):
                rows = None
                continue
            break
        if rows is None:
            coverage["status"] = "unverified_register"
            summary["complete"] = False
            continue
        coverage.update(status="verified", method=mode, scope_rows=len(rows))
        observed = max(docket_time, instant(snapshot["observed_at"]), instant(mapping["observed_at"]), instant(at),
                       instant(summary["controls"][mode]["observed_at"])).isoformat()
        for fid in sorted(eligible.intersection(rows)):
            row = rows[fid]
            summary["links"].append({
                "fnet_id": fid, "isin": isin, "catalog_id": catalog_id, "observed_at": observed,
                "version": row["versao"],
                "delivered_at": row["delivered_at"].replace(tzinfo=ZoneInfo("America/Sao_Paulo")).isoformat(),
                "method": mode, "catalog_observed_at": mapping["observed_at"], "register_observed_at": at,
                "register_receipt_sha256": proof.stem, "catalog_receipt_sha256": mapping["receipt_sha256"],
            })
    summary.update(status="complete" if summary["complete"] else "partial", observed_at=stamp())
    return save(output, summary)


async def cli(args):
    fetcher = FnetFetcher(base_url=DEFAULT_BASE_URL)
    if args.command == "freeze":
        watch = json.loads(args.watch_map.read_bytes())
        return await freeze_catalog((isin for isin in watch.values() if isin is not None), args.output, fetcher)
    receipt = verified(args.docket)
    if receipt.get("format") != "cri-shadow-day/1" or receipt.get("day") != args.day.isoformat():
        raise ValueError("docket receipt belongs to another day")
    register_path = (args.docket.parent / receipt["register_path"]).resolve()
    if not register_path.is_relative_to(args.docket.parent.resolve()) or register_path.stem != receipt["register_sha256"]:
        raise ValueError("invalid source register locator")
    register = verified(register_path)
    return await enrich_docket(args.catalog, args.day, register["rows"], args.output, fetcher,
                               docket_observed_at=register["observed_at"], selected_ids=receipt["selected_ids"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze")
    freeze.add_argument("--watch-map", type=Path, required=True, help="Flat CETIP to validated CVM ISIN/null object")
    daily = commands.add_parser("daily")
    daily.add_argument("--catalog", type=Path, required=True)
    daily.add_argument("--docket", type=Path, required=True)
    daily.add_argument("--day", type=date.fromisoformat, required=True)
    for cmd in (freeze, daily):
        cmd.add_argument("--output", type=Path, required=True)
    path = asyncio.run(cli(parser.parse_args()))
    print(path)
    return int(json.loads(path.read_bytes()).get("complete") is False)


if __name__ == "__main__":
    raise SystemExit(main())

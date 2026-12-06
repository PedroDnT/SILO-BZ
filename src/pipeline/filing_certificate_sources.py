"""Discover official certificate filings from a graph's uniquely identified CRI series."""

import argparse
import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from src.fetchers.fnet_fetcher import (
    DEFAULT_BASE_URL,
    FnetFetcher,
    FnetFetchError,
    parse_documents,
)
from src.fetchers.http import Retry, linear, retry_async
from src.parsers.cri_registry_evidence import _valid_isin
from src.pipeline.capture_filing_evidence import (
    BoundedDownload,
    capture,
    parse_ids,
    store_content,
)


def graph_certificate(path: Path, code: str) -> tuple[str, dict]:
    if not re.fullmatch(r"[0-9]{2}[A-L][0-9]{7}", code):
        raise ValueError("expected an exact CETIP code")
    if path.stat().st_size > 256 * 1024 * 1024:
        raise ValueError("graph exceeds size limit")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if path.name != f"{digest}.json":
        raise ValueError("graph filename does not match its SHA-256")
    graph = json.loads(data)
    key = f"cetip:{code}"
    if graph.get("format") != "filing-source-graph/1" or graph["nodes"].get(key, {}).get("registry_status") != "matched":
        raise ValueError("expected one matched registry identity in the filing source graph")
    edges = [e for e in graph["edges"] if e["from"] == key and e["relation"] == "identified_in_registry"]
    if len(edges) != 1:
        raise ValueError("expected exactly one supporting registry edge")
    edge = edges[0]
    proof = edge["evidence"]
    cert = edge["to"]
    expected = f"certificate:{proof['issuer_cnpj']}:{proof['certificate']}"
    if (
        proof["cetip"] != code or not _valid_isin(proof["isin"]) or cert != expected
        or graph["nodes"].get(cert) != {
            "kind": "certificate", "issuer_cnpj": proof["issuer_cnpj"], "certificate": proof["certificate"]
        }
    ):
        raise ValueError("certificate node and registry proof disagree")
    return digest, edge


def catalog_status(raw: dict, isin: str) -> tuple[str, int | None]:
    if not isinstance(raw, dict) or type(raw.get("more")) is not bool or not isinstance(raw.get("results"), list):
        raise FnetFetchError("unexpected certificate catalog response")
    if raw["more"] or len(raw["results"]) > 200:
        return "catalog_incomplete", None
    matches = []
    for row in raw["results"]:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise FnetFetchError("malformed certificate catalog row")
        if re.search(rf"(?<!\w){isin}(?!\w)", row["text"]):
            if type(row.get("id")) is not int or row["id"] <= 0:
                raise FnetFetchError("invalid certificate catalog id")
            matches.append(row["id"])
    if len(matches) > 1:
        return "catalog_ambiguous", None
    return ("catalog_exact", matches[0]) if matches else ("catalog_not_found", None)


async def fetch_catalog(fetcher: FnetFetcher, params: dict) -> dict:
    url = f"{DEFAULT_BASE_URL}/listarFundos"
    async with fetcher.client() as client:
        bounded = BoundedDownload(client)

        async def attempt(n: int):
            try:
                response = await bounded.get(url, params=params, headers={"Accept": "application/json"})
            except httpx.HTTPError as exc:
                raise Retry(exc) from exc
            if response.status_code in {403, 429, 500, 502, 503, 504, 520, 522, 524}:
                raise Retry(FnetFetchError(f"catalog HTTP {response.status_code}"))
            if response.status_code != 200:
                raise FnetFetchError(f"catalog HTTP {response.status_code}")
            try:
                return response.json()
            except ValueError as exc:
                raise Retry(FnetFetchError("catalog returned an invalid JSON response")) from exc

        return await retry_async(
            attempt, attempts=max(1, fetcher.max_retries), backoff=linear(fetcher.retry_delay),
            exhausted=lambda last, n: FnetFetchError(f"catalog failed after {n} attempts: {last}"),
        )


async def discover(
    graph: Path, code: str, output: Path, fetcher: FnetFetcher, capture_ids: list[int] | None = None,
) -> tuple[Path, bool]:
    digest, edge = graph_certificate(graph, code)
    isin = edge["evidence"]["isin"]
    params = {"term": isin, "page": 1, "idTipoFundo": 5, "idAdm": 0, "paraCerts": "true"}
    result = {
        "format": "filing-certificate-sources/1", "graph_sha256": digest, "registry_edge": edge,
        "catalog_query": {"url": f"{DEFAULT_BASE_URL}/listarFundos", "params": params},
        "requested_capture_ids": capture_ids, "edges": [], "documents": [],
    }
    try:
        raw = await fetch_catalog(fetcher, params)
        result["catalog_raw"] = raw
        result["catalog_observed_at"] = datetime.now(UTC).isoformat()
        status, catalog_id = catalog_status(raw, isin)
        result["status"] = status
        if catalog_id is not None:
            result["catalog_id"] = catalog_id
            result["register_query"] = {
                "url": f"{DEFAULT_BASE_URL}/pesquisarGerenciadorDocumentosDados",
                "params": {"tipoFundo": 5, "idFundo": catalog_id, "paginaCertificados": "true"},
            }
            await asyncio.sleep(fetcher.min_interval)
            raw_rows = await fetcher.search(certificados=True, tipo_fundo=5, id_fundo=catalog_id)
            observed = datetime.now(UTC).isoformat()
            result["register_observed_at"] = observed
            rows, rejected = parse_documents(raw_rows)
            result["register_count"] = len(raw_rows)
            ids = [r["fnet_id"] for r in rows]
            conflicts = [
                r["fnet_id"] for r in rows
                if r["raw"].get("idFundo") is not None and str(r["raw"]["idFundo"]) != str(catalog_id)
            ]
            if rejected or conflicts or len(set(ids)) != len(ids):
                result.update(status="invalid_register", rejected=rejected, conflicting_ids=conflicts, register_raw=raw_rows)
            else:
                result["status"] = "listed" if rows else "known_empty"
                register = {}
                for r in sorted(rows, key=lambda v: v["fnet_id"]):
                    fid = r["fnet_id"]
                    doc = {
                        "fnet_id": fid, "source_url": f"{DEFAULT_BASE_URL}/exibirDocumento?id={fid}",
                        "delivered_at": r["delivered_at"].replace(tzinfo=ZoneInfo("America/Sao_Paulo")).isoformat(),
                        "versao": r["versao"], "status": r["status"], "tipo_documento": r["tipo_documento"],
                        "raw": r["raw"], "fetched_at": observed, "cnpj_filters": [],
                    }
                    register[fid] = doc
                    result["documents"].append(doc)
                    result["edges"].append({
                        "from": edge["to"], "relation": "listed_for_certificate", "to": f"fnet:{fid}",
                        "evidence": {"fnet_id": fid, "catalog_id": catalog_id, "isin": isin},
                    })
                if capture_ids:
                    if missing := sorted(set(capture_ids) - register.keys()):
                        result.update(status="capture_ids_outside_register", missing_ids=missing)
                    else:
                        manifest, ok = await capture(capture_ids, output / "captures", register, fetcher)
                        result["capture_manifest"] = {"path": str(manifest.relative_to(output)), "sha256": manifest.stem}
                        if not ok:
                            result["status"] = "capture_incomplete"
    except (FnetFetchError, httpx.HTTPError) as exc:
        result.update(status="source_error", error=str(exc))
    result["observed_at"] = datetime.now(UTC).isoformat()
    encoded = (json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    return store_content(output, encoded, ".json"), result["status"] in {"listed", "known_empty"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--code", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--capture-ids", type=parse_ids, help="Archive these exact ids if all are in this register")
    args = parser.parse_args()
    source, complete = asyncio.run(discover(
        args.graph, args.code, args.output, FnetFetcher(base_url=DEFAULT_BASE_URL), args.capture_ids
    ))
    print(source)
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())

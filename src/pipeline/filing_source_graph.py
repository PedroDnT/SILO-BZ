"""Build a local, replayable evidence graph from a captured batch and a CRI registry snapshot."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from io import BytesIO
from pathlib import Path
from subprocess import SubprocessError

from src.parsers.cri_party_evidence import load_party_evidence
from src.parsers.cri_registry_evidence import load_cri_registry
from src.parsers.filing_page_evidence import MAX_PDF_BYTES, extract_filing_pages
from src.parsers.pgfn import exact_cnpj
from src.pipeline.capture_cri_registry import read_registry_receipt
from src.pipeline.capture_filing_evidence import store_content

FORMAT = "filing-source-graph/1"
MAX_DOCUMENTS = 50
MAX_GRAPH_BYTES = 256 * 1024 * 1024


def read_graph_bytes(path):
    """Reject edited or oversized evidence files at every graph-consuming CLI."""
    if path.stat().st_size > MAX_GRAPH_BYTES:
        raise ValueError("graph exceeds size limit")
    data = path.read_bytes()
    if path.name != f"{hashlib.sha256(data).hexdigest()}.json":
        raise ValueError("graph filename does not match its SHA-256")
    return data


def read_filing(entry, directory):
    """Verify the captured bytes and register locator before making assertions about either."""
    fnet_id = entry["fnet_id"]
    if type(fnet_id) is not int or fnet_id <= 0:
        raise ValueError("invalid FNET id")
    url = f"https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id={fnet_id}"
    if entry["source_url"] != url:
        raise ValueError("document URL does not match register id")
    for field in ("observed_at", "delivered_at"):
        value = entry[field]
        if value is None and field == "delivered_at":
            continue
        if datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError(f"{field} must include a timezone")
    path = (directory / entry["pdf_path"]).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError("PDF outside batch directory")
    if path.stat().st_size > MAX_PDF_BYTES:
        raise ValueError("PDF exceeds parser input limit")
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != entry["sha256"]:
        raise ValueError("captured PDF hash mismatch")
    return body


def build_graph(manifest, registry_path, registry_receipt=None):
    manifest_bytes = manifest.read_bytes()
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    if manifest.name != f"{manifest_sha}.json":
        raise ValueError("capture manifest content address mismatch")
    capture = json.loads(manifest_bytes)
    entries = capture["documents"]
    if not entries and not capture.get("complete"):
        raise ValueError("incomplete manifest without document entries")
    if len(entries) > MAX_DOCUMENTS:
        raise ValueError("batch exceeds 50 document entries")
    nodes, edges, review, coverage = {}, [], [], []
    codes = set()
    seen_ids = set()
    parsed_by_hash = {}
    for entry in entries:
        fid = entry["fnet_id"]
        if type(fid) is not int or fid <= 0 or fid in seen_ids:
            raise ValueError(f"invalid or duplicate register id {fid!r}")
        seen_ids.add(fid)
        if entry["status"] != "captured":
            coverage.append({"fnet_id": fid, "status": entry["status"], "detail": entry})
            continue
        try:
            body = read_filing(entry, manifest.parent)
            digest = entry["sha256"]
            if digest not in parsed_by_hash:
                parsed_by_hash[digest] = extract_filing_pages(body)
            parsed = parsed_by_hash[digest]
        except (ValueError, KeyError, OSError, RuntimeError, SubprocessError) as exc:
            coverage.append({"fnet_id": fid, "status": "parse_failed", "detail": str(exc)})
            continue
        doc = f"fnet:{fid}:{digest}"
        nodes[doc] = {**entry, "kind": "filing", "parser_version": parsed["parser_version"]}
        for value in entry["register"].get("cnpj_filters", []):
            cnpj = exact_cnpj(value)
            if cnpj is None:
                raise ValueError(f"invalid fund filter for FNET {fid}")
            fund = f"cnpj:{cnpj}"
            nodes[fund] = {"kind": "corporate_party", "cnpj": cnpj}
            edges.append({"from": doc, "relation": "returned_for_fund_filter", "to": fund,
                          "evidence": {"fnet_id": fid, "filter_name": "cnpjFundo", "filter_value": value}})
        page_status = Counter()
        for page in parsed["pages"]:
            page_id = f"{doc}:p{page['page']}"
            nodes[page_id] = {key: page[key] for key in ("page", "text_sha256", "status")}
            nodes[page_id]["kind"] = "page"
            edges.append({"from": doc, "relation": "has_page", "to": page_id})
            page_status[page["status"]] += 1
            for mention in page["mentions"]:
                code = mention["code"]
                codes.add(code)
                code_id = f"cetip:{code}"
                nodes[code_id] = {"kind": "identifier", "scheme": "CETIP", "value": code}
                edges.append({"from": page_id, "relation": mention["kind"], "to": code_id,
                              "evidence": mention})
            for passage in page["review_candidates"]:
                review.append({"page_id": page_id, "evidence": passage})
        coverage.append({"fnet_id": fid, "status": "processed", "pages": dict(page_status)})
    registry = load_cri_registry(registry_path, codes)
    if registry_receipt and (registry_receipt["archive_sha256"] != registry.archive_sha256
                             or registry_receipt["source_url"] != registry.source_url):
        raise ValueError("CRI archive does not match its acquisition receipt")
    for code in sorted(codes):
        result = registry.lookup(code)
        code_id = f"cetip:{code}"
        nodes[code_id]["registry_status"] = result["status"]
        if result["status"] != "matched":
            nodes[code_id]["registry_review"] = result
            continue
        for row in result["evidence"]:
            cert = f"certificate:{row['issuer_cnpj']}:{row['certificate']}"
            nodes[cert] = {"kind": "certificate", "issuer_cnpj": row["issuer_cnpj"],
                           "certificate": row["certificate"]}
            edges.append({"from": code_id, "relation": "identified_in_registry", "to": cert,
                          "evidence": row})
    identities = {(n["issuer_cnpj"], n["certificate"]) for n in nodes.values()
                  if n["kind"] == "certificate"}
    parties, rejected = load_party_evidence(
        registry_path, identities, expected_archive=(registry.archive_sha256, registry.source_url),
    )
    for row in parties:
        cert = f"certificate:{row['counterparty_cnpj']}:{row['instrument_code']}"
        corporate = f"cnpj:{row['cnpj']}"
        nodes[corporate] = {"kind": "corporate_party", "cnpj": row["cnpj"]}
        edges.append({"from": cert, "relation": row["edge_type"], "to": corporate, "evidence": row})
    return {"format": FORMAT, "rejected_party_rows": rejected, "manifest_sha256": manifest_sha,
            "registry_sha256": registry.archive_sha256, "registry_receipt": registry_receipt,
            "registry_records_scanned": registry.records_scanned, "capture_complete": capture.get("complete"),
            "discovery": capture.get("discovery"),
            "coverage": coverage, "nodes": nodes, "edges": edges, "review": review}


def page_origins(graph):
    """Retain every distinct parent so a second edge cannot change attribution."""
    origins = {}
    for edge in graph["edges"]:
        if edge["relation"] == "has_page":
            origins.setdefault(edge["to"], set()).add(edge["from"])
    return origins


def filing_for_page(nodes, origins, page_id):
    parents = origins.get(page_id, set())
    if len(parents) != 1:
        raise ValueError("page needs exactly one filing parent")
    parent, = parents
    doc, page = nodes.get(parent), nodes.get(page_id)
    if not doc or not page or parent != f"fnet:{doc.get('fnet_id')}:{doc.get('sha256')}" or (
        type(page.get("page")) is not int or page["page"] < 1 or page_id != f"{parent}:p{page['page']}"
    ):
        raise ValueError("missing or inconsistent filing and page identity")
    return doc


def lookup(graph, code):
    """Return cited page observations and exact registry evidence; never promote narrative candidates."""
    key = f"cetip:{code}"
    origins = page_origins(graph)
    appearances = []
    registry = []
    certificates = set()
    for edge in graph["edges"]:
        if edge["from"] == key and edge["relation"] == "identified_in_registry":
            registry.append(edge["evidence"])
            certificates.add(edge["to"])
        if edge["to"] != key:
            continue
        doc = filing_for_page(graph["nodes"], origins, edge["from"])
        page = graph["nodes"][edge["from"]]
        appearances.append({"fnet_id": doc["fnet_id"], "delivered_at": doc["delivered_at"],
                            "source_url": doc["source_url"], "page": page["page"],
                            "pdf_sha256": doc["sha256"], "observed_at": doc["observed_at"],
                            "page_text_sha256": page["text_sha256"], "parser_version": doc["parser_version"],
                            "register_fund_filters": doc["register"].get("cnpj_filters", []),
                            "relation": edge["relation"], "evidence": edge["evidence"]})
    parties = [e for e in graph["edges"] if e["from"] in certificates]
    return {"code": code, "filed_corporate_roles": parties, "identifier": graph["nodes"].get(key), "registry": registry,
            "appearances": appearances}


def encode_graph(graph):
    """Bound the serialized evidence while writing, using the same cap as every reader."""
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, allow_nan=False)
    with BytesIO() as output:
        for part in encoder.iterencode(graph):
            data = part.encode("utf-8")
            if output.tell() + len(data) > MAX_GRAPH_BYTES:
                raise ValueError("graph exceeds size limit; capture fewer filing IDs per batch")
            output.write(data)
        return output.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("--manifest", type=Path, required=True)
    archives = build.add_mutually_exclusive_group(required=True)
    archives.add_argument("--registry", type=Path, help="local archive with unknown acquisition time")
    archives.add_argument("--registry-receipt", type=Path, help="timestamped capture of the official archive")
    build.add_argument("--output-dir", type=Path, required=True)
    query = sub.add_parser("lookup")
    query.add_argument("--graph", type=Path, required=True)
    query.add_argument("--code", required=True)
    args = parser.parse_args()
    if args.command == "lookup":
        result = lookup(json.loads(read_graph_bytes(args.graph)), args.code)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["identifier"] else 1
    archive, receipt = (args.registry, None)
    if args.registry_receipt:
        archive, receipt = read_registry_receipt(args.registry_receipt)
    graph = build_graph(args.manifest, archive, receipt)
    encoded = encode_graph(graph)
    path = store_content(args.output_dir, encoded, ".json")
    print(path)
    return int(graph["capture_complete"] is False or any(d["status"] != "processed" for d in graph["coverage"]))


if __name__ == "__main__":
    sys.exit(main())

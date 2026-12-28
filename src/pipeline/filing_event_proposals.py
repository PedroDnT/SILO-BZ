"""Check proposed event citations against an immutable local filing graph.

Input is {graph_sha256, proposals}. Each proposal identifies a graph review passage
by page_id, line_start and line_end, and supplies an outcome and decision_text.
decision_text and each optional field are {start, end, text} spans into that
passage's exact quote. Offsets count Unicode characters from zero, end exclusive.
Offsets include newlines and spacing from the original layout extraction.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from src.pipeline.capture_filing_evidence import store_content
from src.pipeline.filing_source_graph import filing_for_page, page_origins, read_graph_bytes

OUTCOMES = {
    "acceleration_waived",
    "acceleration_declared",
    "reserve_replenishment_due",
    "other",
}
REQUIRED = {"page_id", "line_start", "line_end", "outcome", "decision_text"}
OPTIONAL = {"subject", "counterparty", "decision_date", "due_date", "instrument_code"}
MAX_PROPOSALS = 500


def _span(value, quote, name):
    if not isinstance(value, dict) or set(value) != {"text", "start", "end"}:
        raise ValueError(f"{name} requires start, end and text")
    start, end, text = value["start"], value["end"], value["text"]
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= len(quote)
        or not isinstance(text, str)
        or not text.strip()
        or quote[start:end] != text
    ):
        raise ValueError(f"{name} does not reproduce the cited characters")
    if name == "instrument_code":
        if not re.fullmatch(r"[0-9]{2}[A-L][0-9]{7}", text):
            raise ValueError("instrument_code must be a literal CETIP code")
        if re.search(r"\w$", quote[:start]) or re.match(r"\w", quote[end:]):
            raise ValueError("instrument_code is part of a longer token")


def _check(item, passages, nodes, origins):
    if not isinstance(item, dict) or not REQUIRED <= item.keys() <= REQUIRED | OPTIONAL:
        raise ValueError("missing required fields or unsupported proposal fields")
    page, start, end = item["page_id"], item["line_start"], item["line_end"]
    if not isinstance(page, str) or type(start) is not int or type(end) is not int:
        raise ValueError("invalid page or line coordinates")
    evidence = passages.get((page, start, end))
    if evidence is None:
        raise ValueError("no review passage with unambiguous evidence at the cited page and line range")
    if not isinstance(item["outcome"], str) or item["outcome"] not in OUTCOMES:
        raise ValueError("unsupported event outcome")
    for name in sorted({"decision_text"} | (OPTIONAL & item.keys())):
        _span(item[name], evidence["quote"], name)
    if item["outcome"] == "reserve_replenishment_due" and "due_date" not in item:
        raise ValueError("reserve_replenishment_due requires a literal due_date")
    filing = filing_for_page(nodes, origins, page)
    raw = filing["register"]["raw"]
    return {
        "proposal": item,
        "citation": {
            "quote": evidence["quote"],
            "page": nodes[page]["page"],
            "fnet_id": filing["fnet_id"],
            "source_url": filing["source_url"],
            "delivered_at": filing["delivered_at"],
            "pdf_sha256": filing["sha256"],
            "filed_category": raw.get("categoriaDocumento"),
            "registered_fund_name": raw.get("descricaoFundo"),
            "filing_reference_as_reported": raw.get("dataReferencia"),
            "filed_type": filing["register"].get("tipo_documento", raw.get("tipoDocumento")),
        },
        "review_reason": "Verify decision, polarity, attribution and dates against the filing.",
    }


def validate_proposals(graph_bytes: bytes, batch: dict) -> dict:
    """Check mechanical evidence only; the queue has no write or approval operation."""
    digest = hashlib.sha256(graph_bytes).hexdigest()
    if not isinstance(batch, dict) or set(batch) != {"graph_sha256", "proposals"}:
        raise ValueError("expected graph_sha256 and proposals")
    if batch["graph_sha256"] != digest:
        raise ValueError("graph SHA-256 does not match proposal batch")
    items = batch["proposals"]
    if not isinstance(items, list) or len(items) > MAX_PROPOSALS:
        raise ValueError(f"expected a list of up to {MAX_PROPOSALS} proposals")
    graph = json.loads(graph_bytes)
    if graph.get("format") != "filing-source-graph/1":
        raise ValueError("unsupported filing source graph")
    origins = page_origins(graph)
    passages = {}
    for review in graph["review"]:
        evidence = review["evidence"]
        location = (review["page_id"], evidence["line_start"], evidence["line_end"])
        if passages.setdefault(location, evidence) != evidence:
            passages[location] = None  # Conflicting citations stay unresolved in either order.
    checked, rejected, seen = [], [], set()
    for item in items:
        encoded = json.dumps(
            [digest, item],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        key = hashlib.sha256(encoded).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        try:
            record = _check(item, passages, graph["nodes"], origins)
        except ValueError as exc:
            rejected.append({"id": key, "reason": str(exc)})
            continue
        checked.append({"id": key, **record})
    return {
        "format": "filing-event-review/1",
        "graph_sha256": digest,
        "needs_review": sorted(checked, key=lambda r: r["id"]),
        "rejected": sorted(rejected, key=lambda r: r["id"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", required=True, type=Path)
    parser.add_argument("--proposals", required=True, type=Path)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    if args.proposals.stat().st_size > 2 * 1024 * 1024:
        parser.error("proposal batch exceeds 2 MiB")
    try:
        queue = validate_proposals(
            read_graph_bytes(args.graph), json.loads(args.proposals.read_bytes())
        )
    except ValueError as exc:
        parser.error(str(exc))
    body = json.dumps(
        queue, sort_keys=True, ensure_ascii=False, allow_nan=False
    ).encode()
    if args.output_dir:
        print(store_content(args.output_dir, body, ".json"))
    else:
        print(body.decode())
    return int(bool(queue["rejected"]))


if __name__ == "__main__":
    sys.exit(main())

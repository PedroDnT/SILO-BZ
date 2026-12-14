"""Run a frozen PDF holdings reader over the full routing decision or just its skipped-page audit.

Invoke with python -m scripts.benchmark_filing_ocr_routes from the repository root.
OCR suggestions on skipped pages stay in the audit, outside the selective predictions.
"""

import argparse
import json
import math
import statistics
import time
from collections import Counter
from pathlib import Path

from src.parsers.benchmark_holdings import (
    VERSION,
    _dump,
    _jsonl,
    _public,
    _sha,
    audit_key,
    benchmark,
    manifest_docs,
    run_ocr,
)


def distribution(values):
    if not values:
        return {"pages": 0}
    return {
        "pages": len(values),
        "sum_seconds": sum(values),
        "mean_seconds": statistics.mean(values),
        "median_seconds": statistics.median(values),
        "p95_seconds": sorted(values)[math.ceil(0.95 * len(values)) - 1],
        "max_seconds": max(values),
    }


def run(manifest, directory, cache, python, only_audit, seed):
    started = time.monotonic()
    native_summary = benchmark(manifest, directory / "native", cache, seed=seed)
    pages = json.loads((directory / "native/page-evidence.json").read_bytes())
    docs = {str(d["id"]): d for d in manifest_docs(manifest)}
    records = []
    for fid, ps in pages.items():
        for page in ps:
            if page.get("skipped_audit") or (
                not only_audit and page["route"] in ("unfamiliar_table", "sparse")
            ):
                d = docs[fid]
                records.append((audit_key(seed, d["sha256"], page["page"]), d, page))
    records.sort(key=lambda r: r[0])
    selected = [
        {
            "id": d["id"],
            "page": p["page"],
            "route": p["route"],
            "sha256": d["sha256"],
            "skipped_audit": p.get("skipped_audit", False),
            "order_key": k,
        }
        for k, d, p in records
    ]
    _dump(directory / "selected.json", selected)
    # Save each batch so long CPU runs can be inspected and restarted from the versioned model cache.
    for index in range(0, len(records), 12):
        batch = records[index : index + 12]
        batch_dir = directory / f"batch-{index // 12 + 1:02}"
        batch_dir.mkdir(exist_ok=True)
        run_ocr(batch, batch_dir, cache, python)
        _dump(
            batch_dir / "receipts.json",
            [
                {"id": d["id"], "page": p["page"], "route": p["route"], "ocr": p["ocr"]}
                for _, d, p in batch
            ],
        )
    output = []
    for original in map(
        json.loads, (directory / "native/routed.jsonl").read_text().splitlines()
    ):
        found = [
            r
            for p in pages.get(str(original["id"]), [])
            for r in p["holdings"]
            if not p.get("skipped_audit")
        ]
        original["holdings"] = _public(found)
        output.append(original)
    _jsonl(directory / "routed.jsonl", output)
    timings = [
        p["ocr"]["seconds"]
        for _, _, p in records
        if p.get("ocr", {}).get("status") == "processed"
    ]
    results = Counter(
        p.get("ocr", {}).get("status", "unattempted") for _, _, p in records
    )
    total_rows = sum(len(o["holdings"]) for o in output)
    _dump(directory / "page-evidence.json", pages)
    _dump(
        directory / "skipped-audit.json",
        [
            {
                "id": d["id"],
                "page": p["page"],
                "sha256": d["sha256"],
                "ocr": p.get("ocr"),
            }
            for _, d, p in records
            if p.get("skipped_audit")
        ],
    )
    summary = {
        "native": native_summary,
        "reader_version": VERSION,
        "seed": seed,
        "audit_only": only_audit,
        "selected": len(records),
        "ocr_status": dict(results),
        "selected_by_route": dict(Counter(p["route"] for _, _, p in records)),
        "cache_hits": sum(
            bool(p.get("ocr", {}).get("cache_hit")) for _, _, p in records
        ),
        "ocr_page_latency": distribution(timings),
        "wall_seconds": time.monotonic() - started,
        "selective_rows": total_rows,
        "audit_rows": sum(
            len(p["holdings"]) for _, _, p in records if p.get("skipped_audit")
        ),
        "decision_receipt_sha256": _sha((directory / "selected.json").read_bytes()),
    }
    _dump(directory / "coverage.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--ocr-python", required=True)
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--seed", type=int, default=2147)
    args = parser.parse_args()
    summary = run(
        args.manifest,
        args.out_dir,
        args.cache,
        args.ocr_python,
        args.audit_only,
        args.seed,
    )
    print(json.dumps(summary))
    return int(
        bool(summary["ocr_status"].get("failed")) or bool(summary["native"]["failed"])
    )


if __name__ == "__main__":
    raise SystemExit(main())

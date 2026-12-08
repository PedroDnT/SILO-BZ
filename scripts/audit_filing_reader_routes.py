"""Compare frozen physical-page routes against independently locked filing labels."""

import argparse
import json
from collections import Counter
from pathlib import Path

from src.pipeline.filing_benchmark_score import read_records


def audit(plan, reference):
    by_type = {}
    details = []
    ids = [d["id"] for d in plan["documents"]]
    if len(ids) != len(set(ids)) or not set(ids) <= reference.keys():
        raise ValueError("duplicate filing or missing reference")
    for doc in plan["documents"]:
        ref = reference[doc["id"]]
        if ref["sha256"] != doc["sha256"]:
            raise ValueError("source digest mismatch")
        route = doc["route"]
        routed = set(route["section_pages"])
        sample = set(route["skipped_audit_pages"])
        blank = set(route["blank_pages"])
        legal_pages = set(range(1, route["total_pages"] + 1))
        if routed & sample or not (routed | sample | blank) <= legal_pages:
            raise ValueError("invalid frozen page partition")
        counts = by_type.setdefault(doc["type"], Counter())
        counts.update(
            {
                "documents": 1,
                "total_pages": len(legal_pages),
                "section_pages": len(routed),
                "skipped_audit_pages": len(sample),
                "pages_without_native_text": len(blank),
                "documents_with_candidate_motions": bool(route["motion_count"]),
            }
        )
        for task in ("holdings", "decisions"):
            for claim in ref[task]:
                page = claim["page"]
                if page not in legal_pages:
                    raise ValueError("reference points outside physical PDF")
                bucket = (
                    "section"
                    if page in routed
                    else "audit"
                    if page in sample
                    else "omitted"
                )
                counts[f"{task}_{bucket}"] += 1
                counts[f"{task}_on_textless_page"] += page in blank
                if bucket != "section" or page in blank:
                    details.append(
                        {
                            "id": doc["id"],
                            "page": page,
                            "task": task,
                            "route": bucket,
                            "native_text_absent": page in blank,
                            "quote": claim["quote"],
                        }
                    )
    return {"filing_types": by_type, "exceptions": details}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "reference", "output"):
        p.add_argument("--" + name, required=True, type=Path)
    args = p.parse_args()
    data = audit(json.loads(args.plan.read_bytes()), read_records(args.reference))
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()

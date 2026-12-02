"""Export an ungraded offline review packet from a saved MCP v2 run."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent
CRITERIA = ("disposition", "identifiers_and_periods", "calculation_or_limitation",
            "source_citation", "material_caveats")
CASE_EVIDENCE = ("id", "question", "status", "answer", "error_type", "error_detail",
                 "input_cap", "tool_events", "evidence_scratchpad", "synthesis")


def make_packet(run_path: Path) -> dict:
    """Bind the review material to the saved run without exporting earlier judgments."""
    raw = run_path.read_bytes()
    run = json.loads(raw)
    return {
        "run_sha256": hashlib.sha256(raw).hexdigest(),
        "started_at": run["started_at"],
        "instructions": (
            "Assess each answer against its original question and the evidence. "
            "Write down each factual, quantitative or inferential claim. "
            "Record criterion-level judgments and the evidence for each before consulting "
            "any previous review. Cite JSON pointers and primary sources where relevant. "
            "Use met, not_met, unverified or not_applicable, and explain each judgment. "
            "Keep execution interruptions separate from answer quality. "
            "For a failure, record whether the evidence points to source data, retrieval, "
            "calculation, methodology, or an unresolved cause."
        ),
        "reviewer": {"id": "", "independence_attested": False},
        "tool_manifest": run.get("mcp_tools", []),
        "cases": [
            {
                **{key: case[key] for key in CASE_EVIDENCE if key in case},
                "review": {
                    "claims": [],
                    "criteria": {key: {"status": None, "reason": "", "evidence": []}
                                 for key in CRITERIA},
                    "failure_causes": [],
                },
            }
            for case in run["cases"]
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    packet = make_packet(args.run)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(packet, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


if __name__ == "__main__":
    main()

"""Classify a repeated reader symptom. Never return or print raw log text."""

import ast
from pathlib import Path
import re


READER = "src/pipeline/ingest_fre_governance.py"


def _registered():
    # Read the trusted base without importing any ingest or database code.
    tree = ast.parse((Path(__file__).resolve().parents[1] / READER).read_text(encoding="utf-8"))
    for node in tree.body:
        if (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                and node.target.id == "MEMBERS" and isinstance(node.value, ast.Dict)):
            return frozenset(k.value for k in node.value.keys if isinstance(k, ast.Constant))
    return frozenset()


MEMBERS = _registered()
COLOR = re.compile(r"\x1b\[[0-9;]*m")
STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ")
ERROR = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} (\S+) ERROR (.*)$")
SLICE = re.compile(
    r"  cia_aberta/(fre_[a-z_]+) (20[0-9]{2}): "
    r"(PartialIngestError: cia/\1: ([1-9][0-9]{0,5}) stored document\(s\) have no valid row "
    r"in this read and no newer version \(0 with every row invalid, \4 absent: "
    r"([0-9]{14} doc [0-9]+ v[0-9]+(?:, [0-9]{14} doc [0-9]+ v[0-9]+){0,4})(, \.\.\.)?"
    r"\); their stored rows were kept, not deleted, and may be stale\. Check the dropped-row counts\.)"
)
HEALTH = re.compile(r"FAIL: ([1-9][0-9]?) UNHEALED ingest error slices in the daily window "
                    r"\(([1-9][0-9]{0,6}) error rows in 26h\)")
EXIT = "##[error]Process completed with exit code 1."


def _daily(lines):
    errors = [m.groups() for line in lines if (m := ERROR.match(line))]
    daily = [message for name, message in errors if name == "run_daily"]
    n = len(daily) - 2
    if not (1 <= n <= len(MEMBERS)
            and daily[0] == f"Daily CVM update finished with {n} failed slice(s):"
            and daily[-1] == f"Daily update FAILED for 1 source(s) — cvm: {n} failed CVM slice(s)"):
        return {}
    # The pipeline and final summary must agree. Warnings for unpublished
    # periods are not failed slices. Any other error is an ambiguous incident.
    pipeline = sorted((name, msg) for name, msg in errors if name != "run_daily")
    if pipeline != sorted(("src.pipeline.cvm_pipeline", "CVM slice failed: " + row[2:])
                          for row in daily[1:-1]):
        return {}
    found = {}
    for row in daily[1:-1]:
        m = SLICE.fullmatch(row)
        if not m or m[1] not in MEMBERS:
            return {}
        count = int(m[4])
        shown = m[5].split(", ")
        if (len(shown) != min(5, count) or len(set(shown)) != len(shown)
                or bool(m[6]) != (count > 5) or int(m[2]) < 2010):
            return {}
        found[m[1], m[2]] = (count, m[3])
    return found if len(found) == n else {}


def _health(lines, found):
    failures = [i for i, line in enumerate(lines) if line.startswith("FAIL:")]
    if len(failures) != 1:
        return False
    start = failures[0]
    summary = HEALTH.fullmatch(lines[start])
    if not summary or int(summary[1]) != len(found):
        return False
    # The 26h count includes healed attempts. The table shows repeated
    # unhealed attempts, up to 20, with only the first 200 error characters.
    seen = set()
    rows = 0
    for line in lines[start + 1:]:
        if line in {"", "SET"} or line.startswith("---"):
            continue
        if line == f"({rows} row{'s' if rows != 1 else ''})":
            return seen == found.keys() and rows <= min(int(summary[2]), 20)
        columns = [s.strip() for s in line.split("|")]
        if len(columns) != 6:
            return False
        if columns == ["started_at", "entity", "doc_type", "period_year", "period_month", "error"]:
            continue
        _, entity, member, year, month, message = columns
        key = member, year
        if (entity != "cia_aberta" or month or key not in found
                or message != found[key][1][:200].rstrip()):
            return False
        rows += 1
        seen.add(key)
    return False


def classify(logs: dict[str, str]) -> tuple[str, dict]:
    """Fail closed on incomplete, inconsistent or unregistered failures."""
    if set(logs) != {"daily_ingest", "watchdog", "health"} or any(
            not isinstance(v, str) or not v or len(v) > 8_000_000 for v in logs.values()):
        return "unknown", {}
    jobs = {key: [COLOR.sub("", STAMP.sub("", line)) for line in raw.splitlines()]
            for key, raw in logs.items()}
    for lines in jobs.values():
        for line in lines:
            # The runner echoes inline shell comments that mention past incidents.
            if line.lstrip().startswith("# "):
                continue
            if re.search(r"(?i)authentication failed|permission denied|no space left|OperationalError|^FATAL:", line):
                return "infrastructure", {}
            if re.search(r"(?i)CVMHostUnreachable|TimeoutError|HTTP (?:429|50[0234])\b", line):
                return "source-transient", {}
        if [line for line in lines if line.startswith("##[error]")] != [EXIT]:
            return "unknown", {}
    found = _daily(jobs["daily_ingest"])
    if not found or found != _daily(jobs["watchdog"]) or not _health(jobs["health"], found):
        return "mixed", {}
    return "p1-reader", {
        "file": READER,
        "slices": [{"member": member, "year": int(year), "count": found[member, year][0]}
                   for member, year in sorted(found)],
    }

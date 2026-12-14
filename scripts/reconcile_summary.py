"""Green/red per pipeline from the reconciliation suite's JUnit XML.

Exit 0 only when every pipeline ran and passed. A skipped or missing check is red.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

PIPELINES = ("cvm_history", "b3_cotahist", "b3_trade_consolidated", "otc_prices", "fund_cotistas")


def summarize(xml_text: str) -> tuple[bool, str]:
    ran: dict[str, list[str]] = {p: [] for p in PIPELINES}
    red: dict[str, list[str]] = {p: [] for p in PIPELINES}
    for case in ET.fromstring(xml_text).iter("testcase"):
        m = re.match(r"test_reconciliation\[(([a-z0-9_]+)\..+)\]$", case.get("name", ""))
        if not m or m.group(2) not in ran:
            continue
        ran[m.group(2)].append(m.group(1))
        if any(child.tag in ("failure", "error", "skipped") for child in case):
            red[m.group(2)].append(m.group(1))
    lines, ok = [], True
    for p in PIPELINES:
        good = bool(ran[p]) and not red[p]
        ok &= good
        why = "" if good else " (" + (", ".join(red[p]) or "did not run") + ")"
        lines.append(f"- {p}: {'GREEN' if good else 'RED'}{why}")
    return ok, "\n".join(lines)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    ok, text = summarize(path.read_text() if path.exists() else "<testsuites/>")
    print(text)
    sys.exit(0 if ok else 1)

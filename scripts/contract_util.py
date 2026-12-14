"""TypeScript block readers the contract generators and their tests share (#1309).

``read_json_block`` is the one reader of the strict-JSON blocks the v2 Edge
Functions keep between ``// BEGIN <NAME>`` and ``// END <NAME>`` markers
(``REGISTRY`` in ``silo-api/registry.ts``, ``ID_DOCS`` in
``silo-mcp-v2/id_docs.ts``).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

# The declared TypeScript type of each block, as the source files spell it.
BLOCK_TYPES = {
    "REGISTRY": "Registry",
    "ID_DOCS": "Record<string, string>",
}


class BlockNotFound(ValueError):
    """The BEGIN/END block is missing or not shaped as ``export const NAME: T = {...};``."""


def read_json_block(path: Path, name: str) -> dict:
    """The JSON object between ``// BEGIN <name>`` and ``// END <name>`` in ``path``."""
    src = Path(path).read_text(encoding="utf-8")
    decl = re.escape(f"export const {name}: {BLOCK_TYPES[name]} = ")
    m = re.search(rf"// BEGIN {name}\n{decl}(\{{.*?\}});\n// END {name}", src, re.S)
    if not m:
        raise BlockNotFound(f"the {name} block (between BEGIN and END markers) was not found in {Path(path).name}")
    return json.loads(m.group(1))


def extract_fenced_tiers(path: Path) -> dict:
    """Read the TIERS object literal, whose unquoted keys are not strict JSON."""
    src = path.read_text(encoding="utf-8")
    block = re.search(r"// BEGIN TIERS\n(.*?)// END TIERS", src, re.S)
    if not block:
        raise BlockNotFound(f"the TIERS block (between BEGIN and END markers) was not found in {path.name}")
    tiers = {}
    for tier, body in re.findall(r"^  (\w+): \{\n(.*?)^  \},", block.group(1), re.S | re.M):
        tiers[tier] = {k: json.loads(v) for k, v in re.findall(r"^    (\w+): ([^,\n]+),", body, re.M)}
    return tiers

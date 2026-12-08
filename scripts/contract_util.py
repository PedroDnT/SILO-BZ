"""The strict-JSON block reader the contract generators and their tests share (#1309).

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

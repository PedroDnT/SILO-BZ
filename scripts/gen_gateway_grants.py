"""Generate the reconciliation list from the grants next to the API definitions.

Run `python scripts/gen_gateway_grants.py` when adding, changing or removing
a gateway grant. CI checks the generated block and the live SQL privileges.
"""

from __future__ import annotations

import re
from pathlib import Path

ANALYTICAL = Path(__file__).resolve().parents[1] / "src/store/analytical"
TARGET = ANALYTICAL / "54_api_gateway_access.sql"
BEGIN = "    -- BEGIN GENERATED grants (scripts/gen_gateway_grants.py)\n"
END = "    -- END GENERATED grants\n"
GRANT = re.compile(r"^grant\s+(.+?)\s+to\s+([\w,\s]+);", re.I | re.M | re.S)


def render(directory: Path = ANALYTICAL) -> str:
    views, functions = set(), set()
    for path in sorted(directory.glob("[0-9][0-9]_*.sql")):
        if path.name == TARGET.name:
            continue
        for privilege, roles in GRANT.findall(path.read_text(encoding="utf-8")):
            if "api_gateway" not in {r.strip().lower() for r in roles.split(",")}:
                continue
            scope = " ".join(privilege.lower().split())
            if scope == "usage on schema api":
                continue
            if match := re.fullmatch(r"execute on function (api\.\w+\([\w,\[\] ]*\))", scope):
                functions.add(match[1])
            elif match := re.fullmatch(r"select on (?:table )?(api\.\w+(?:\s*,\s*api\.\w+)*)", scope):
                views.update(v.strip() for v in match[1].split(","))
            else:
                raise ValueError(f"Unexpected gateway grant in {path.name}: {scope}")
    if not views or not functions:
        raise ValueError("No complete set of gateway grants")

    def array(name: str, objects: set[str]) -> str:
        values = ",\n".join(f"        '{obj}'" for obj in sorted(objects))
        return f"    {name} CONSTANT text[] := ARRAY[\n{values}\n    ];\n"

    return BEGIN + array("allowed_views", views) + array("allowed_functions", functions) + END


def updated_sql() -> str:
    sql = TARGET.read_text(encoding="utf-8")
    start = sql.index(BEGIN)
    return sql[:start] + render() + sql[sql.index(END, start) + len(END):]


if __name__ == "__main__":
    TARGET.write_text(updated_sql(), encoding="utf-8")

"""Emit the Python SDK's RPC contract from openapi.json.

    python scripts/gen_sdk_contract.py            # rewrite the file
    python scripts/gen_sdk_contract.py --check    # exit 1 when it is stale

`openapi.json` is generated from the live Postgres catalog
(`scripts/gen_openapi.py`) and pinned to the SQL by `tests/test_openapi_spec.py`.
This script carries the part the SDK needs into
`sdk/silo_client/contract.json`, which ships inside the package: for every
`POST /rpc/<fn>`, the parameter names its request body declares and the ones it
requires. `SiloClient.rpc()` checks a call against it before any request is
sent, so a typo in a function or argument name fails offline instead of coming
back as PostgREST's 404 against a function that exists.

The `v2` key routes those functions through API v2 (#1398): for each function
one v2 operation serves unchanged, its path and the operation parameter each
`p_` argument becomes. It is read from the gateway's registry
(`supabase/functions/silo-api/registry.ts`) and `sdk/silo_client/operations.json`.

Only names, never the prose: the descriptions change with every catalog
version, the signatures only when an endpoint does. `tests/test_sdk_rpc.py`
fails while the file is stale.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
OPENAPI = ROOT / "openapi.json"
OUT = ROOT / "sdk" / "silo_client" / "contract.json"
REGISTRY = ROOT / "supabase" / "functions" / "silo-api" / "registry.ts"
OPERATIONS = ROOT / "sdk" / "silo_client" / "operations.json"
if str(ROOT) not in sys.path:  # run as a script: make `scripts` importable
    sys.path.insert(0, str(ROOT))


def build(openapi: Dict[str, Any]) -> Dict[str, Dict[str, list]]:
    """{function: {"params": [...], "required": [...]}}, both sorted."""
    out: Dict[str, Dict[str, list]] = {}
    for path, ops in openapi["paths"].items():
        if not path.startswith("/rpc/"):
            continue
        body = (ops.get("post") or {}).get("requestBody") or {}
        schema = body.get("content", {}).get("application/json", {}).get("schema", {})
        out[path[len("/rpc/"):]] = {
            "params": sorted(schema.get("properties", {})),
            "required": sorted(schema.get("required", [])),
        }
    return dict(sorted(out.items()))


# Resources the anonymous tier is refused (silo-api config.ts). A function two
# kinds serve goes to the kind outside them (catalog: coverage, not screens).
_GATED = {"screens", "portfolio"}

# Functions whose v2 resource hook changes the call or the rows beyond what the
# registry says (supabase/functions/silo-api/resources/*.ts), so v2 does not
# answer them as the function would: prices.ts sends quote_history every field
# (the function's default is close_adj alone) and adds `adjusted` to the rows of
# quote_history, quote_latest, index_history and trade_consolidated_history;
# macro.ts sends inflation_items p_level null where the function defaults to 1.
_HOOKED = {"quote_history", "quote_latest", "index_history", "trade_consolidated_history", "inflation_items"}


def _v2_route(resource: dict, kind_name: str, kind: dict, op: dict, shared: dict) -> Dict[str, Any]:
    """One function's API v2 operation, and when a call may take it (#1398).

    ``args`` maps each ``p_`` argument to its operation parameter: ``in`` is
    ``query`` or ``body``; ``enum`` marks a parameter the registry types as an
    enum. The gateway maps, aliases or drops some enum labels (``ind`` is
    ``individual``, ``all`` sends no SQL argument), so a call that sends an
    enum argument stays on v1 (owner decision 2026-12-11, #1398).
    ``needs`` lists the ``p_`` arguments the gateway would fill with its own
    default when left out (the default window's ``from``, a non-null default):
    a call without one of them would get a different answer from v2, so it
    stays on v1. ``empty`` is the same for a ``when_empty`` parameter, with the
    value that also means empty.
    """
    specs = {p["name"]: p for p in resource.get("parameters", [])}
    for name in resource.get("shared", []):
        specs.setdefault(name, {"name": name, **shared.get(name, {})})
    for b in resource.get("body", []):
        specs.setdefault(b["name"], b)
    targets: Dict[str, tuple] = {}
    for p in op["parameters"]:
        targets[p["target"]] = ("query", p["name"])
    for p in op["body"]:
        targets[p["target"]] = ("body", p["name"])
    args: Dict[str, Dict[str, Any]] = {}
    needs = []
    for v2_name, p_name in kind.get("args", {}).items():
        where, op_name = targets[v2_name]
        spec = specs.get(v2_name, {})
        entry: Dict[str, Any] = {"in": where, "name": op_name}
        if spec.get("type") == "enum":
            entry["enum"] = True
        if spec.get("null_value") is not None:
            # The gateway sends no SQL argument for this value (params.ts
            # buildArgs): the function would see a different call.
            entry["dropped"] = spec["null_value"]
        args[p_name] = entry
        default = spec.get("default")
        if default is not None and default != spec.get("null_value"):
            needs.append(p_name)
    window = kind.get("window_months", resource.get("window_months"))
    if "from" in kind.get("args", {}) and window:
        needs.append(kind["args"]["from"])
    route: Dict[str, Any] = {
        "path": op["path"],
        "method": op["method"],
        "args": dict(sorted(args.items())),
        "needs": sorted(set(needs)),
        "query": {},
    }
    names = {p["name"] for p in op["parameters"]}
    # `limit` is the page size, unless a function argument owns it (p_limit,
    # result_limit: how many rows the SQL selects). Then it is sent only when
    # the caller sends that argument, so the function's own default applies.
    if "limit" in names and not any(a["in"] == "query" and a["name"] == "limit" for a in args.values()):
        route["query"]["limit"] = 1000  # the gateway coerces it to the tier's page maximum
    if "fields" in names:
        route["query"]["fields"] = "all"  # "core" drops columns the function returns
    empty = kind.get("when_empty")
    if empty:
        route["empty"] = {"arg": kind["args"][empty["parameter"]], "value": empty.get("value")}
    if kind.get("single"):
        route["single"] = True
    if resource["name"] in _GATED:
        route["signed_in"] = True  # the anonymous tier is refused (config.ts): an anonymous call stays on v1
    return route


def build_v2(rpc: Dict[str, Any], registry: Dict[str, Any], operations: list) -> Dict[str, Any]:
    """{function: route} for every contract function one untransformed v2 kind serves.

    A kind that renames columns (``rename``) or keeps only some rows (``where``)
    answers a different question than the function, so it is no route; a
    function with no such kind, or two that are not told apart by ``_GATED``,
    has none either and stays on v1. So does a function that needs an enum
    argument: left out, the gateway fills its own default; sent, the call
    stays on v1 (``_v2_route``). No call of it could take the route.
    """
    ops = {(o["resource"], o["kind"]): o for o in operations}
    out: Dict[str, Any] = {}
    for fn in rpc:
        if fn in _HOOKED:
            continue
        found = []
        for r in registry["resources"]:
            for kind_name, kind in r["kinds"].items():
                if kind.get("endpoint") != fn or kind.get("rename") or kind.get("where"):
                    continue
                if (r["name"], kind_name) in ops:
                    found.append((r, kind_name, kind))
        if len(found) > 1:
            found = [f for f in found if f[0]["name"] not in _GATED]
        if len(found) != 1:
            continue
        r, kind_name, kind = found[0]
        route = _v2_route(r, kind_name, kind, ops[(r["name"], kind_name)], registry["shared_parameters"])
        if any(route["args"][p].get("enum") for p in route["needs"]):
            continue
        out[fn] = route
    return out


def render(openapi: Dict[str, Any], registry: Dict[str, Any] | None = None,
           operations: list | None = None) -> str:
    rpc = build(openapi)
    if registry is None:
        from scripts.contract_util import read_json_block

        registry = read_json_block(REGISTRY, "REGISTRY")
    if operations is None:
        operations = json.loads(OPERATIONS.read_text(encoding="utf-8"))
    doc = {"rpc": rpc, "v2": build_v2(rpc, registry, operations)}
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="fail if the file is stale")
    args = ap.parse_args(argv)
    text = render(json.loads(OPENAPI.read_text(encoding="utf-8")))
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT.relative_to(ROOT)} is stale; run scripts/gen_sdk_contract.py", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(json.loads(text)['rpc'])} functions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

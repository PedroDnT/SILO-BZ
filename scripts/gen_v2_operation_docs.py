"""Generate operation playgrounds, resource pages and SDK contract from the shared definitions.

Run after gen_openapi_v2.py. --check checks every generated artifact and navigation.
It also writes one short page per v2 resource (api-docs/v2/resources/, from the
registry, the tier numbers of config.ts and the recorded responses) and their
lines in llms.txt, for agents that read one page instead of the whole catalog (#1160).
The gateway reads the same definitions. Published documentation URLs stay stable.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
from pathlib import Path
from urllib.parse import urlencode

from scripts.contract_util import BlockNotFound, extract_fenced_tiers
from scripts.gen_openapi_v2 import ROOT, SERVER, _default_text, build, id_doc, load_error_codes, load_id_docs, load_registry

DOCS_HOST = "https://octo-98895abd.mintlify.site"
CONFIG_TS = ROOT / "supabase/functions/silo-api/config.ts"
RESOURCES_GROUP = "Resources"
RESOURCES_START, RESOURCES_END = "<!-- BEGIN V2 RESOURCES -->", "<!-- END V2 RESOURCES -->"


def load_tiers() -> dict:
    """The tier numbers of config.ts (its BEGIN TIERS block), the gateway's one source."""
    try:
        tiers = extract_fenced_tiers(CONFIG_TS)
    except BlockNotFound as exc:
        raise SystemExit(str(exc)) from exc
    if set(tiers) != {"anonymous", "signed_in", "pro"}:
        raise SystemExit(f"config.ts TIERS names {sorted(tiers)}, not anonymous, signed_in and pro")
    return tiers


def _mdx(text: str) -> str:
    """Prose from the registry, safe in an MDX table cell."""
    return (str(text).replace("|", "\\|").replace("<", "&lt;").replace("{", "\\{").replace("}", "\\}")
            .replace("\n", " "))


def _resource_slug(name: str) -> str:
    return f"api-docs/v2/resources/{name}"


def _resource_page(resource, shared, tiers, definitions, snapshots) -> str:
    """One short page per v2 resource: what it returns, 3 main parameters, tier limits, one call, one response."""
    name, kinds = resource["name"], resource["kinds"]
    params = resource.get("parameters") or []
    kind_param = next((p for p in params if p["name"] == "kind"), None)
    default_kind = kind_param["default"] if kind_param else next(iter(kinds))
    ops = {d["kind"]: d for d in definitions if d["resource"] == name}
    method = resource.get("method", "GET").upper()
    page = f'''---
title: {json.dumps("/v2/" + name)}
description: {json.dumps(resource["summary"])}
keywords: [{json.dumps(name)}, "resource", "API", "MCP"]
---

{_mdx(resource["summary"])}

`{method} /v2/{name}` serves {len(kinds)} {"kind" if len(kinds) == 1 else "kinds"}; the default is `{default_kind}`.
Every parameter, kind and default: `GET /v2/{name}?help=all`.

## What it returns

| Kind | Returns | Operation page |
| --- | --- | --- |
'''
    for kind, plan in kinds.items():
        op = ops[kind]
        label = f"`{kind}` (default)" if kind == default_kind else f"`{kind}`"
        page += f"| {label} | {_mdx(plan['doc'])} | [{op['title']}](/api-docs/v2/operations/{name}/{kind}) |\n"
    # id means something different on each resource: the same text the OpenAPI and MCP v2 give.
    # Its meaning cell says what each kind does without one, so the default is just "none".
    main = ([{**shared["id"], "name": "id", "default_doc": "none", "doc": id_doc(resource, load_id_docs())}]
            if "id" in (resource.get("shared") or []) else [])
    main += [p for p in params if p["visibility"] == "main"]
    page += "\n## Main parameters\n\n| Parameter | Default | Meaning |\n| --- | --- | --- |\n"
    for p in main[:3]:
        page += f"| `{p['name']}` | {_mdx(_default_text(p))} | {_mdx(p['doc'])} |\n"
    if resource.get("window_months"):
        page += (f"\nWith no `from`, a windowed kind reads the {resource['window_months']} months up to `to`.\n")

    def cell(value, unit=""):
        if value is None:
            return "no limit"
        if isinstance(value, bool):
            return "yes" if value else "no"
        return f"{value:,}{unit}"

    names = ["anonymous", "signed_in", "pro"]
    rows = [("Rows per page (`limit` maximum)", "page_max", ""), ("Rows per call, across pages", "rows_per_call", "")]
    daily = [k for k, plan in kinds.items() if plan.get("daily")]
    if daily:
        rows.append((f"Widest `from`..`to` on {', '.join(f'`{k}`' for k in daily)}", "daily_window_months", " months"))
    if name in {"screens", "portfolio"}:
        rows.append(("Served at all", name, ""))
    if name == "panel":
        rows += [("Ids per call", "panel_ids", ""), ("A whole family with no `id`", "panel_universe", "")]
    rows.append(("Requests per minute", "requests_per_minute", ""))
    page += "\n## Tier limits\n\n| Limit | Anonymous | Signed in | Pro |\n| --- | --- | --- | --- |\n"
    for label, key, unit in rows:
        page += f"| {label} | " + " | ".join(cell(tiers[t][key], unit) for t in names) + " |\n"
    page += ("\nA call over a limit is refused or reports `meta.tier_cap_reached`; it is never cut silently. "
             "See [authentication](/api-docs/v2/authentication) for the tiers.\n")
    kind = default_kind if snapshots[ops[default_kind]["path"]]["status"] == 200 else next(
        k for k in kinds if snapshots[ops[k]["path"]]["status"] == 200)
    op = ops[kind]
    snapshot = snapshots[op["path"]]
    query = urlencode(snapshot["params"])
    url = SERVER + op["path"] + ("?" + query if query else "")
    page += f"\n## Example call\n\n```bash\ncurl --request {op['method'].upper()} '{url}' \\\n  --header \"Authorization: Bearer $SILO_TOKEN\""
    if op["body"]:
        page += " \\\n  --header 'Content-Type: application/json' \\\n  --data '" + json.dumps(snapshot["body"], ensure_ascii=False) + "'"
    page += "\n```\n"
    generic = resource["example"] if resource["example"].startswith(("GET ", "POST ")) else f"GET {resource['example']}"
    page += f"\nThe same resource in its generic form: `{generic}`.\n"
    caption = snapshot.get("caption") or "Successful response from a Pro request on 2026-11-13. This excerpt omits fields and pagination links."
    page += f"\n## Example response\n\n{caption}\n\n```json\n" + json.dumps(snapshot["excerpt"], indent=2, ensure_ascii=False) + "\n```\n"
    return page


def resource_artifacts(registry, definitions, snapshots):
    """One page per registry resource, their navigation group and their llms.txt lines."""
    tiers = load_tiers()
    files, pages, lines = {}, [], []
    for resource in registry["resources"]:
        slug = _resource_slug(resource["name"])
        files[f"{slug}.mdx"] = _resource_page(resource, registry["shared_parameters"], tiers, definitions, snapshots)
        pages.append(slug)
        lines.append(f"- [/v2/{resource['name']}]({DOCS_HOST}/{slug}.md): {resource['summary']}")
    return files, {"group": RESOURCES_GROUP, "pages": pages}, lines


def resource_group():
    registry = load_registry()
    definitions = json.loads((ROOT / "supabase/functions/silo-api/operations.json").read_text())
    snapshots = json.loads((ROOT / "api-docs/v2/examples/operation-responses.json").read_text())
    return resource_artifacts(registry, definitions, snapshots)[1]


def artifacts():
    registry = load_registry()
    base = build(registry, load_error_codes())
    definitions = json.loads((ROOT / "supabase/functions/silo-api/operations.json").read_text())
    snapshots = json.loads((ROOT / "api-docs/v2/examples/operation-responses.json").read_text())
    files, groups, links = {}, [], []
    all_paths = {}
    for definition in definitions:
        name, kind = definition["resource"], definition["kind"]
        method, path = definition["method"].lower(), definition["path"]
        title, detail = definition["title"], definition["description"]
        slug = f"api-docs/v2/operations/{name}/{kind}"
        spec_path = f"api-docs/v2/specs/{name}-{kind}.json"
        spec = copy.deepcopy(base)
        op = spec["paths"][f"/{name}"][method]
        spec["paths"] = {path: {method: op}}
        op.update(operationId=f"v2_{name}_{kind}", summary=title, description=detail)
        op["x-mint"] = {"href": f"/{slug}"}
        snapshot = snapshots[path]
        if snapshot.get("prefill"):
            # Keep the playground, example URL and OpenAPI inputs in sync.
            # The SDK and gateway use the original parameter definitions.
            definition = copy.deepcopy(definition)
            for param in definition["parameters"]:
                param.pop("example", None)
                if param["name"] in snapshot["params"]:
                    param["example"] = snapshot["params"][param["name"]]
                    param["advanced"] = False
            if snapshot["body"] is not None:
                definition["bodyExample"] = snapshot["body"]
        if snapshot["status"] == 200 and snapshot.get("capture") != "warehouse":
            op["responses"]["200"]["content"]["application/json"]["example"] = snapshot["excerpt"]
        # An optional HTTP header keeps Mintlify from labelling public access required.
        if name not in {"portfolio", "screens"}:
            op["security"] = []
        op["parameters"] = [
            {"name": p["name"], "in": "query", "required": p["required"],
             "description": p["description"], "schema": p["schema"],
             **({"example": p["example"]} if "example" in p else {})}
            for p in definition["parameters"]
        ] + ([{"name": "Authorization", "in": "header", "required": False,
               "description": "Optional Bearer token for signed-in or Pro access.",
               "schema": {"type": "string"}}] if name not in {"portfolio", "screens"} else []) + [{"name": "details", "in": "query", "required": False,
              "description": "Include request diagnostics.", "schema": {"type": "boolean", "default": False}}]
        if definition["body"]:
            old = op["requestBody"]["content"]["application/json"]["schema"]["properties"]
            props = {b["name"]: {**old[b["target"]], "description": b["description"]} for b in definition["body"]}
            required = ["names"] if kind == "resolve" else [b["name"] for b in definition["body"] if b["target"] == "id"]
            op["requestBody"]["content"]["application/json"] = {"schema": {"type": "object", "properties": props, "required": required, "additionalProperties": False}}
        meta = spec["components"]["schemas"]["Envelope"]["properties"]["meta"]
        meta["required"] = ["tier"]
        for key in ["resource", "kind", "request", "endpoint", "id_known"]:
            meta.get("properties", {}).pop(key, None)
        files[spec_path] = json.dumps(spec, indent=2, ensure_ascii=False) + "\n"
        all_paths[path] = {method: op}
        files[f"{slug}.mdx"] = f'''---
title: {json.dumps(title)}
description: {json.dumps(detail)}
keywords: [{json.dumps(name)}, {json.dumps(kind)}, "API", "MCP"]
openapi: "{spec_path} {method.upper()} {path}"
---


'''
        page = files[f"{slug}.mdx"]
        page += '\n## Overview\n\n' + detail + '\n\n'
        if path == "/prices/history":
            page += (
                "For total return, set `adjust=split` and `fields=all`. For `PETR4`, compare the "
                "raw close (`close`), the split-adjusted close (`close_adj`) and the level with "
                "cash distributions reinvested (`close_total_return`) on the same date.\n\n"
                "If the level is null, check `close_total_return_null_reason` and leave the gap. "
                "If `data_revision` changes between pages, restart the series. "
                "See [how the levels are calculated](/api-docs/guides/research).\n"
            )
        page += '\n## Coverage\n\nCoverage varies by dataset and date. [Check current dataset coverage](/api-docs/v2/operations/coverage/freshness) before drawing conclusions from missing data.\n'
        page += '\n## Try the API\n\n'
        page += '\nimport { OperationQuery } from "/snippets/operation-query.jsx";\n\n'
        page += '<OperationQuery operation={' + json.dumps(definition, ensure_ascii=False) + '} />\n'
        page += f'\n[Request and response schema](/{spec_path})\n'
        page += '\n## Example\n\n'
        sample = snapshot["params"]
        query = urlencode(sample)
        request_url = base["servers"][0]["url"] + path + ("?" + query if query else "")
        page += f"```bash\ncurl --request {method.upper()} '{request_url}' \\\n  --header \"Authorization: Bearer $SILO_TOKEN\""
        if definition["body"]:
            example_body = json.dumps(snapshot["body"], ensure_ascii=False)
            page += " \\\n  --header 'Content-Type: application/json' \\\n  --data '" + example_body + "'"
        page += '\n```\n'
        if path == "/macro/series":
            choices = next(p["choices"] for p in definition["parameters"] if p["name"] == "series")
            page += '\n<Accordion title="Series codes and units">\n\n'
            page += "\n".join(f"- `{c['value']}`: {c['label']}." for c in choices)
            page += '\n\n</Accordion>\n'
        if path == "/curves/treasury":
            # The one resource that names its source (owner decision 2026-11-16, #1163).
            page += (
                "\n## Source and licence\n\n"
                "This data is Tesouro Nacional open data (\"Taxas dos Títulos Ofertados pelo Tesouro Direto\"), "
                "under the [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/). "
                "Every row carries `source` (`Tesouro Nacional`) and `licence` (`ODbL-1.0`). "
                "When you reuse it, credit Tesouro Nacional, and offer a database you derive from it under the same licence.\n\n"
                "The rates are the platform's posted morning buy and sell quotes, in % a year as published, not trades. "
                "They can be negative. A null price is a side the title was not on sale on. "
                "With no dates, the newest base date comes first; one base date holds about 60 titles.\n"
            )
        if path == "/prices/risk":
            page += (
                "\n## Method\n\n"
                "OLS cascade on daily simple returns, computed from the stock's total-return closes and the "
                "total-return index levels after they are joined on the date:\n\n"
                "```text\n"
                "beta_market = cov(r, m) / var(m)\n"
                "gamma       = cov(s, m) / var(m);   s_perp = s - gamma * m\n"
                "beta_sector = cov(r - beta_market * m, s_perp) / var(s_perp)\n"
                "eps         = r - beta_market * m - beta_sector * s_perp\n"
                "shares      = beta_market^2 var(m), beta_sector^2 var(s_perp), var(eps), each / var(r)\n"
                "hedge_ibov  = -(beta_market - beta_sector * gamma);   hedge_sector = -beta_sector\n"
                "```\n\n"
                "Every step, the sector map, the shock and liquidity checks and a worked example: "
                "[How the risk decomposition is computed](/api-docs/guides/risk-decomposition).\n"
            )
        status = snapshot["status"]
        label = "Successful response" if status == 200 else f"Error response (HTTP {status})"
        caption = snapshot.get("caption") or f"{label} from a Pro request on 2026-11-13. This excerpt omits fields and pagination links."
        page += f"\n## Example response\n\n{caption}\n\n```json\n"
        page += json.dumps(snapshot["excerpt"], indent=2, ensure_ascii=False) + "\n```\n"
        page += '\n## FAQ\n\n<Accordion title="How do I check for more results?">\n\nWhen present, follow `next_page_url` to request the next page. See [pagination and errors](/api-docs/v2/responses).\n\n</Accordion>\n\n<Accordion title="Can an agent use this data?">\n\nYes. Connect an agent through the [MCP server](/api-docs/v2/mcp).\n\n</Accordion>\n\n[Python DataFrames](/api-docs/v2/python)\n'
        files[f"{slug}.mdx"] = page
        group = next((g for g in groups if g["group"] == definition["group"]), None)
        if group is None:
            group = {"group": definition["group"], "expanded": False, "pages": []}
            groups.append(group)
        group["pages"].append(slug)
        links.append(f"- [{title}](/{slug}): `{method.upper()} {path}`.")
    combined = copy.deepcopy(spec)
    combined["paths"] = all_paths
    files["api-docs/v2/operations-openapi.json"] = json.dumps(combined, indent=2, ensure_ascii=False) + "\n"
    files["sdk/silo_client/operations.json"] = json.dumps(definitions, indent=2, ensure_ascii=False) + "\n"
    files["api-docs/v2/endpoints.mdx"] = f'''---
title: "Explore the API"
description: "Find a task, open its preconfigured playground, and query Brazilian financial data."
keywords: ["endpoints", "API", "playground", "data"]
icon: "compass"
---

Browse {len(definitions)} standard operations across {len(registry["resources"])} REST resources.
Each page lists inputs, coverage and a request you can run.
For fund and credit queries, [seven additional POSTs](/api-docs/v2/signed-reads)
require a user session. [Run them on the dashboard](https://silo-wev.vercel.app/api-directory).

<Columns cols={{2}}>
  <Card title="Historical prices" icon="chart-line" href="/api-docs/v2/operations/prices/history">Query a ticker and a date window.</Card>
  <Card title="Income statements" icon="file-invoice" href="/api-docs/v2/operations/statements/income">Read filed periods for a company.</Card>
  <Card title="Fund holdings" icon="briefcase" href="/api-docs/v2/operations/funds/holdings">Find what a fund holds or who holds a ticker.</Card>
  <Card title="Inflation" icon="chart-column" href="/api-docs/v2/operations/macro/inflation">Read inflation history and components.</Card>
</Columns>

Choose an operation, enter its main fields, and select **Get data**.
Optional filters and credentials are under **Advanced options**.
Read [authentication](/api-docs/v2/authentication) before adding a key.

## Standard operations

''' + "\n".join(links) + "\n"
    start, end = "<!-- BEGIN V2 OPERATIONS -->", "<!-- END V2 OPERATIONS -->"
    entries = [link.replace("](/", f"]({DOCS_HOST}/").replace("): `", ".md): `") for link in links]
    block = start + "\n## v2 operations\n\n" + "\n".join(entries) + "\n" + end
    index = (ROOT / "llms.txt").read_text()
    if start in index:
        index = index[:index.index(start)] + block + index[index.index(end) + len(end):]
    else:
        index = index.replace("## Data and method", block + "\n\n## Data and method")
    resource_files, _, resource_lines = resource_artifacts(registry, definitions, snapshots)
    files.update(resource_files)
    resource_block = (RESOURCES_START + "\n## v2 resources\n\n"
                      + "One short page per resource: what it returns, its main parameters, tier limits, "
                      + "one example call and one example response. Read the one you need instead of the whole catalog.\n\n"
                      + "\n".join(resource_lines) + "\n" + RESOURCES_END)
    if RESOURCES_START in index:
        index = (index[:index.index(RESOURCES_START)] + resource_block
                 + index[index.index(RESOURCES_END) + len(RESOURCES_END):])
    else:
        index = index.replace(start, resource_block + "\n\n" + start)
    files["llms.txt"] = index
    return files, groups


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    files, groups = artifacts()
    docs_path = ROOT / "docs.json"
    docs = json.loads(docs_path.read_text())
    nav = docs["navigation"]["tabs"][0]["groups"]
    operation_group = {"group": "Browse operations", "pages": groups}
    existing = next((g for g in nav if g["group"] == "Browse operations"), None)
    resources = resource_group()
    existing_resources = next((g for g in nav if g["group"] == RESOURCES_GROUP), None)
    if args.check:
        stale = [path for path, text in files.items() if not (ROOT / path).exists() or (ROOT / path).read_text() != text]
        if existing != operation_group:
            stale.append("docs.json operation navigation")
        if existing_resources != resources:
            stale.append("docs.json resource navigation")
        if stale:
            raise SystemExit("Stale generated operation docs: " + ", ".join(stale))
    else:
        for path, text in files.items():
            target = ROOT / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        if existing:
            nav[nav.index(existing)] = operation_group
        else:
            nav.insert(len(nav) - 1, operation_group)
        if existing_resources:
            nav[nav.index(existing_resources)] = resources
        else:
            nav.insert(nav.index(operation_group), resources)
        docs_path.write_text(json.dumps(docs, indent=2) + "\n")
    print(f"Checked {len(files)} generated files" if args.check else f"Wrote {len(files)} generated files")


if __name__ == "__main__":
    main()

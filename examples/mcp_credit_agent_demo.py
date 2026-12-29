#!/usr/bin/env python3
"""Discover MCP v2 tools and collect bounded FIDC review leads over REST v2.

Use --offline to validate the installed operation definitions without any
network or credentials. Live reads require SILO_TOKEN from a signed-in user.
A screen supplies review leads only. Every reported count has a date window.
"""

from __future__ import annotations

import argparse
from calendar import monthrange
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk"))
from silo_client import DEFAULT_ANON_KEY, DEFAULT_URL, SiloClient, SiloError
from silo_client.v2 import OPERATIONS

MCP_URL = DEFAULT_URL + "/functions/v1/silo-mcp-v2"
TOOLS = {"silo_coverage", "silo_screens", "silo_fidc", "silo_events"}
CATALOG = "coverage/catalog"
SCREEN = "screens/delinquency-drivers"
TRANCHES = "fidc/tranches"
EVENTS = "events/restatements"
FILTERS = {"driver": "consistent_worsening", "min_delta_brl": 100_000_000, "min_delta_pp": 5}


def check_contract() -> list[str]:
    required = {CATALOG: set(), SCREEN: set(FILTERS),
                TRANCHES: {"cnpj", "from", "to"}, EVENTS: {"cnpj", "from", "to"}}
    for name, fields in required.items():
        operation = OPERATIONS.get(name)
        if not operation or operation["method"] != "GET" or fields - {p["name"] for p in operation["parameters"]}:
            raise ValueError(f"Missing operation or parameters for {name}")
    return sorted(required)


def discover_tools() -> int:
    # Discovery is public. No user credential is sent to the MCP endpoint.
    response = httpx.post(
        MCP_URL, headers={"Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1, "params": {}},
        timeout=30, follow_redirects=False,
    )
    response.raise_for_status()
    message = next((line[5:].strip() for line in response.text.splitlines()
                    if line.startswith("data:")), response.text)
    envelope = json.loads(message)
    names = [tool["name"] for tool in envelope["result"]["tools"]]
    if (envelope.get("id") != 1 or envelope.get("error") or
            len(set(names)) != len(names) or not TOOLS.issubset(names)):
        raise ValueError("Unexpected MCP v2 tool list")
    return len(names)


def run_live_demo(token: str, max_funds: int = 3, restatement_days: int = 3) -> dict:
    token = token.strip()
    if not token or token.startswith(("silo_int_", "sb_")):
        raise ValueError("A signed-in user SILO_TOKEN is required")
    if not 1 <= max_funds <= 10 or not 1 <= restatement_days <= 7:
        raise ValueError("Choose 1–10 leads and 1–7 days")
    paths = check_contract()
    tool_count = discover_tools()
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    window = {"from": (today - timedelta(days=restatement_days - 1)).isoformat(), "to": today.isoformat()}
    with SiloClient(url=DEFAULT_URL, key=DEFAULT_ANON_KEY, token=token, retries=0) as silo:
        catalog = silo.v2.get(CATALOG, details=True)
        tier = catalog.meta["tier"]
        if tier not in ("signed_in", "pro") or catalog.incomplete or len(catalog.data) != 1:
            raise ValueError("Incomplete or unsigned catalog")

        def read(path, **query):
            result = silo.v2.get(path, **query).collect(max_pages=3)
            if result.incomplete or result.meta["tier"] != tier:
                raise ValueError("Incomplete result or access tier changed")
            return result.data

        screen = read(SCREEN, **FILTERS)
        leads = []
        for row in screen[:max_funds]:
            cnpj = row["cnpj"]
            if not isinstance(cnpj, str) or not re.fullmatch(r"[0-9]{14}", cnpj):
                raise ValueError("Missing or invalid fund identifier")
            # Use the actual month present in the screen, even when it lags today.
            period = datetime.strptime(row["last_month"], "%Y-%m-%d").date()
            month = {"from": period.replace(day=1).isoformat(),
                     "to": period.replace(day=monthrange(period.year, period.month)[1]).isoformat()}
            tranches = read(TRANCHES, cnpj=cnpj, **month)
            events = read(EVENTS, cnpj=cnpj, **window)
            leads.append({
                "cnpj": cnpj, "fund_name": row["fund_name"], "driver": row["driver"],
                "delta_pp": row["delta_pp"], "tranche_window": month,
                "tranche_rows": len(tranches), "restatement_rows": len(events),
            })
        return {"mode": "live", "operations": paths, "tools": tool_count,
                "catalog_version": catalog.data[0]["version"], "tier": tier,
                "filters": FILTERS, "screen_rows": len(screen),
                "restatement_window": window, "review_leads": leads}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Check local operation definitions only")
    parser.add_argument("--max-funds", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--restatement-days", type=int, choices=range(1, 8), default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.offline:
            report = {"mode": "offline", "operations": check_contract()}
        else:
            report = run_live_demo(os.getenv("SILO_TOKEN", ""), args.max_funds, args.restatement_days)
    except (SiloError, httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        # Never copy credentials, response bodies or partial rows into logs.
        status = exc.status if isinstance(exc, SiloError) else type(exc).__name__
        print(f"Demo stopped ({status}). Check SILO_TOKEN and v2 availability.", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    elif args.offline:
        print("Verified local GET operations — " + ", ".join(report["operations"]))
    else:
        print(f"Catalog {report['catalog_version']} · {report['tools']} MCP tools · {report['screen_rows']} matches")
        window = report["restatement_window"]
        print(f"Restatements {window['from']} through {window['to']}. Review leads only.")
        for lead in report["review_leads"]:
            print(f"{lead['cnpj']} · {lead['fund_name']} · {lead['delta_pp']} pp · "
                  f"{lead['tranche_rows']} tranche rows through {lead['tranche_window']['to']} · "
                  f"{lead['restatement_rows']} restatement rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

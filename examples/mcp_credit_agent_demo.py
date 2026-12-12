#!/usr/bin/env python3
"""Read-only bounded credit-surveillance demo against SILO-BZ silo-mcp & api.*.

Demonstrates SILO-BZ's core Applied-AI architecture:
  1. Contract discovery via ``silo-mcp`` (JSON-RPC ``tools/list``) and ``api.catalog()``.
  2. Hard 1,000-row cap enforcement (SQLSTATE ``22023`` refusal — never silent truncation).
  3. Bounded, source-traced FIDC credit surveillance (delinquency drivers,
     tranche structure, and narrow-window FNET restatements) preserving ``NULL``
     and strictly framing every flag as a ``review_lead`` (never an allegation).
  4. Credential/URI redaction via ``safe_tool_error()``.

Usage:
    .venv/bin/python examples/mcp_credit_agent_demo.py
    .venv/bin/python examples/mcp_credit_agent_demo.py --offline
    .venv/bin/python examples/mcp_credit_agent_demo.py --json
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
import sys
from typing import Any, Mapping, Sequence

import requests

BRT = timezone(timedelta(hours=-3))
ROW_CAP: int = 1000
MAX_RESTATEMENT_WINDOW_DAYS: int = 7

DEFAULT_REST_URL = "https://zcjbtpxuhdekpwcxmepn.supabase.co/rest/v1"
DEFAULT_MCP_URL = "https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-mcp"
DEFAULT_PUBLISHABLE_KEY = "sb_publishable__yfFQsykAglrvc9GS6_PYw_B24ex437"

REVIEW_LEAD_DISCLAIMER = (
    "Review lead only — deterministic statistical/structural signal derived from "
    "public regulatory filings for analyst verification; never an allegation or rating."
)


class RowCapExceededError(ValueError):
    """Raised when a response exceeds SILO-BZ's 1,000-row hard cap (SQLSTATE 22023)."""

    sqlstate: str = "22023"

    def __init__(self, endpoint: str, row_count: int, cap: int = ROW_CAP) -> None:
        self.endpoint = endpoint
        self.row_count = row_count
        self.cap = cap
        super().__init__(
            f"{endpoint}: exceeded hard cap of {cap} rows (received {row_count}; "
            f"SQLSTATE {self.sqlstate}). Narrow filters — SILO-BZ never trims silently."
        )


def assert_row_cap(rows: Sequence[Any], endpoint: str, cap: int = ROW_CAP) -> list[Any]:
    """Enforce the 1,000-row hard cap; refuse rather than truncate."""
    if len(rows) > cap:
        raise RowCapExceededError(endpoint=endpoint, row_count=len(rows), cap=cap)
    return list(rows)


def safe_tool_error(exc: Exception, secrets: tuple[str | None, ...] = ()) -> dict[str, Any]:
    """Sanitize any exception for agent/MCP output without leaking credentials or URIs."""
    msg = str(exc)
    env_secrets = (
        os.environ.get("SILO_ANON_KEY"),
        os.environ.get("POSTGRES_URL"),
        os.environ.get("SILO_API_DATABASE_URL"),
        os.environ.get("OPENAI_API_KEY"),
        os.environ.get("SUPABASE_ACCESS_TOKEN"),
    )
    for secret in (*secrets, *env_secrets):
        if secret:
            msg = msg.replace(secret, "[redacted]")
    msg = re.sub(r"postgres(?:ql)?://\S+", "[redacted-db-uri]", msg, flags=re.IGNORECASE)
    msg = re.sub(r"sb_(?:publishable|secret)_[A-Za-z0-9_-]+", "[redacted-key]", msg)
    msg = re.sub(r"sk-[A-Za-z0-9_-]+", "[redacted-key]", msg)
    msg = re.sub(r"(?i)Bearer\s+\S+", "Bearer [redacted]", msg)
    msg = re.sub(
        r"(?i)(?:apikey|authorization|token|password|secret)\s*[:=]\s*\S+",
        "[redacted-credential]",
        msg,
    )
    msg = re.sub(r"https?://\S+", "[redacted-url]", msg)
    return {
        "error": type(exc).__name__,
        "sqlstate": getattr(exc, "sqlstate", None),
        "message": msg[:280],
    }


def _now_utc3_iso() -> tuple[str, str]:
    now_utc = datetime.now(timezone.utc)
    now_brt = now_utc.astimezone(BRT)
    return (
        now_brt.strftime("%Y-%m-%d %H:%M:%S UTC-3"),
        now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _offline_fixture_report() -> dict[str, Any]:
    """Deterministic offline fixture mirroring live SILO-BZ api.* / silo-mcp responses."""
    ts_brt, ts_utc = _now_utc3_iso()
    sample_cap_error = safe_tool_error(
        RowCapExceededError(endpoint="api.screen_delinquency_drivers", row_count=1001)
    )
    return {
        "mode": "offline_fixture",
        "executed_at_utc3": ts_brt,
        "executed_at_utc": ts_utc,
        "disclaimer": REVIEW_LEAD_DISCLAIMER,
        "discovery": {
            "silo_mcp_tools_count": 100,
            "catalog_version": "97",
            "required_tools_present": [
                "catalog",
                "coverage",
                "screen_delinquency_drivers",
                "fidc_tranches",
                "fund_restatements",
            ],
        },
        "row_cap_guard_demo": {
            "endpoint": "api.screen_delinquency_drivers",
            "unfiltered_call_refused": True,
            "sqlstate": sample_cap_error["sqlstate"],
            "sanitized_error": sample_cap_error,
        },
        "bounded_credit_review": {
            "query": {
                "rpc": "api.screen_delinquency_drivers",
                "params": {
                    "p_driver": "consistent_worsening",
                    "p_min_delta_brl": 100_000_000,
                    "p_min_delta_pp": 5.0,
                },
                "restatement_window_days": 3,
            },
            "row_count": 2,
            "review_leads": [
                {
                    "framing": "review_lead",
                    "cnpj": "53300525000109",
                    "fund_name": "IBCB-AF01 FUNDO DE INVESTIMENTO EM DIREITOS CREDITÓRIOS",
                    "period": "2026-10-31",
                    "nav_brl": 1221506987.45,
                    "delinquency_pct": 90.43,
                    "delta_pp": 86.18,
                    "driver": "consistent_worsening",
                    "tranche_rows": 2,
                    "recent_restatements": 1,
                    "latest_restatement": {
                        "fnet_id": 1166127,
                        "previous_fnet_id": 1159254,
                        "modalidade": "RE",
                        "n_fields_changed": 25,
                    },
                    "provenance": [
                        "api.screen_delinquency_drivers",
                        "api.fidc_tranches",
                        "api.fund_restatements",
                    ],
                },
                {
                    "framing": "review_lead",
                    "cnpj": "61157943000117",
                    "fund_name": "JEITTO FUNDO DE INVESTIMENTO EM DIREITOS CREDITÓRIOS GUARDIAN",
                    "period": "2026-10-31",
                    "nav_brl": 371729567.50,
                    "delinquency_pct": 118.48,
                    "delta_pp": 118.48,
                    "driver": "consistent_worsening",
                    "tranche_rows": 3,
                    "recent_restatements": 1,
                    "latest_restatement": {
                        "fnet_id": 1294603,
                        "previous_fnet_id": 1294573,
                        "modalidade": "RE",
                        "n_fields_changed": None,
                    },
                    "provenance": [
                        "api.screen_delinquency_drivers",
                        "api.fidc_tranches",
                        "api.fund_restatements",
                    ],
                },
            ],
        },
    }


def _mcp_list_tools(mcp_url: str, timeout: float = 20.0) -> list[str]:
    """Query silo-mcp Streamable HTTP JSON-RPC ``tools/list`` (read-only)."""
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    resp = requests.post(mcp_url, json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    text = resp.text.strip()
    # Streamable HTTP may return SSE (`data: {...}`) or plain JSON.
    if text.startswith("event:") or "data:" in text:
        data_lines = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
        body = json.loads(data_lines[-1])
    else:
        body = resp.json()
    tools = body.get("result", {}).get("tools", [])
    return [t["name"] for t in tools if isinstance(t, dict) and "name" in t]


def _postgrest_rpc(
    rest_url: str,
    apikey: str,
    rpc_name: str,
    params: Mapping[str, Any] | None = None,
    timeout: float = 25.0,
) -> tuple[int, Any]:
    """Call one read-only PostgREST ``api.*`` RPC over HTTP POST."""
    url = f"{rest_url.rstrip('/')}/rpc/{rpc_name}"
    headers = {
        "apikey": apikey,
        "Content-Type": "application/json",
        "Accept-Profile": "api",
        "Content-Profile": "api",
    }
    resp = requests.post(url, json=dict(params or {}), headers=headers, timeout=timeout)
    try:
        data = resp.json()
    except ValueError:
        data = {"raw": resp.text[:300]}
    return resp.status_code, data


def run_live_demo(
    rest_url: str,
    mcp_url: str,
    apikey: str,
    max_funds: int = 3,
    restatement_days: int = 3,
) -> dict[str, Any]:
    """Execute bounded, read-only discovery + credit review against live SILO-BZ."""
    if restatement_days < 1 or restatement_days > MAX_RESTATEMENT_WINDOW_DAYS:
        raise ValueError(f"restatement_days must be between 1 and {MAX_RESTATEMENT_WINDOW_DAYS}")

    ts_brt, ts_utc = _now_utc3_iso()

    # 1. Live MCP discovery + catalog version check
    mcp_tools = _mcp_list_tools(mcp_url)
    required_tools = [
        "catalog",
        "coverage",
        "screen_delinquency_drivers",
        "fidc_tranches",
        "fund_restatements",
    ]
    present_required = [name for name in required_tools if name in mcp_tools]

    cat_status, cat_body = _postgrest_rpc(rest_url, apikey, "catalog")
    if cat_status != 200 or not isinstance(cat_body, dict):
        raise RuntimeError(f"api.catalog returned HTTP {cat_status}")
    catalog_version = str(cat_body.get("version", "unknown"))

    # 2. Prove 1,000-row hard cap refusal (SQLSTATE 22023) live on unfiltered call
    cap_status, cap_body = _postgrest_rpc(rest_url, apikey, "screen_delinquency_drivers", {})
    cap_sqlstate = cap_body.get("code") if isinstance(cap_body, dict) else None
    cap_refused = cap_status == 400 and cap_sqlstate == "22023"
    cap_msg = (
        cap_body.get("message", "") if isinstance(cap_body, dict) else str(cap_body)
    )
    sanitized_cap = safe_tool_error(RuntimeError(cap_msg), secrets=(apikey,))
    sanitized_cap["sqlstate"] = cap_sqlstate

    # 3. Bounded FIDC delinquency-driver screen
    screen_params = {
        "p_driver": "consistent_worsening",
        "p_min_delta_brl": 100_000_000,
        "p_min_delta_pp": 5.0,
    }
    scr_status, scr_body = _postgrest_rpc(
        rest_url, apikey, "screen_delinquency_drivers", screen_params
    )
    if scr_status != 200 or not isinstance(scr_body, list):
        raise RuntimeError(f"api.screen_delinquency_drivers returned HTTP {scr_status}")
    screen_rows = assert_row_cap(scr_body, "api.screen_delinquency_drivers")

    # 4. Source-traced enrichment (tranches + CNPJ-scoped restatements) for top N funds
    leads: list[dict[str, Any]] = []
    for row in screen_rows[:max_funds]:
        cnpj = str(row.get("cnpj") or "").strip()
        if not cnpj:
            continue

        tr_status, tr_body = _postgrest_rpc(
            rest_url, apikey, "fidc_tranches", {"p_cnpj": cnpj}
        )
        tranche_rows = (
            assert_row_cap(tr_body, "api.fidc_tranches")
            if tr_status == 200 and isinstance(tr_body, list)
            else []
        )

        # CNPJ-filtered restatement lookup avoids 57014 timeouts
        rs_status, rs_body = _postgrest_rpc(
            rest_url, apikey, "fund_restatements", {"p_cnpj": cnpj}
        )
        restatement_rows = (
            assert_row_cap(rs_body, "api.fund_restatements")
            if rs_status == 200 and isinstance(rs_body, list)
            else []
        )
        latest_rs = restatement_rows[0] if restatement_rows else None

        leads.append(
            {
                "framing": "review_lead",
                "cnpj": cnpj,
                "fund_name": row.get("fund_name"),
                "period": row.get("last_month") or row.get("period") or row.get("latest_period"),
                "nav_brl": row.get("nav_end") if "nav_end" in row else row.get("nav"),
                "delinquency_pct": row.get("rate_end") if "rate_end" in row else row.get("delinquency_pct"),
                "delta_pp": row.get("delta_pp"),
                "driver": row.get("driver", "consistent_worsening"),
                "tranche_rows": len(tranche_rows),
                "recent_restatements": len(restatement_rows),
                "latest_restatement": (
                    {
                        "fnet_id": latest_rs.get("fnet_id"),
                        "previous_fnet_id": latest_rs.get("previous_fnet_id"),
                        "modalidade": latest_rs.get("modalidade"),
                        "n_fields_changed": latest_rs.get("n_fields_changed"),
                    }
                    if isinstance(latest_rs, dict)
                    else None
                ),
                "provenance": [
                    "api.screen_delinquency_drivers",
                    "api.fidc_tranches",
                    "api.fund_restatements",
                ],
            }
        )

    # 5. Narrow-window market-wide FNET restatement check (<=7d avoids 57014)
    end_d = date.today()
    start_d = end_d - timedelta(days=restatement_days)
    mw_status, mw_body = _postgrest_rpc(
        rest_url,
        apikey,
        "fund_restatements",
        {"p_from": start_d.isoformat(), "p_to": end_d.isoformat()},
    )
    market_restatement_count = (
        len(assert_row_cap(mw_body, "api.fund_restatements"))
        if mw_status == 200 and isinstance(mw_body, list)
        else None
    )

    return {
        "mode": "live_readonly",
        "executed_at_utc3": ts_brt,
        "executed_at_utc": ts_utc,
        "disclaimer": REVIEW_LEAD_DISCLAIMER,
        "discovery": {
            "silo_mcp_tools_count": len(mcp_tools),
            "catalog_version": catalog_version,
            "required_tools_present": present_required,
        },
        "row_cap_guard_demo": {
            "endpoint": "api.screen_delinquency_drivers",
            "unfiltered_call_refused": cap_refused,
            "http_status": cap_status,
            "sqlstate": cap_sqlstate,
            "sanitized_error": sanitized_cap,
        },
        "bounded_credit_review": {
            "query": {
                "rpc": "api.screen_delinquency_drivers",
                "params": screen_params,
                "restatement_window_days": restatement_days,
            },
            "row_count": len(screen_rows),
            "market_wide_restatements_in_window": market_restatement_count,
            "review_leads": leads,
        },
    }


def _print_summary(report: Mapping[str, Any]) -> None:
    disc = report["discovery"]
    cap = report["row_cap_guard_demo"]
    rev = report["bounded_credit_review"]
    print(f"SILO-BZ Bounded Credit Agent Demo ({report['mode']})")
    print(f"Executed: {report['executed_at_utc3']} ({report['executed_at_utc']})")
    print(f"Notice:   {report['disclaimer']}")
    print()
    print(
        f"[1/3] Discovery: silo-mcp={disc['silo_mcp_tools_count']} tools | "
        f"api.catalog=v{disc['catalog_version']} | "
        f"required_present={len(disc['required_tools_present'])}/5"
    )
    print(
        f"[2/3] Row-Cap Guard: unfiltered {cap['endpoint']} refused={cap['unfiltered_call_refused']} "
        f"(SQLSTATE {cap['sqlstate']})"
    )
    print(
        f"[3/3] Bounded Credit Review: {rev['row_count']} matching funds "
        f"(showing {len(rev['review_leads'])} review_lead records)"
    )
    for lead in rev["review_leads"]:
        rs = lead.get("latest_restatement")
        rs_txt = (
            f"FNET {rs['modalidade']} id={rs['fnet_id']} (fields_changed={rs['n_fields_changed']})"
            if rs
            else "none"
        )
        print(
            f"  - [{lead['framing']}] CNPJ={lead['cnpj']} | period={lead['period']} | "
            f"delinq={lead['delinquency_pct']} | delta_pp={lead['delta_pp']} | "
            f"tranches={lead['tranche_rows']} | restatements={lead['recent_restatements']} ({rs_txt})"
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bounded, read-only SILO-BZ silo-mcp & api.* credit surveillance demo."
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run against the deterministic offline fixture (no network).",
    )
    parser.add_argument(
        "--max-funds",
        type=int,
        default=3,
        help="Maximum FIDC review leads to enrich (default: 3).",
    )
    parser.add_argument(
        "--restatement-days",
        type=int,
        default=3,
        help="Market-wide FNET restatement window in days (1-7, default: 3).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON output instead of human-readable summary.",
    )
    args = parser.parse_args(argv)

    apikey = os.environ.get("SILO_ANON_KEY", DEFAULT_PUBLISHABLE_KEY)
    rest_url = os.environ.get("SILO_URL", DEFAULT_REST_URL)
    mcp_url = os.environ.get("SILO_MCP_URL", DEFAULT_MCP_URL)

    try:
        if args.offline:
            report = _offline_fixture_report()
        else:
            report = run_live_demo(
                rest_url=rest_url,
                mcp_url=mcp_url,
                apikey=apikey,
                max_funds=max(1, min(args.max_funds, 10)),
                restatement_days=args.restatement_days,
            )
    except Exception as exc:
        err = safe_tool_error(exc, secrets=(apikey,))
        print(json.dumps(err, indent=2, ensure_ascii=False), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        _print_summary(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

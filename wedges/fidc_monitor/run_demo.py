"""Runnable demo CLI for Wedge A: FIDC Delinquency, Subordination & Restatement Monitor.

Supports two modes:
1. Live read-only mode (default): queries live SILO-BZ PostgREST ``api.*`` RPCs
   with narrow windows / ``p_cnpj`` filtering (avoiding 57014 timeouts).
2. ``--offline`` mode: runs against deterministic local fixtures with zero network I/O.

Writes ``wedges/fidc_monitor/SAMPLE_OUTPUT.md`` (or ``--output``) with the exact
command executed, UTC-3 timestamp (and UTC in parentheses), and observed output.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any, Mapping

from wedges.fidc_monitor.api import (
    FidcCreditMonitorService,
    MonitorQuery,
    MonitorResponse,
    SiloReadOnlyClient,
    assert_row_cap,
    safe_tool_error,
)

DEFAULT_OUTPUT_PATH = Path("wedges/fidc_monitor/SAMPLE_OUTPUT.md")


class OfflineFixtureClient:
    """Deterministic in-memory RPC transport for offline demo and unit tests."""

    SAMPLE_CNPJ = "12345678000195"

    def call_rpc(self, fn_name: str, payload: Mapping[str, Any]) -> list[dict[str, Any]]:
        if fn_name == "screen_delinquency_drivers":
            rows = [
                {
                    "cnpj": self.SAMPLE_CNPJ,
                    "fund_name": "FIDC EXEMPLO CREDITO CORPORATIVO MULTISSETORIAL",
                    "last_month": "2026-10-31",
                    "nav_end": 185_400_000.0,
                    "rate_end": 14.8,
                    "delta_pp": 6.2,
                    "driver": payload.get("p_driver", "consistent_worsening"),
                }
            ]
            return assert_row_cap(rows, f"api.{fn_name}")

        if fn_name == "fidc_tranches":
            # 14 months of senior + subordinate tranches showing cushion erosion
            # and consecutive flat senior quota values (stale pricing lead).
            rows = []
            months = [
                "2025-09-30", "2025-10-31", "2025-11-30", "2025-12-31",
                "2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30",
                "2026-05-31", "2026-06-30", "2026-07-31", "2026-08-31",
                "2026-09-30", "2026-10-31",
            ]
            sub_quotas_list = [
                45_000, 44_800, 44_500, 44_000,
                43_500, 43_000, 42_000, 40_500,
                39_000, 36_000, 33_000, 30_000,
                28_000, 19_000,
            ]
            senior_quota_vals = [
                1000.0, 1009.0, 1018.5, 1028.4,
                1038.6, 1049.1, 1060.0, 1071.2,
                1082.8, 1094.7, 1100.0, 1100.0,
                1100.0, 1100.0,
            ]
            for period, sub_q, sen_val in zip(months, sub_quotas_list, senior_quota_vals):
                rows.append(
                    {
                        "cnpj": self.SAMPLE_CNPJ,
                        "period": period,
                        "classe_serie": "Subclasse Senior 1",
                        "quotas": 150_000.0,
                        "quota_value": sen_val,
                        "return_month": 0.95,
                    }
                )
                rows.append(
                    {
                        "cnpj": self.SAMPLE_CNPJ,
                        "period": period,
                        "classe_serie": "Subclasse Subordinada Junior",
                        "quotas": float(sub_q),
                        "quota_value": 1000.0,
                        "return_month": -1.2,
                    }
                )
            return assert_row_cap(rows, f"api.{fn_name}")

        if fn_name == "fidc_sacados":
            rows = [
                {"cnpj": self.SAMPLE_CNPJ, "period": "2026-10-31", "seq": 1, "valor": 62_000_000.0},
                {"cnpj": self.SAMPLE_CNPJ, "period": "2026-10-31", "seq": 2, "valor": 28_000_000.0},
                {"cnpj": self.SAMPLE_CNPJ, "period": "2026-10-31", "seq": 3, "valor": 15_000_000.0},
                {"cnpj": self.SAMPLE_CNPJ, "period": "2026-10-31", "seq": 4, "valor": 10_000_000.0},
                {"cnpj": self.SAMPLE_CNPJ, "period": "2026-10-31", "seq": 5, "valor": 5_000_000.0},
            ]
            return assert_row_cap(rows, f"api.{fn_name}")

        if fn_name == "fund_restatements":
            rows = [
                {
                    "fnet_id": 990102,
                    "previous_fnet_id": 985001,
                    "cnpj": self.SAMPLE_CNPJ,
                    "fund_name": "FIDC EXEMPLO CREDITO CORPORATIVO MULTISSETORIAL",
                    "tipo_documento": "Informe Mensal Estruturado",
                    "reference_raw": "09/2026",
                    "reference_date": "2026-09-01",
                    "versao": 2,
                    "modalidade": "RC",
                    "delivered_at": "2026-11-18T14:22:00",
                    "lag_days": 27,
                    "n_fields_changed": 4,
                    "diff_status": "compared",
                }
            ]
            return assert_row_cap(rows, f"api.{fn_name}")

        return []


def _fmt_num(val: float | None, suffix: str = "") -> str:
    if val is None:
        return "NULL"
    return f"{val:,.2f}{suffix}"


def render_markdown_report(response: MonitorResponse, command_line: str) -> str:
    lines: list[str] = [
        "# Wedge A: FIDC Delinquency, Subordination & Restatement Monitor — Sample Output",
        "",
        f"**Executed:** `{response.generated_at_utc3}` (`{response.generated_at_utc}`)  ",
        f"**Mode:** `{response.mode}`  ",
        f"**Row Cap Enforced:** `{response.row_cap}` rows (SQLSTATE `22023` refusal, never silent truncation)  ",
        f"**Command:** `{command_line}`  ",
        "",
        f"> **Compliance Framing:** {response.disclaimer}",
        "",
        "## Evaluated Funds Summary",
        "",
        "| CNPJ | Latest Period | NAV (BRL) | Delinquency % | Delta (pp) | Subordination % | Sacado HHI | Top-1 % | Restatements | Review Leads |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    if not response.results:
        lines.append("| *(no matching funds returned)* | — | — | — | — | — | — | — | 0 | 0 |")
    else:
        for res in response.results:
            nav_str = _fmt_num(res.nav_brl)
            delinq_str = _fmt_num(res.delinquency_pct, "%")
            delta_str = _fmt_num(res.delinquency_delta_pp, " pp")
            sub_str = _fmt_num(res.subordination_ratio_pct, "%")
            hhi_str = f"{res.sacado_hhi:.4f}" if res.sacado_hhi is not None else "NULL"
            top1_str = _fmt_num(res.sacado_top1_pct, "%")
            lines.append(
                f"| `{res.cnpj}` | `{res.latest_period or 'NULL'}` | {nav_str} | "
                f"{delinq_str} | {delta_str} | {sub_str} | {hhi_str} | {top1_str} | "
                f"{len(res.restatements)} | {len(res.review_leads)} |"
            )

    lines.extend(["", "## Review Leads Detail", ""])
    any_leads = False
    for res in response.results:
        if not res.review_leads:
            continue
        any_leads = True
        label = f"`{res.cnpj}`" + (f" — {res.fund_name}" if res.fund_name else "")
        lines.append(f"### {label}")
        lines.append("")
        for lead in res.review_leads:
            lines.append(
                f"- **[{lead.severity}] `{lead.signal_id}`** (`framing={lead.framing}`, period=`{lead.period or 'NULL'}`): {lead.title}"
            )
            lines.append(f"  - *Evidence:* `{json.dumps(lead.evidence, sort_keys=True)}`")
            lines.append(f"  - *Attribution:* {lead.attribution}")
            lines.append(f"  - *Caveat:* {lead.caveats[0] if lead.caveats else 'N/A'}")
        lines.append("")

    if not any_leads:
        lines.append("No review leads crossed configured thresholds for the selected funds.")
        lines.append("")

    lines.extend(
        [
            "## Recent Market-Wide FIDC FNET Restatements (Narrow Window)",
            "",
            "| FNET ID | Prev ID | CNPJ | Modalidade | Versao | Reference | Lag (days) | Fields Changed | Diff Status |",
            "|---:|---:|---|---|---:|---|---:|---:|---|",
        ]
    )
    if not response.restatement_window_sample:
        lines.append("| — | — | *(none in window)* | — | — | — | — | — | — |")
    else:
        for ev in response.restatement_window_sample[:10]:
            lines.append(
                f"| `{ev.fnet_id}` | `{ev.previous_fnet_id if ev.previous_fnet_id is not None else 'NULL'}` | "
                f"`{ev.cnpj or 'NULL'}` | `{ev.modalidade or 'NULL'}` | "
                f"{ev.versao if ev.versao is not None else 'NULL'} | "
                f"`{ev.reference_raw or 'NULL'}` | "
                f"{ev.lag_days if ev.lag_days is not None else 'NULL'} | "
                f"{ev.n_fields_changed if ev.n_fields_changed is not None else 'NULL'} | "
                f"`{ev.diff_status or 'NULL'}` |"
            )

    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run Wedge A: FIDC Delinquency, Subordination & Restatement Monitor."
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run against deterministic local fixtures without network access.",
    )
    parser.add_argument(
        "--cnpj",
        default=None,
        help="Optional 14-digit FIDC CNPJ to evaluate directly.",
    )
    parser.add_argument(
        "--max-funds",
        type=int,
        default=5,
        help="Maximum number of screened funds to evaluate (1..25).",
    )
    parser.add_argument(
        "--restatement-days",
        type=int,
        default=3,
        help="Narrow market-wide FNET restatement lookback window in days (1..7).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=(
            "Markdown output file path. Defaults to wedges/fidc_monitor/SAMPLE_OUTPUT.md "
            "in live mode; in --offline mode, skips writing a file unless explicitly set."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="emit_json",
        help="Also print structured JSON response to stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    query = MonitorQuery(
        cnpj=args.cnpj,
        max_funds=args.max_funds,
        restatement_window_days=args.restatement_days,
    )

    if args.offline:
        client = OfflineFixtureClient()
        mode = "offline_fixture"
        fixed_now = datetime(2026, 12, 11, 2, 40, 0, tzinfo=timezone.utc)
    else:
        client = SiloReadOnlyClient()
        mode = "live_readonly"
        fixed_now = None

    service = FidcCreditMonitorService(client)
    try:
        response = service.run(query, mode=mode, now_utc=fixed_now)
    except Exception as exc:
        err = safe_tool_error(exc)
        print(json.dumps(err, indent=2), file=sys.stderr)
        return 1

    cmd_display = ".venv/bin/python -m wedges.fidc_monitor.run_demo" + (
        " " + " ".join(argv) if argv else (" " + " ".join(sys.argv[1:]) if sys.argv[1:] else "")
    )
    output_path: Path | None = args.output
    if output_path is None and not args.offline:
        output_path = DEFAULT_OUTPUT_PATH

    if output_path is not None:
        md = render_markdown_report(response, cmd_display.strip())
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(md, encoding="utf-8")

    if args.emit_json:
        print(response.model_dump_json(indent=2))
    else:
        out_label = str(output_path) if output_path is not None else "stdout-only"
        print(
            f"[wedge-a] mode={response.mode} funds={response.funds_evaluated} "
            f"leads={response.leads_total} restatements={len(response.restatement_window_sample)} "
            f"output={out_label}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

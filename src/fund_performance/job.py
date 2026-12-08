"""Monthly fund performance job (#1286 step 4): read inputs, run the method,
write the result tables of migration 95.

    python -m src.fund_performance.job                 # end = two months ago
    python -m src.fund_performance.job --end 2026-09 --sims 200

One cvm_ingest_log row (entity fund_perf, doc_type results). The run's rows
carry its run_id; fund_perf_run.status turns 'complete' only after every table
is written, so a reader never sees half a run. A failed input raises.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from src.fund_performance import build as B
from src.fund_performance import inputs as I
from src.pipeline import ingest_log
from src.store.pg_client import get_pg_client, upsert_rows

logger = logging.getLogger(__name__)

LOG_ENTITY, LOG_DOC = "fund_perf", "results"
DEFAULT_START = pd.Period("2005-01", "M")
# CVM republishes the latest months while late filers arrive: two months back
# is the notebooks' default end.
DEFAULT_LAG_MONTHS = 2


def default_end(today: datetime | None = None) -> pd.Period:
    today = today or datetime.now(ZoneInfo("America/Sao_Paulo"))
    return pd.Period(today.strftime("%Y-%m"), "M") - DEFAULT_LAG_MONTHS


def _clean(v: Any) -> Any:
    """NaN and numpy scalars -> plain Python (NULL stays NULL)."""
    if v is None:
        return None
    if isinstance(v, pd.Period):
        return v.to_timestamp().date()
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def _records(df: pd.DataFrame, run_id: str, cols: list[str]) -> list[dict]:
    out = []
    for row in df[cols].itertuples(index=False, name=None):
        rec = {"run_id": run_id}
        rec.update({c: _clean(v) for c, v in zip(cols, row)})
        out.append(rec)
    return out


def _span(index) -> dict:
    idx = [p for p in index if pd.notna(p)]
    return {"first": str(min(idx)), "last": str(max(idx))} if idx else {"first": None, "last": None}


def compute(client: Any, start: pd.Period, end: pd.Period, params: B.Params):
    """Read every input and run the method. Returns the frames to store."""
    me = I.month_end_panel(client, start, end)
    hist = I.registry_history(client)
    snap = I.registro_snapshot(client)
    bench = I.benchmarks(client, start, end)
    nefin = I.nefin_factors(client)
    tesouro = I.tesouro_prices(client)

    cls, ret_stats = B.class_months(me)
    cls, fee_stats = B.attach_registry(cls, hist, snap)
    cls = B.apply_entry(cls, bench, params)
    strategy = B.strategies(cls, bench)
    panel = B.pooled_panel(cls, strategy)
    member = B.members(cls, strategy)
    factors = B.factors_frame(nefin, tesouro, bench).loc[start:end]

    panel["bench_ret"] = [bench.at[m, b] if isinstance(b, str) and b in bench else math.nan
                          for m, b in zip(panel["month"], panel["benchmark"])]
    scorecard = B.scorecards(panel, bench, end)
    trailing = B.trailing(panel, bench, end)
    alpha, summary = B.alphas(panel, factors, params)

    notes = []
    for category, (model, cols, _) in B.ALPHA_MODELS.items():
        if summary.empty or category not in set(summary["category"]):
            months = int(factors[cols].dropna().shape[0])
            notes.append(f"{model} ({category}) not fitted: {months} complete factor months, "
                         f"needs {params.min_obs}")
    inputs = {
        "quotas": _span(me["month"].unique()),
        "benchmarks": _span(bench.dropna(how="all").index),
        "nefin": _span(nefin.dropna(how="all").index),
        "tesouro": {"first": str(tesouro["date"].min().date()), "last": str(tesouro["date"].max().date())},
        "returns": ret_stats, "fees": fee_stats,
    }
    return {"member": member, "panel": panel, "scorecard": scorecard, "trailing": trailing, "alpha": alpha,
            "summary": summary, "inputs": inputs, "notes": notes,
            "n_classes": int(cls["fund_id"].nunique()), "n_strategies": int(panel["fund_id"].nunique())}


PANEL_COLS = ["strategy_id", "month", "ret", "bench_ret", "pl", "prev_pl", "pl_real", "holders",
              "inflow", "outflow", "n_members", "category", "benchmark", "declared_benchmark",
              "name", "gestor", "taxa_adm", "taxa_perfm", "class_source"]
MEMBER_COLS = ["cnpj", "strategy_id", "entry_month", "last_month", "entry_category"]
SCORECARD_COLS = ["category", "horizon_y", "benchmark_kind", "fee_basis", "start_month", "end_month",
                  "n_start", "pct_underperform", "survivorship", "style_consistency",
                  "funds_with_missing_months", "benchmark", "benchmark_ann", "ew_ann", "aw_ann",
                  "q75", "q50", "q25"]
TRAILING_COLS = ["strategy_id", "horizon_y", "category", "benchmark", "ret_ann", "bench_ann",
                 "excess_ann", "rank", "n_ranked"]
ALPHA_COLS = ["strategy_id", "model", "category", "n_months", "alpha_m", "alpha_ann", "t_alpha_nw",
              "p_alpha", "r2", "bh_skilled", "betas"]
SUMMARY_COLS = ["category", "model", "n_funds", "pi0_zero_alpha", "pi_plus_skilled",
                "pi_minus_unskilled", "fdr_plus", "median_alpha_ann", "bootstrap", "n_sims"]


def store(client: Any, run_id: str, res: dict) -> int:
    """Write one run's rows (upserts keyed on run_id). Returns rows written."""
    panel = res["panel"].rename(columns={"fund_id": "strategy_id"})
    sc = res["scorecard"].copy()
    sc["start_month"] = sc["start"].map(lambda s: pd.Period(s, "M"))
    sc["end_month"] = sc["end"].map(lambda s: pd.Period(s, "M"))
    alpha, summary = res["alpha"].copy(), res["summary"].copy()
    if not alpha.empty:
        alpha["betas"] = alpha["betas"].map(json.dumps)
    if not summary.empty:
        summary["bootstrap"] = summary["bootstrap"].map(json.dumps)
    n = 0
    n += upsert_rows(client, "fund_perf_member", _records(res["member"], run_id, MEMBER_COLS),
                     conflict_columns="run_id,cnpj")
    n += upsert_rows(client, "fund_perf_panel", _records(panel, run_id, PANEL_COLS),
                     conflict_columns="run_id,strategy_id,month")
    n += upsert_rows(client, "fund_perf_scorecard", _records(sc, run_id, SCORECARD_COLS),
                     conflict_columns="run_id,category,horizon_y,benchmark_kind,fee_basis")
    if not res["trailing"].empty:
        n += upsert_rows(client, "fund_perf_trailing", _records(res["trailing"], run_id, TRAILING_COLS),
                         conflict_columns="run_id,strategy_id,horizon_y")
    if not alpha.empty:
        n += upsert_rows(client, "fund_perf_alpha", _records(alpha, run_id, ALPHA_COLS),
                         conflict_columns="run_id,strategy_id,model")
    if not summary.empty:
        n += upsert_rows(client, "fund_perf_alpha_summary", _records(summary, run_id, SUMMARY_COLS),
                         conflict_columns="run_id,category,model")
    return n


def _run_row(run_id: str, start: pd.Period, end: pd.Period, status: str, **extra) -> dict:
    row = {"run_id": run_id, "method_version": B.METHOD_VERSION,
           "start_month": start.to_timestamp().date(), "end_month": end.to_timestamp().date(),
           "status": status, "inputs": json.dumps(extra.pop("inputs", {}))}
    row.update(extra)
    return row


async def run(start: pd.Period, end: pd.Period, params: B.Params, client: Any = None) -> int:
    client = client if client is not None else get_pg_client()
    run_id = str(uuid.uuid4())

    async def work():
        await asyncio.to_thread(upsert_rows, client, "fund_perf_run",
                                [_run_row(run_id, start, end, "running")], conflict_columns="run_id")
        res = await asyncio.to_thread(compute, client, start, end, params)
        n = await asyncio.to_thread(store, client, run_id, res)
        note = "; ".join(res["notes"]) or None
        await asyncio.to_thread(upsert_rows, client, "fund_perf_run", [_run_row(
            run_id, start, end, "complete", inputs=res["inputs"], notes=note,
            n_classes=res["n_classes"], n_strategies=res["n_strategies"])], conflict_columns="run_id")
        logger.info("fund performance run %s (%s..%s): %d rows; %s", run_id, start, end, n, note or "all models")
        return ingest_log.Outcome(n, "ok", note)

    return await ingest_log.audited(client, LOG_ENTITY, LOG_DOC, work,
                                    period_year=end.year, period_month=end.month, run_id=run_id)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default=str(DEFAULT_START), help="First month, YYYY-MM (default 2005-01)")
    ap.add_argument("--end", default=os.environ.get("FUNDPERF_END") or None,
                    help="Last month, YYYY-MM (default: two months before today, Brasília)")
    ap.add_argument("--sims", type=int, default=B.Params.n_sims, help="Bootstrap simulations (default 1000)")
    args = ap.parse_args(argv)
    if args.sims < 1:
        ap.error("--sims must be at least 1: the bootstrap needs one simulation")
    start = pd.Period(args.start, "M")
    end = pd.Period(args.end, "M") if args.end else default_end()
    if end < start:
        raise SystemExit(f"--end {end} is before --start {start}")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(run(start, end, B.Params(n_sims=args.sims)))


if __name__ == "__main__":
    main()

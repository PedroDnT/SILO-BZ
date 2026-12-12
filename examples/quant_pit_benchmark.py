#!/usr/bin/env python3
"""Reproducible point-in-time (PiT) FIDC credit analytics & revision-hashing benchmark.

Benchmarks three offline workloads on a deterministic synthetic dataset shaped
identically to SILO-BZ's CVM FIDC monthly tables (`cvm_fidc_mensal` +
`cvm_fidc_pit_revision` from migration 94):

1. SILO-BZ `ingest_fidc` PiT revision hashing & drift guards:
   Calls `assert_no_fidc_subclass_drift`, `assert_no_conflicting_key_collisions`,
   and `build_pit_revision_records` (canonical JSON + SHA-256 `payload_sha256`)
   across an initial ingest + a 15% restatement (`reapresentação`) pass.
2. Pure-Python stdlib PiT `as_of` snapshot resolution & delinquency analytics:
   Resolves the latest revision known on or before `as_of_ts` without lookahead
   bias, preserves `NULL` values (never zero-fills or forward-fills), and
   computes delinquency ratio + restatement deltas.
3. Vectorized Polars PiT `as_of` snapshot resolution & delinquency analytics:
   Same exact PiT semantics and null-preservation rules in Polars, verified for
   exact numerical parity against the pure-Python baseline.

Run from the repository root:
    .venv/bin/python examples/quant_pit_benchmark.py
"""
from __future__ import annotations

import argparse
import sys
import time
import tracemalloc
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

# Ensure repo root is on sys.path when executed as a script.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import polars as pl

from src.pipeline.ingest_fidc import (
    assert_no_conflicting_key_collisions,
    assert_no_fidc_subclass_drift,
    build_pit_revision_records,
)


def _make_valid_cnpj(seed: int) -> str:
    """Generate a syntactically valid 14-digit Brazilian CNPJ (deterministic)."""
    base12 = f"{10_000_000 + seed:08d}0001"
    digits = [int(ch) for ch in base12]
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    r1 = sum(d * w for d, w in zip(digits, w1)) % 11
    d1 = 0 if r1 < 2 else 11 - r1
    digits.append(d1)
    w2 = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    r2 = sum(d * w for d, w in zip(digits, w2)) % 11
    d2 = 0 if r2 < 2 else 11 - r2
    digits.append(d2)
    return "".join(str(d) for d in digits)


def generate_synthetic_fidc_revisions(
    n_funds: int = 1_000,
    n_months: int = 20,
    restatement_mod: int = 7,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], datetime]:
    """Build deterministic initial + restated FIDC monthly records.

    - ~5% of rows intentionally carry `vl_inadimpl = None` to verify strict
      NULL preservation (SILO-BZ data integrity rule: never zero-fill).
    - 1 in `restatement_mod` (~14.3%) of rows receive a later revision with
      modified `vl_inadimpl` and `vl_patrim_liq` arriving *after* `as_of_ts`
      (testing lookahead-bias prevention) or *before* `as_of_ts` (testing
      legitimate PiT revision pickup).
    """
    cnpjs = [_make_valid_cnpj(i) for i in range(n_funds)]
    start_year, start_month = 2025, 1
    periods: list[date] = []
    for m in range(n_months):
        y = start_year + (start_month - 1 + m) // 12
        mo = (start_month - 1 + m) % 12 + 1
        periods.append(date(y, mo, 1))

    initial_records: list[dict[str, Any]] = []
    restated_records: list[dict[str, Any]] = []

    t0 = datetime(2026, 8, 10, 6, 15, 0, tzinfo=timezone.utc)
    as_of_ts = datetime(2026, 9, 15, 12, 0, 0, tzinfo=timezone.utc)

    idx = 0
    for f_i, cnpj in enumerate(cnpjs):
        base_nav = Decimal("50000000.00") + Decimal(f_i * 250_000)
        for p_i, period in enumerate(periods):
            idx += 1
            nav = base_nav + Decimal(p_i * 100_000)
            vl_total = nav * Decimal("1.08")
            # Leave ~5% NULL to test NULL preservation
            vl_inadimpl = None if (idx % 20 == 0) else (vl_total * Decimal(f"0.0{(f_i + p_i) % 9 + 1}")).quantize(Decimal("0.01"))
            rec = {
                "cnpj": cnpj,
                "period": period,
                "vl_patrim_liq": nav,
                "vl_total": vl_total.quantize(Decimal("0.01")),
                "vl_inadimpl": vl_inadimpl,
                "nr_cotst": 10 + (f_i % 50),
            }
            initial_records.append(rec)

            if idx % restatement_mod == 0:
                # Half arrive before as_of_ts (visible PiT), half arrive after (must be excluded)
                revised_inadimpl = (
                    None
                    if vl_inadimpl is None
                    else (vl_inadimpl * Decimal("1.18")).quantize(Decimal("0.01"))
                )
                revised_nav = (nav * Decimal("0.985")).quantize(Decimal("0.01"))
                restated_records.append({
                    "cnpj": cnpj,
                    "period": period,
                    "vl_patrim_liq": revised_nav,
                    "vl_total": vl_total.quantize(Decimal("0.01")),
                    "vl_inadimpl": revised_inadimpl,
                    "nr_cotst": 10 + (f_i % 50),
                    "_ingested_at": (
                        t0 + timedelta(days=20)
                        if (idx // restatement_mod) % 2 == 0
                        else as_of_ts + timedelta(days=12)
                    ),
                })

    return initial_records, restated_records, as_of_ts


def bench_ingest_fidc_pit_hashing(
    initial_records: list[dict[str, Any]],
    restated_records: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Benchmark SILO-BZ drift guards + SHA-256 PiT revision record builder."""
    t0_ts = datetime(2026, 8, 10, 6, 15, 0, tzinfo=timezone.utc)
    restated_clean = [{k: v for k, v in r.items() if not k.startswith("_")} for r in restated_records]
    restated_ts = [r["_ingested_at"] for r in restated_records]

    tracemalloc.start()
    t_start = time.perf_counter()

    assert_no_fidc_subclass_drift(initial_records, dataset="fidc/mensal")
    assert_no_conflicting_key_collisions(
        initial_records, conflict_cols=("cnpj", "period"), dataset="fidc/mensal"
    )
    pit_initial = build_pit_revision_records(
        "cvm_fidc_mensal", initial_records, ingested_at=t0_ts
    )

    assert_no_fidc_subclass_drift(restated_clean, dataset="fidc/mensal")
    assert_no_conflicting_key_collisions(
        restated_clean, conflict_cols=("cnpj", "period"), dataset="fidc/mensal"
    )
    pit_restated = build_pit_revision_records(
        "cvm_fidc_mensal", restated_clean, ingested_at=t0_ts
    )
    for row, ts in zip(pit_restated, restated_ts):
        row["first_ingested_at"] = ts
        row["last_ingested_at"] = ts
    for row in pit_initial:
        row["first_ingested_at"] = t0_ts

    wall_s = time.perf_counter() - t_start
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # Verify distinct hashes for restated rows vs initial rows
    init_hashes = {(r["cnpj"], r["period"]): r["payload_sha256"] for r in pit_initial}
    changed_hashes = sum(
        1 for r in pit_restated if init_hashes[(r["cnpj"], r["period"])] != r["payload_sha256"]
    )
    all_revisions = pit_initial + pit_restated
    n_rows = len(all_revisions)

    metrics = {
        "stage": "ingest_fidc PiT hashing + drift guards",
        "rows": n_rows,
        "wall_s": wall_s,
        "rows_per_sec": n_rows / wall_s,
        "peak_py_mib": peak_bytes / (1024 * 1024),
        "changed_hashes": changed_hashes,
        "total_restated_candidates": len(pit_restated),
    }
    return metrics, all_revisions


def bench_python_stdlib_pit(
    revisions: list[dict[str, Any]],
    as_of_ts: datetime,
) -> tuple[dict[str, Any], dict[tuple[str, date], float | None]]:
    """Pure-Python PiT snapshot resolution + delinquency ratio (NULL-preserving)."""
    tracemalloc.start()
    t_start = time.perf_counter()

    latest: dict[tuple[str, date], dict[str, Any]] = {}
    for row in revisions:
        if row["first_ingested_at"] > as_of_ts:
            continue
        key = (row["cnpj"], row["period"])
        prev = latest.get(key)
        if prev is None or row["first_ingested_at"] > prev["first_ingested_at"]:
            latest[key] = row

    ratios: dict[tuple[str, date], float | None] = {}
    null_count = 0
    for key, row in latest.items():
        inad = row["vl_inadimpl"]
        tot = row["vl_total"]
        if inad is None or tot is None or tot == 0:
            ratios[key] = None
            null_count += 1
        else:
            ratios[key] = float(inad) / float(tot)

    wall_s = time.perf_counter() - t_start
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    metrics = {
        "stage": "Python stdlib PiT as_of + delinquency",
        "rows": len(revisions),
        "wall_s": wall_s,
        "rows_per_sec": len(revisions) / wall_s,
        "peak_py_mib": peak_bytes / (1024 * 1024),
        "snapshot_rows": len(ratios),
        "null_ratios": null_count,
    }
    return metrics, ratios


def bench_polars_pit(
    revisions: list[dict[str, Any]],
    as_of_ts: datetime,
) -> tuple[dict[str, Any], dict[str, Any], pl.DataFrame]:
    """Vectorized Polars PiT snapshot resolution + delinquency ratio (NULL-preserving).

    Reports both:
    - End-to-end (Python list -> Arrow DataFrame conversion + PiT query)
    - Query-only (already-materialized Arrow DataFrame -> PiT query)
    """
    col_data = {
        "cnpj": [r["cnpj"] for r in revisions],
        "period": [r["period"] for r in revisions],
        "first_ingested_at": [r["first_ingested_at"] for r in revisions],
        "vl_patrim_liq": [float(r["vl_patrim_liq"]) if r["vl_patrim_liq"] is not None else None for r in revisions],
        "vl_total": [float(r["vl_total"]) if r["vl_total"] is not None else None for r in revisions],
        "vl_inadimpl": [float(r["vl_inadimpl"]) if r["vl_inadimpl"] is not None else None for r in revisions],
    }

    def _run_query(frame: pl.DataFrame) -> pl.DataFrame:
        return (
            frame.filter(pl.col("first_ingested_at") <= as_of_ts)
            .sort(["cnpj", "period", "first_ingested_at"])
            .unique(subset=["cnpj", "period"], keep="last", maintain_order=False)
            .with_columns(
                pl.when(
                    pl.col("vl_inadimpl").is_null()
                    | pl.col("vl_total").is_null()
                    | (pl.col("vl_total") == 0)
                )
                .then(None)
                .otherwise(pl.col("vl_inadimpl") / pl.col("vl_total"))
                .alias("delinquency_ratio")
            )
        )

    # 1) End-to-end (including Python object -> Arrow conversion)
    tracemalloc.start()
    t_e2e_start = time.perf_counter()
    df = pl.DataFrame(col_data)
    pit_df = _run_query(df)
    wall_e2e = time.perf_counter() - t_e2e_start
    _, peak_e2e = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # 2) Query-only on already-materialized Arrow DataFrame (simulating Parquet/ADBC scan)
    tracemalloc.start()
    t_q_start = time.perf_counter()
    pit_df = _run_query(df)
    wall_q = time.perf_counter() - t_q_start
    _, peak_q = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    null_count = int(pit_df["delinquency_ratio"].null_count())
    m_e2e = {
        "stage": "Polars end-to-end (Python lists -> DF + PiT)",
        "rows": len(revisions),
        "wall_s": wall_e2e,
        "rows_per_sec": len(revisions) / wall_e2e,
        "peak_py_mib": peak_e2e / (1024 * 1024),
        "snapshot_rows": pit_df.height,
        "null_ratios": null_count,
    }
    m_q = {
        "stage": "Polars query-only (Arrow DF -> PiT as_of)",
        "rows": len(revisions),
        "wall_s": wall_q,
        "rows_per_sec": len(revisions) / wall_q,
        "peak_py_mib": peak_q / (1024 * 1024),
        "snapshot_rows": pit_df.height,
        "null_ratios": null_count,
    }
    return m_e2e, m_q, pit_df


def verify_exact_parity(
    py_ratios: dict[tuple[str, date], float | None],
    pl_df: pl.DataFrame,
) -> tuple[bool, float]:
    """Assert 100% parity (including exact NULL set) between stdlib and Polars."""
    assert len(py_ratios) == pl_df.height, f"Row mismatch: {len(py_ratios)} vs {pl_df.height}"
    max_abs_err = 0.0
    for cnpj, period, pl_val in zip(
        pl_df["cnpj"].to_list(),
        pl_df["period"].to_list(),
        pl_df["delinquency_ratio"].to_list(),
    ):
        py_val = py_ratios[(cnpj, period)]
        if py_val is None or pl_val is None:
            assert py_val is None and pl_val is None, f"NULL mismatch at {(cnpj, period)}"
        else:
            err = abs(py_val - pl_val)
            if err > max_abs_err:
                max_abs_err = err
    assert max_abs_err < 1e-12, f"Numeric drift exceeded 1e-12: {max_abs_err}"
    return True, max_abs_err


def main() -> None:
    parser = argparse.ArgumentParser(description="SILO-BZ PiT FIDC credit analytics benchmark")
    parser.add_argument("--funds", type=int, default=1_000, help="Number of synthetic FIDCs (default: 1000)")
    parser.add_argument("--months", type=int, default=20, help="Monthly periods per FIDC (default: 20)")
    args = parser.parse_args()

    initial_records, restated_records, as_of_ts = generate_synthetic_fidc_revisions(
        n_funds=args.funds, n_months=args.months
    )
    m_hash, revisions = bench_ingest_fidc_pit_hashing(initial_records, restated_records)
    m_py, py_ratios = bench_python_stdlib_pit(revisions, as_of_ts)
    m_pl_e2e, m_pl_q, pl_df = bench_polars_pit(revisions, as_of_ts)
    parity_ok, max_err = verify_exact_parity(py_ratios, pl_df)

    speedup_q = m_py["wall_s"] / m_pl_q["wall_s"] if m_pl_q["wall_s"] > 0 else float("inf")
    speedup_e2e = m_py["wall_s"] / m_pl_e2e["wall_s"] if m_pl_e2e["wall_s"] > 0 else float("inf")

    print(f"SILO-BZ Quant PiT Benchmark (Polars {pl.__version__}, Python {sys.version.split()[0]})")
    print(f"Dataset: {args.funds:,} FIDCs x {args.months} months = {len(initial_records):,} initial + {len(restated_records):,} restated = {len(revisions):,} revision rows")
    print(f"PiT cutoff (as_of_ts): {as_of_ts.isoformat()} | Distinct restated hashes: {m_hash['changed_hashes']:,}/{m_hash['total_restated_candidates']:,}")
    print(f"Parity check (Polars vs stdlib): PASS={parity_ok} | max_abs_err={max_err:.2e} | snapshot_rows={m_pl_q['snapshot_rows']:,} | NULL_preserved={m_pl_q['null_ratios']:,}")
    print()
    print("| Stage | Input Rows | Wall Time (s) | Throughput (rows/s) | Peak Python Heap (`tracemalloc`, MiB) |")
    print("|---|---:|---:|---:|---:|")
    for m in (m_hash, m_py, m_pl_e2e, m_pl_q):
        print(
            f"| {m['stage']} | {m['rows']:,} | {m['wall_s']:.4f} | "
            f"{m['rows_per_sec']:,.1f} | {m['peak_py_mib']:.2f} |"
        )
    print()
    print(f"Polars query-only vs pure-Python stdlib speedup: {speedup_q:.2f}x (end-to-end incl. Python->Arrow boxing: {speedup_e2e:.2f}x)")
    print("Note: `tracemalloc` measures Python-heap peak allocations; Polars Arrow buffers live in Rust native memory.")


if __name__ == "__main__":
    main()

"""Build the fund performance panel and its results (#1286 step 4).

The same method as notebooks/fund_performance (01 builds the panel, 02 the
scorecard, 03 the factor alpha), as functions over frames, so the monthly job
and the offline tests run it without a database. Read METHODOLOGY.md in that
folder before you change a rule here: the job's tables must keep the numbers
the notebooks print.

Nothing here reads or writes the database (see inputs.py and job.py).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from src.fund_performance import fundlib as fl

#: Bump when a rule changes what a stored result means (entry filters, clone
#: rule, models, horizons). Every result row carries it.
METHOD_VERSION = "1"

HORIZONS = (1, 3, 5, 10, 15)
ATTRS = ["classe", "exclusivo", "condom", "fic", "rentab", "name", "gestor",
         "taxa_adm", "taxa_perfm", "sit"]
SNAPSHOT_ATTRS = ["classe", "exclusivo", "condom", "fic", "rentab", "name", "gestor"]

# Factor models (notebook 03). Equity funds: NEFIN five factors, excess over
# NEFIN's risk-free rate. Multimercado: equity market plus rate and FX factors,
# excess over CDI.
EQUITY_MODEL = ["MKT", "SMB", "HML", "WML", "IML"]
MM_MODEL = ["MKT", "PRE", "IPCA", "USD"]
ALPHA_MODELS = {
    "Ações": ("C4+IML", EQUITY_MODEL, "RF_NEFIN"),
    "Multimercado": ("MM4", MM_MODEL, "CDI"),
}


@dataclass(frozen=True)
class Params:
    """Entry filters and fit settings (notebook defaults)."""
    min_pl_real: float = 10e6
    min_holders: int = 20
    min_age: int = 12
    min_obs: int = 36
    n_sims: int = 1000
    bh_q: float = 0.10

    def __post_init__(self) -> None:
        # Zero simulations make the bootstrap means NaN, which JSONB refuses.
        if self.n_sims < 1:
            raise ValueError(f"n_sims must be at least 1, got {self.n_sims}")


def class_months(me: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Month-end vehicle rows -> one row per class (CNPJ) and month, with
    returns. CVM 175 subclasses of one class are pooled by last month's assets."""
    rets, stats = fl.monthly_returns(me)
    cls = fl.pool(rets.rename(columns={"cnpj": "fund_id"}), "fund_id")
    first_seen = cls.groupby("fund_id")["month"].transform("min")
    cls["age_months"] = (cls["month"] - first_seen).apply(lambda d: d.n)
    return cls, stats


def attach_registry(cls: pd.DataFrame, hist: dict[str, pd.DataFrame],
                    snap: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Point-in-time registry attributes per class-month, then the category.

    History first; a gap after a known value carries that value (flagged
    'carried'); a class the legacy history never knew takes today's CVM 175
    snapshot (flagged 'snapshot', look-ahead by construction).
    """
    cls = cls.copy()
    keys = cls[["fund_id", "month"]].rename(columns={"fund_id": "cnpj"})
    keys["asof"] = keys["month"].dt.to_timestamp(how="end").dt.normalize()
    for a in ATTRS:
        cls[a] = fl.pit_lookup(keys, hist[a]).values if a in hist else np.nan

    cls = cls.sort_values(["fund_id", "month"])
    cls["class_source"] = np.where(cls["classe"].notna(), "history", None)
    for a in ATTRS:
        if a == "sit":
            continue
        filled = cls.groupby("fund_id")[a].ffill()
        if a == "classe":
            cls.loc[cls["classe"].isna() & filled.notna(), "class_source"] = "carried"
        cls[a] = filled

    snap = snap.set_index("cnpj")
    for a in SNAPSHOT_ATTRS:
        from_snap = cls[a].isna()
        cls.loc[from_snap, a] = cls.loc[from_snap, "fund_id"].map(snap[a])
        if a == "classe":
            cls.loc[from_snap & cls["classe"].notna(), "class_source"] = "snapshot"

    cls["taxa_adm"], bad_adm = fl.clean_fee(pd.to_numeric(cls["taxa_adm"], errors="coerce"), cap=10.0)
    cls["taxa_perfm"], bad_perf = fl.clean_fee(pd.to_numeric(cls["taxa_perfm"], errors="coerce"), cap=50.0)

    cls["category"] = fl.split_fixed_income(cls["classe"].map(fl.CATEGORY), cls["rentab"])
    cls["benchmark"] = cls["category"].map(fl.CATEGORY_BENCHMARK)
    cls["declared_benchmark"] = cls["rentab"].map(fl.DECLARED_BENCHMARK).fillna(cls["benchmark"])

    name = cls["name"].fillna("")
    cls["excluded"] = None
    cls.loc[cls["category"].isna(), "excluded"] = "no category"
    cls.loc[cls["exclusivo"].eq("S"), "excluded"] = "exclusive"
    cls.loc[cls["condom"].fillna("").str.startswith("Fechado"), "excluded"] = "closed-ended"
    cls.loc[name.str.contains(fl.PASSIVE_NAME) & cls["category"].isin(["Ações", "Renda Fixa"]),
            "excluded"] = "index fund (name)"
    cls.loc[name.str.contains(fl.FOREIGN_NAME) & cls["category"].eq("Ações"),
            "excluded"] = "foreign equity (name)"
    return cls, {"fee_adm_set_nan": bad_adm, "fee_perf_set_nan": bad_perf}


def apply_entry(cls: pd.DataFrame, bench: pd.DataFrame, p: Params) -> pd.DataFrame:
    """A class enters the opportunity set the first month it passes the
    filters (real net assets, holders, age) and stays from then on."""
    cls = cls.copy()
    ipca_idx = (1 + bench["IPCA"].fillna(0)).cumprod()
    deflator = ipca_idx.iloc[-1] / ipca_idx
    cls["pl_real"] = cls["pl"] * cls["month"].map(deflator).astype(float)
    passes = (cls["excluded"].isna() & (cls["pl_real"] >= p.min_pl_real)
              & (cls["holders"] >= p.min_holders) & (cls["age_months"] >= p.min_age))
    entry = cls[passes].groupby("fund_id")["month"].min().rename("entry_month")
    cls = cls.merge(entry, on="fund_id", how="left")
    cls["eligible"] = (cls["entry_month"].notna() & (cls["month"] >= cls["entry_month"])
                       & cls["excluded"].isna())
    return cls


def strategies(cls: pd.DataFrame, bench: pd.DataFrame) -> pd.Series:
    """Clone classes (one manager and category, excess returns correlated at
    0.99 or more) -> one strategy id, the CNPJ the union-find keeps."""
    ever = cls[cls["eligible"]]
    lead = ever.sort_values("month").drop_duplicates("fund_id")
    groups = (lead["gestor"].fillna("?").str.upper().str.strip() + "|" + lead["category"]
              ).set_axis(lead["fund_id"])
    wide = ever.pivot(index="month", columns="fund_id", values="ret")
    bcol = lead.set_index("fund_id")["benchmark"].reindex(wide.columns)
    wide = wide - bench[bcol.values].reindex(wide.index).set_axis(wide.columns, axis=1)
    return fl.clone_groups(wide, groups)


def pooled_panel(cls: pd.DataFrame, strategy: pd.Series) -> pd.DataFrame:
    """One row per strategy and eligible month: the members' asset-weighted
    return; attributes from the largest member that month."""
    cls = cls.copy()
    cls["strategy_id"] = cls["fund_id"].map(strategy).fillna(cls["fund_id"])
    elig = cls[cls["eligible"]]
    pooled = fl.pool(elig.drop(columns=["fund_id"]).rename(columns={"strategy_id": "fund_id"}),
                     "fund_id")
    attrs = (elig.sort_values("pl", ascending=False)
             .drop_duplicates(["strategy_id", "month"])
             [["strategy_id", "month", "category", "benchmark", "declared_benchmark", "name",
               "gestor", "taxa_adm", "taxa_perfm", "pl_real", "class_source", "fic"]]
             .rename(columns={"strategy_id": "fund_id"}))
    panel = pooled.merge(attrs, on=["fund_id", "month"], how="left")
    panel["eligible"] = True
    return panel.sort_values(["fund_id", "month"]).reset_index(drop=True)


def members(cls: pd.DataFrame, strategy: pd.Series) -> pd.DataFrame:
    """Every class that was ever eligible, with its strategy and span."""
    elig = cls[cls["eligible"]].copy()
    elig["strategy_id"] = elig["fund_id"].map(strategy).fillna(elig["fund_id"])
    g = elig.groupby("fund_id")
    return pd.DataFrame({
        "strategy_id": g["strategy_id"].first(),
        "entry_month": g["month"].min(),
        "last_month": g["month"].max(),
        "entry_category": elig.sort_values("month").groupby("fund_id")["category"].first(),
    }).reset_index().rename(columns={"fund_id": "cnpj"})


def factors_frame(nefin: pd.DataFrame, tesouro: pd.DataFrame, bench: pd.DataFrame) -> pd.DataFrame:
    """NEFIN factors plus the rate factors from Tesouro Direto (fixed rate
    near 2 years and IPCA+ near 5 years, each in excess of CDI) and USD."""
    pre = fl.tesouro_factor(tesouro, "Tesouro Prefixado", target_years=2)
    ipb = fl.tesouro_factor(tesouro, "Tesouro IPCA+", target_years=5)
    f = nefin.join(pd.DataFrame({"PRE": pre, "IPCA": ipb}), how="outer")
    f = f.join(bench[["CDI", "USD"]], how="outer")
    f["PRE"] -= f["CDI"]
    f["IPCA"] -= f["CDI"]
    return f


def scorecards(panel: pd.DataFrame, bench: pd.DataFrame, end: pd.Period) -> pd.DataFrame:
    """The scorecard four ways: category or declared benchmark, net or gross
    of the management fee (notebook 02)."""
    gross = panel.assign(ret=panel["ret"] + panel["taxa_adm"].fillna(0) / 100 / 12)
    out = []
    for basis, p in (("net", panel), ("gross_mgmt_fee", gross)):
        for kind, col in (("category", "benchmark"), ("declared", "declared_benchmark")):
            sc = fl.spiva_scorecard(p, bench, end, HORIZONS, bench_col=col)
            out.append(sc.assign(benchmark_kind=kind, fee_basis=basis))
    return pd.concat(out, ignore_index=True)


def _excess_wide(panel: pd.DataFrame, category: str, rf: pd.Series) -> pd.DataFrame:
    entry_cat = panel.sort_values("month").drop_duplicates("fund_id").set_index("fund_id")["category"]
    ids = entry_cat[entry_cat == category].index
    p = panel[panel["fund_id"].isin(ids)]
    w = p.pivot(index="month", columns="fund_id", values="ret")
    return w.sub(rf.reindex(w.index), axis=0)


def alphas(panel: pd.DataFrame, factors: pd.DataFrame, p: Params
           ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per strategy: alpha, betas, Newey-West t, BH flag (notebook 03). Per
    category: the false discovery split and the luck-versus-skill bootstrap.

    A category whose factors have fewer than `min_obs` complete months is
    skipped, not fitted on a short sample.
    """
    fund_rows, summary_rows = [], []
    for category, (model, cols, rf_col) in ALPHA_MODELS.items():
        F = factors[cols].dropna()
        if len(F) < p.min_obs:
            continue
        Y = _excess_wide(panel, category, factors[rf_col])
        fit = fl.fit_funds(Y, factors[cols], min_obs=p.min_obs)
        if fit.empty:
            continue
        rej = fl.benjamini_hochberg(fit["p_alpha"], q=p.bh_q)
        betas = fit[[f"b_{c}" for c in cols]].rename(columns=lambda c: c[2:])
        for fid, r in fit.iterrows():
            fund_rows.append({
                "strategy_id": fid, "category": category, "model": model, "n_months": int(r["n"]),
                "alpha_m": r["alpha"], "alpha_ann": r["alpha_ann"], "t_alpha_nw": r["t_alpha_nw"],
                "p_alpha": r["p_alpha"], "r2": r["r2"], "bh_skilled": bool(rej[fid] and r["t_alpha_nw"] > 0),
                "betas": {k: float(v) for k, v in betas.loc[fid].items()},
            })
        fdr = fl.fdr_skill(fit["p_alpha"], fit["t_alpha_nw"])
        boot = fl.ff_bootstrap(Y, factors[cols], n_sims=p.n_sims, min_obs=p.min_obs)
        summary_rows.append({
            "category": category, "model": model, "n_funds": int(fdr["n"]),
            "pi0_zero_alpha": fdr["pi0_zero_alpha"], "pi_plus_skilled": fdr["pi_plus_skilled"],
            "pi_minus_unskilled": fdr["pi_minus_unskilled"], "fdr_plus": fdr["FDR_plus"],
            "median_alpha_ann": float(fit["alpha_ann"].median()),
            "bootstrap": {str(k): {"actual_t": float(v["actual_t"]), "sim_mean_t": float(v["sim_mean_t"]),
                                   "pct_sims_below_actual": float(v["pct_sims_below_actual"])}
                          for k, v in boot.iterrows()},
            "n_sims": p.n_sims,
        })
    return pd.DataFrame(fund_rows), pd.DataFrame(summary_rows)


def trailing(panel: pd.DataFrame, bench: pd.DataFrame, end: pd.Period) -> pd.DataFrame:
    """Per strategy alive at `end` and horizon: annualized return, its category
    benchmark's, the difference, and the rank inside the category (1 = best).

    Only a strategy with every month of the window has a return (fundlib's
    trailing_return), so a fund with a gap is not ranked. Precomputed here so
    the API serves rows and ranks nothing.
    """
    at_end = panel[panel["month"] == end].set_index("fund_id")[["category", "benchmark"]]
    rows = []
    for h in HORIZONS:
        months_ = 12 * h
        r = fl.trailing_return(panel, end, months_).reindex(at_end.index).dropna()
        if r.empty:
            continue
        window = bench.loc[(bench.index > end - months_) & (bench.index <= end)]
        df = at_end.loc[r.index].assign(cum=r)
        df["ret_ann"] = df["cum"].map(lambda c: fl._annualize(c, months_))
        annual_benchmarks = {
            name: fl._annualize(fl._compound(window[name]), months_)
            for name in df["benchmark"].dropna().unique()
            if isinstance(name, str) and name in window and window[name].count() == months_
        }
        df["bench_ann"] = df["benchmark"].map(annual_benchmarks)
        df["excess_ann"] = df["ret_ann"] - df["bench_ann"]
        g = df.groupby("category")["ret_ann"]
        df["rank"] = g.rank(ascending=False, method="min")
        df["n_ranked"] = g.transform("size")
        df["horizon_y"] = h
        rows.append(df.reset_index().rename(columns={"fund_id": "strategy_id"}))
    if not rows:
        return pd.DataFrame(columns=["strategy_id", "horizon_y", "category", "benchmark", "ret_ann",
                                     "bench_ann", "excess_ann", "rank", "n_ranked"])
    out = pd.concat(rows, ignore_index=True)
    out["rank"] = out["rank"].astype(int)
    out["n_ranked"] = out["n_ranked"].astype(int)
    return out[["strategy_id", "horizon_y", "category", "benchmark", "ret_ann", "bench_ann",
                "excess_ann", "rank", "n_ranked"]]

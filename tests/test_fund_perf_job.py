"""Offline tests for the monthly fund performance job (#1286 step 4).

Synthetic inputs only: the loaders in src.fund_performance.inputs are replaced,
and the writes land in FakeStore.
"""
import asyncio
import json
import math

import numpy as np
import pandas as pd
import pytest

from src.fund_performance import build as B
from src.fund_performance import inputs as I
from src.fund_performance import job as J
from tests.fake_store import FakeStore

START, END = pd.Period("2015-01", "M"), pd.Period("2020-12", "M")
MONTHS = pd.period_range(START, END, freq="M")


def _cnpj(i):
    return f"{i:014d}"


def _inputs(n_eq=12, n_mm=12, seed=1):
    rng = np.random.default_rng(seed)
    T = len(MONTHS)
    mkt = rng.normal(0.008, 0.05, T)
    rows, hist = [], {a: [] for a in B.ATTRS}
    for i in range(n_eq + n_mm):
        cnpj = _cnpj(i + 1)
        eq = i < n_eq
        beta = 1.0 if eq else 0.2
        r = 0.005 + beta * mkt + rng.normal(0, 0.01, T)
        quota = 100 * np.cumprod(1 + r)
        died = T if i % 5 else T - 20       # every fifth fund dies early
        for t in range(died):
            p = MONTHS[t]
            rows.append({"cnpj": cnpj, "id_subclasse": "", "month": p,
                         "last_date": p.to_timestamp(how="end").normalize(),
                         "quota": quota[t], "pl": 50e6, "holders": 100.0,
                         "inflow": 0.0, "outflow": 0.0, "tp": "", "n_days": 21})
        start = pd.Timestamp("2014-01-01")
        hist["classe"].append({"cnpj": cnpj, "value": "Ações" if eq else "Multimercado",
                               "start": start, "end": pd.NaT})
        hist["name"].append({"cnpj": cnpj, "value": f"FUNDO {i}", "start": start, "end": pd.NaT})
        hist["gestor"].append({"cnpj": cnpj, "value": f"GESTOR {i}", "start": start, "end": pd.NaT})
        hist["taxa_adm"].append({"cnpj": cnpj, "value": 2.0, "start": start, "end": pd.NaT})
    me = pd.DataFrame(rows)
    hist = {a: pd.DataFrame(v, columns=["cnpj", "value", "start", "end"]).astype(
        {"start": "datetime64[ns]", "end": "datetime64[ns]"}) for a, v in hist.items()}
    snap = pd.DataFrame(columns=["cnpj"] + B.SNAPSHOT_ATTRS)
    bench = pd.DataFrame({
        "CDI": 0.004, "IBOV": mkt, "IBXX": mkt, "IBXL": mkt, "SMLL": mkt, "IDIV": mkt,
        "USD": rng.normal(0, 0.03, T), "IPCA": 0.003,
    }, index=MONTHS)
    nefin = pd.DataFrame({"MKT": mkt - 0.004, "SMB": rng.normal(0, 0.02, T),
                          "HML": rng.normal(0, 0.02, T), "WML": rng.normal(0, 0.02, T),
                          "IML": rng.normal(0, 0.02, T), "RF_NEFIN": 0.004}, index=MONTHS)
    td = []
    for title in ("Tesouro Prefixado", "Tesouro IPCA+"):
        for mat_year in range(2016, 2032):
            mat = pd.Timestamp(f"{mat_year}-01-01")
            pu = 1000 * np.cumprod(1 + rng.normal(0.006, 0.01, T))
            for t, p in enumerate(MONTHS):
                td.append({"title": title, "maturity": mat,
                           "date": p.to_timestamp(how="end").normalize(), "pu": pu[t]})
    return me, hist, snap, bench, nefin, pd.DataFrame(td)


@pytest.fixture
def patched(monkeypatch):
    me, hist, snap, bench, nefin, td = _inputs()
    monkeypatch.setattr(I, "month_end_panel", lambda c, s, e: me)
    monkeypatch.setattr(I, "registry_history", lambda c: hist)
    monkeypatch.setattr(I, "registro_snapshot", lambda c: snap)
    monkeypatch.setattr(I, "benchmarks", lambda c, s, e: bench)
    monkeypatch.setattr(I, "nefin_factors", lambda c: nefin)
    monkeypatch.setattr(I, "tesouro_prices", lambda c: td)


def _run(store, sims=20):
    return asyncio.run(J.run(START, END, B.Params(n_sims=sims), client=store))


def test_a_run_writes_every_table_and_completes_last(patched):
    store = FakeStore()
    n = _run(store)
    assert n > 0
    runs = store.tables["fund_perf_run"]
    assert len(runs) == 1 and runs[0]["status"] == "complete"
    run_id = runs[0]["run_id"]
    # The complete row is the last write of the run, after every result table.
    order = [t for t, _, _ in store.calls if t != "cvm_ingest_log"]
    assert order[0] == "fund_perf_run" and order[-1] == "fund_perf_run"
    for t in ("fund_perf_member", "fund_perf_panel", "fund_perf_scorecard",
              "fund_perf_alpha", "fund_perf_alpha_summary"):
        assert store.tables[t], t
        assert {r["run_id"] for r in store.tables[t]} == {run_id}
    log = store.tables["cvm_ingest_log"]
    assert log[-1]["status"] == "ok" and log[-1]["entity"] == "fund_perf"


def test_stored_values_are_plain_and_null_stays_null(patched):
    store = FakeStore()
    _run(store)
    for t in ("fund_perf_panel", "fund_perf_scorecard", "fund_perf_alpha"):
        for row in store.tables[t]:
            for k, v in row.items():
                assert not (isinstance(v, float) and math.isnan(v)), (t, k)
                assert not isinstance(v, (np.generic, pd.Period)), (t, k, type(v))
    alpha = store.tables["fund_perf_alpha"]
    assert {r["model"] for r in alpha} == {"C4+IML", "MM4"}
    assert set(json.loads(alpha[0]["betas"])) in ({"MKT", "SMB", "HML", "WML", "IML"},
                                                  {"MKT", "PRE", "IPCA", "USD"})


def test_scorecard_counts_dead_funds_as_underperformers(patched):
    store = FakeStore()
    _run(store)
    sc = [r for r in store.tables["fund_perf_scorecard"]
          if r["horizon_y"] == 3 and r["fee_basis"] == "net" and r["benchmark_kind"] == "category"]
    assert {r["category"] for r in sc} == {"Ações", "Multimercado"}
    for r in sc:
        assert r["survivorship"] < 1.0
        assert r["pct_underperform"] >= 1 - r["survivorship"] - 1e-9


def test_a_model_without_enough_factor_months_is_skipped_and_noted(patched, monkeypatch):
    td_short = _inputs()[5]
    td_short = td_short[td_short["date"] >= "2020-01-01"]       # 12 months of rate factors
    monkeypatch.setattr(I, "tesouro_prices", lambda c: td_short)
    store = FakeStore()
    _run(store)
    assert {r["model"] for r in store.tables["fund_perf_alpha"]} == {"C4+IML"}
    run = store.tables["fund_perf_run"][0]
    assert "MM4 (Multimercado) not fitted" in run["notes"]


def test_a_failed_input_raises_and_leaves_the_run_running(patched, monkeypatch):
    def boom(c):
        raise RuntimeError("fund performance: mkt_series has no NEFIN factors")
    monkeypatch.setattr(I, "nefin_factors", boom)
    store = FakeStore()
    with pytest.raises(RuntimeError, match="NEFIN"):
        _run(store)
    assert store.tables["fund_perf_run"][0]["status"] == "running"
    assert "fund_perf_panel" not in store.tables
    assert store.tables["cvm_ingest_log"][-1]["status"] == "error"


def test_month_end_panel_raises_on_an_empty_month():
    store = FakeStore(cursor_results=[[]])

    class Cur:
        description = [(c,) for c in ["cnpj"]]

        def __init__(self):
            self.rows = []

        def execute(self, sql, params=()):
            pass

        def fetchall(self):
            return []

    class Client:
        from contextlib import contextmanager

        @contextmanager
        def cursor(self):
            yield Cur()

    with pytest.raises(RuntimeError, match="no month-end quota rows for 2018-01"):
        I.month_end_panel(Client(), pd.Period("2018-01", "M"), pd.Period("2018-01", "M"))


def test_default_end_is_two_months_back():
    from datetime import datetime
    assert J.default_end(datetime(2026, 12, 3)) == pd.Period("2026-10", "M")


def test_trailing_ranks_only_full_windows_inside_each_category(patched):
    store = FakeStore()
    _run(store)
    rows = store.tables["fund_perf_trailing"]
    assert {r["horizon_y"] for r in rows} == {1, 3, 5}      # 6 years of data: no 10y window
    for (cat, h) in {(r["category"], r["horizon_y"]) for r in rows}:
        grp = sorted((r for r in rows if r["category"] == cat and r["horizon_y"] == h),
                     key=lambda r: r["rank"])
        assert grp[0]["rank"] == 1 and all(r["n_ranked"] == len(grp) for r in grp)
        assert all(a["ret_ann"] >= b["ret_ann"] for a, b in zip(grp, grp[1:]))
    # Funds that died before the end month are not ranked.
    dead = {_cnpj(i + 1) for i in range(24) if i % 5 == 0}
    assert not dead & {r["strategy_id"] for r in rows}

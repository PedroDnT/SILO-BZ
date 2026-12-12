"""Offline tests for notebooks/fund_performance/fundlib.py (synthetic data only)."""
import io
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "notebooks" / "fund_performance"))
import fundlib as fl  # noqa: E402


def P(s):
    return pd.Period(s, "M")


def test_read_inf_diario_both_layouts_and_drops_empty_quota():
    old = ("CNPJ_FUNDO;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST\n"
           "00.000.432/0001-00;2008-01-02;1;27.5;100;0;0;1\n")
    new = ("TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST\n"
           "CLASSES - FIF;55.372.147/0001-02;SG3;2024-10-01;1;1.03;76493.73;0;0;10\n"
           "CLASSES - FIF;55.372.147/0001-02;KUZ;2024-10-01;0;0.0;0;0;0;0\n")
    a = fl.read_inf_diario_csv(io.StringIO(old))
    b = fl.read_inf_diario_csv(io.StringIO(new))
    assert a.loc[0, "cnpj"] == "00000432000100" and a.loc[0, "id_subclasse"] == ""
    assert len(b) == 1 and b.iloc[0]["id_subclasse"] == "SG3"


def _daily(rows):
    return pd.DataFrame(rows, columns=["cnpj", "id_subclasse", "date", "quota", "pl"]).assign(
        tp="FI", inflow=0.0, outflow=0.0, holders=100, date=lambda d: pd.to_datetime(d["date"]))


def test_month_end_and_returns_leave_gaps_as_nan():
    d = _daily([
        ("A", "", "2020-01-30", 1.00, 10), ("A", "", "2020-01-31", 1.01, 10),
        ("A", "", "2020-02-28", 1.02, 10),
        ("A", "", "2020-04-30", 1.10, 10),  # March missing
    ])
    me = fl.month_end(d)
    assert list(me["quota"]) == [1.01, 1.02, 1.10]
    r, stats = fl.monthly_returns(me)
    r = r.set_index("month")["ret"]
    assert r[P("2020-02")] == pytest.approx(1.02 / 1.01 - 1)
    assert np.isnan(r[P("2020-04")])  # no interpolation across the gap
    assert stats["gaps"] == 1


def test_subclass_chained_to_plain_series_and_outlier_dropped():
    d = _daily([
        ("A", "", "2024-01-31", 2.0, 100),
        ("A", "S1", "2024-02-29", 2.02, 60), ("A", "S2", "2024-02-29", 2.01, 40),
        ("B", "", "2024-01-31", 1.0, 5), ("B", "", "2024-02-29", 9.0, 5),
    ])
    r, stats = fl.monthly_returns(fl.month_end(d))
    s1 = r[(r.cnpj == "A") & (r.id_subclasse == "S1")].iloc[0]
    assert s1["ret"] == pytest.approx(0.01)
    assert s1["prev_pl"] == pytest.approx(60)
    assert stats["chained_subclasses"] == 2
    assert np.isnan(r[(r.cnpj == "B") & (r.month == P("2024-02"))]["ret"].iloc[0])
    assert stats["outliers_set_nan"] == 1


def test_pool_is_asset_weighted():
    df = pd.DataFrame({"fund_id": ["X", "X"], "month": [P("2024-02")] * 2, "ret": [0.02, 0.0],
                       "prev_pl": [75.0, 25.0], "pl": [80.0, 25.0], "holders": [1, 1],
                       "inflow": [0.0, 0.0], "outflow": [0.0, 0.0]})
    out = fl.pool(df, "fund_id")
    assert out["ret"].iloc[0] == pytest.approx(0.015)
    assert out["pl"].iloc[0] == 105


def test_pit_lookup_uses_value_valid_then_and_respects_end():
    hist = pd.DataFrame({"cnpj": ["A", "A", "B"], "value": ["Renda Fixa", "Ações", "Multimercado"],
                         "start": pd.to_datetime(["2010-01-01", "2015-06-01", "2010-01-01"]),
                         "end": pd.to_datetime([None, None, "2012-01-01"])})
    keys = pd.DataFrame({"cnpj": ["A", "A", "B", "B"],
                         "asof": pd.to_datetime(["2014-12-31", "2016-01-31", "2011-05-31", "2013-01-31"])})
    v = fl.pit_lookup(keys, hist)
    assert list(v[:3]) == ["Renda Fixa", "Ações", "Multimercado"]
    assert pd.isna(v.iloc[3])


def _panel():
    months = pd.period_range("2019-12", "2022-12", freq="M")
    rows = []
    for m in months:
        for fid, r in (("good", 0.02), ("bad", 0.0)):
            rows.append((fid, m, r))
        if m <= P("2021-06"):  # dies mid-way, with a great return
            rows.append(("dead", m, 0.05))
    df = pd.DataFrame(rows, columns=["fund_id", "month", "ret"])
    return df.assign(prev_pl=1.0, category="Ações", eligible=True, benchmark="IBOV")


def test_spiva_counts_dead_funds_as_underperformers():
    panel = _panel()
    bench = pd.DataFrame({"IBOV": 0.01}, index=pd.period_range("2019-12", "2022-12", freq="M"))
    sc = fl.spiva_scorecard(panel, bench, P("2022-12"), horizons=(3,))
    row = sc.iloc[0]
    assert row["n_start"] == 3
    assert row["pct_underperform"] == pytest.approx(2 / 3)   # bad + dead
    assert row["survivorship"] == pytest.approx(2 / 3)


@pytest.mark.parametrize("dtype", ["float32", "float64"])
def test_grouped_returns_keep_precision_and_missing_months(dtype):
    panel = pd.DataFrame({"fund_id": ["a", "b", "c"] * 3})
    panel["ret"] = np.array([0.013, np.nan, -1, 0.08, np.nan, np.nan, -0.02, np.nan, 0.4], dtype=dtype)
    expected = panel.groupby("fund_id")["ret"].apply(fl._compound)
    pd.testing.assert_series_equal(fl._fund_window_returns(panel), expected, check_exact=True)


def test_ols_nw_recovers_alpha_and_matches_ols_without_lags():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(500, 2))
    y = 0.01 + x @ np.array([1.0, -0.5]) + rng.normal(scale=0.01, size=500)
    r = fl.ols_nw(y, x, lags=0)
    assert r["coef"][0] == pytest.approx(0.01, abs=0.002)
    # With no lags NW is White's estimator; it should be close to OLS here.
    assert r["t_nw"][0] == pytest.approx(r["t_ols"][0], rel=0.15)


def test_bootstrap_null_world_has_no_tail_skill():
    rng = np.random.default_rng(2)
    idx = pd.period_range("2010-01", periods=120, freq="M")
    f = pd.DataFrame({"MKT": rng.normal(0, 0.05, 120)}, index=idx)
    y = pd.DataFrame({f"f{i}": 0.9 * f["MKT"] + rng.normal(0, 0.02, 120) for i in range(40)}, index=idx)
    out = fl.ff_bootstrap(y, f, n_sims=100, seed=3)
    # No fund has alpha, so the actual top percentile is not extreme vs luck.
    assert 2 < out.loc[95, "pct_sims_below_actual"] < 98


def test_fdr_and_bh():
    rng = np.random.default_rng(4)
    p = np.concatenate([rng.uniform(size=900), np.full(100, 1e-4)])
    t = np.concatenate([rng.normal(size=900), np.full(100, 4.0)])
    out = fl.fdr_skill(p, t)
    assert out["pi0_zero_alpha"] == pytest.approx(0.9, abs=0.06)
    assert out["pi_plus_skilled"] == pytest.approx(0.1, abs=0.04)
    rej = fl.benjamini_hochberg(pd.Series(p))
    assert rej.iloc[900:].all() and rej.iloc[:900].mean() < 0.05


def test_clone_groups_merges_only_same_manager_twins():
    rng = np.random.default_rng(5)
    base = rng.normal(0, 0.03, 60)
    wide = pd.DataFrame({"a": base, "b": base - 0.001, "c": rng.normal(0, 0.03, 60), "d": base})
    groups = pd.Series({"a": "G1", "b": "G1", "c": "G1", "d": "G2"})
    s = fl.clone_groups(wide, groups)
    assert s["a"] == s["b"] and s["c"] != s["a"] and s["d"] == "d"


def test_tesouro_factor_holds_title_chosen_at_t():
    rows = []
    for d, pu5, pu2 in (("2020-01-31", 100.0, 200.0), ("2020-02-28", 101.0, 202.0)):
        rows.append(("T", pd.Timestamp("2025-01-01"), pd.Timestamp(d), pu5))
        rows.append(("T", pd.Timestamp("2022-01-01"), pd.Timestamp(d), pu2))
    prices = pd.DataFrame(rows, columns=["title", "maturity", "date", "pu"])
    s = fl.tesouro_factor(prices, "T", target_years=5)
    assert s[P("2020-02")] == pytest.approx(0.01)

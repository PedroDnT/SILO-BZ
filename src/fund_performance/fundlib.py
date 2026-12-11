"""Shared code for the fund performance notebooks in this folder.

The notebooks ask two questions about Brazilian investment funds:

1. A SPIVA-style scorecard: what share of active funds fails to beat its
   benchmark, by category and horizon, with dead funds kept in the count?
2. Factor attribution: after the known risk factors, is there alpha, and is
   the right tail of alphas more than luck?

Everything here is plain pandas and numpy, so the offline tests in
`tests/test_fund_performance.py` can run it on synthetic data. The network
functions only download public files and cache them on disk. Nothing writes to
the SILO database. Read METHODOLOGY.md in this folder before you trust a number.
"""
from __future__ import annotations

import csv
import io
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Sources (all public). CVM: daily fund reports and the registry history.
# BCB SGS: CDI, PTAX, IPCA. NEFIN (FEA-USP): Brazilian equity factors.
# Tesouro Transparente: Tesouro Direto prices (ODbL). B3 index levels come
# through the SILO public API, read with the SDK in notebook 01.
# ---------------------------------------------------------------------------
CVM = "https://dados.cvm.gov.br/dados"
INF_DIARIO_HIST = CVM + "/FI/DOC/INF_DIARIO/DADOS/HIST/inf_diario_fi_{year}.zip"   # 2000-2020
INF_DIARIO_MONTH = CVM + "/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_{year}{month:02d}.zip"  # 2021+
CAD_FI_HIST = CVM + "/FI/CAD/DADOS/cad_fi_hist.zip"
REGISTRO_CLASSE = CVM + "/FI/CAD/DADOS/registro_fundo_classe.zip"
NEFIN_MONTHLY = "https://nefin.com.br/nefindata/risk-factors/nefin_factors_monthly.csv"
TESOURO_PRICES = (
    "https://www.tesourotransparente.gov.br/ckan/dataset/"
    "df56aa42-484a-4a59-8184-7676580c81e3/resource/"
    "796d2059-14e9-44e3-80c9-2d9e30b405c1/download/PrecoTaxaTesouroDireto.csv"
)
SGS = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{code}/dados?formato=json&dataInicial={d0}&dataFinal={d1}"
SGS_CDI, SGS_PTAX, SGS_IPCA = 12, 1, 433

LAST_HIST_YEAR = 2020  # inf_diario: yearly HIST archives up to 2020, monthly archives after


def data_dir() -> Path:
    """Cache folder. Set FUNDPERF_DATA to move it (it grows to a few GB)."""
    path = Path(os.environ.get("FUNDPERF_DATA", "~/.cache/silo-fundperf")).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


def download(url: str, dest: Path, *, refresh: bool = False, retries: int = 4,
             timeout: float = 600.0) -> Path:
    """Download `url` to `dest` once. A failure raises: no file is invented."""
    import httpx

    dest = Path(dest)
    if dest.exists() and dest.stat().st_size > 0 and not refresh:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with httpx.stream("GET", url, timeout=timeout, follow_redirects=True) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_bytes(1 << 20):
                        fh.write(chunk)
            tmp.replace(dest)
            return dest
        except Exception as exc:  # noqa: BLE001 - re-raised below after retries
            last = exc
            time.sleep(2 ** attempt)
    raise RuntimeError(f"download failed after {retries} tries: {url}") from last


def cnpj14(s: pd.Series) -> pd.Series:
    """Strip punctuation and zero-pad to 14 digits (the CSVs drop leading zeros)."""
    return s.astype(str).str.replace(r"\D", "", regex=True).str.zfill(14)


# ---------------------------------------------------------------------------
# inf_diario: daily quota and net assets -> one row per vehicle and month-end
# ---------------------------------------------------------------------------
_INF_RENAME = {
    "CNPJ_FUNDO": "cnpj", "CNPJ_FUNDO_CLASSE": "cnpj", "ID_SUBCLASSE": "id_subclasse",
    "TP_FUNDO": "tp", "TP_FUNDO_CLASSE": "tp", "DT_COMPTC": "date", "VL_QUOTA": "quota",
    "VL_PATRIM_LIQ": "pl", "CAPTC_DIA": "inflow", "RESG_DIA": "outflow", "NR_COTST": "holders",
}


def read_inf_diario_csv(fh) -> pd.DataFrame:
    """Read one inf_diario CSV (old or CVM 175 layout) into a common frame."""
    df = pd.read_csv(fh, sep=";", encoding="latin1", dtype=str)
    df = df.rename(columns={c: _INF_RENAME[c] for c in df.columns if c in _INF_RENAME})
    for col in ("id_subclasse", "tp"):
        if col not in df:
            df[col] = ""
    df["id_subclasse"] = df["id_subclasse"].fillna("")
    df["tp"] = df["tp"].fillna("")
    df["cnpj"] = cnpj14(df["cnpj"])
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    for col in ("quota", "pl", "inflow", "outflow", "holders"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    # A quota of zero or less is an empty subclass, not a price.
    df = df[df["date"].notna() & (df["quota"] > 0)]
    return df[["cnpj", "id_subclasse", "tp", "date", "quota", "pl", "inflow", "outflow", "holders"]]


def month_end(daily: pd.DataFrame) -> pd.DataFrame:
    """Collapse daily rows to the last filed day of each month per vehicle.

    Flows are summed over the month. `last_date` keeps the real date of the
    quota used, so a fund that stopped filing mid-month is visible.
    """
    df = daily.drop_duplicates(["cnpj", "id_subclasse", "date"], keep="last")
    df = df.sort_values(["cnpj", "id_subclasse", "date"])
    df["month"] = df["date"].dt.to_period("M")
    g = df.groupby(["cnpj", "id_subclasse", "month"], sort=False)
    out = g.agg(
        last_date=("date", "last"), quota=("quota", "last"), pl=("pl", "last"),
        holders=("holders", "last"), inflow=("inflow", "sum"), outflow=("outflow", "sum"),
        tp=("tp", "last"), n_days=("date", "size"),
    )
    return out.reset_index()


def months(start: str, end: str) -> list[pd.Period]:
    return list(pd.period_range(pd.Period(start, "M"), pd.Period(end, "M"), freq="M"))


def build_month_end_panel(start: str, end: str, *, refresh_last: int = 3,
                          verbose: bool = True) -> pd.DataFrame:
    """Download inf_diario for every month in [start, end] and keep month-ends.

    Each month is cached as a small parquet file, so a second run is fast.
    The last `refresh_last` months are fetched again: CVM republishes recent
    months while late filers and corrections arrive.
    """
    cache = data_dir() / "monthend"
    cache.mkdir(exist_ok=True)
    wanted = months(start, end)
    recent = set(wanted[-refresh_last:]) if refresh_last else set()
    frames = []
    for p in wanted:
        out = cache / f"{p.year}{p.month:02d}.parquet"
        if out.exists() and p not in recent:
            frames.append(pd.read_parquet(out))
            continue
        if p.year <= LAST_HIST_YEAR:
            z = download(INF_DIARIO_HIST.format(year=p.year),
                         data_dir() / "raw" / f"inf_diario_fi_{p.year}.zip")
            member = f"inf_diario_fi_{p.year}{p.month:02d}.csv"
        else:
            z = download(INF_DIARIO_MONTH.format(year=p.year, month=p.month),
                         data_dir() / "raw" / f"inf_diario_fi_{p.year}{p.month:02d}.zip",
                         refresh=p in recent)
            member = f"inf_diario_fi_{p.year}{p.month:02d}.csv"
        with zipfile.ZipFile(z) as zf:
            if member not in zf.namelist():
                raise FileNotFoundError(f"{member} not in {z.name}: {zf.namelist()[:5]}")
            with zf.open(member) as fh:
                me = month_end(read_inf_diario_csv(io.TextIOWrapper(fh, encoding="latin1")))
        me = me[me["month"] == p]  # a file holds only its month; guard anyway
        me.to_parquet(out, index=False)
        frames.append(me)
        if verbose:
            print(f"{p}: {len(me):>7,} vehicle-months")
    return pd.concat(frames, ignore_index=True)


def monthly_returns(me: pd.DataFrame, *, max_up: float = 1.0, max_down: float = -0.9
                    ) -> tuple[pd.DataFrame, dict]:
    """Month-over-month quota return per vehicle (cnpj, id_subclasse).

    A return exists only when the previous month is present: a gap gives NaN,
    never an interpolated value. A subclass that first appears right after its
    CNPJ filed without a subclass (the CVM 175 adaptation) is chained to that
    series. Returns outside [max_down, max_up] are set to NaN and counted:
    they are almost always quota filing errors, and one of them would dominate
    a fund's compounded return.
    """
    df = me.sort_values(["cnpj", "id_subclasse", "month"]).copy()
    key = ["cnpj", "id_subclasse"]
    df["prev_month"] = df.groupby(key)["month"].shift()
    df["prev_quota"] = df.groupby(key)["quota"].shift()
    df["prev_pl"] = df.groupby(key)["pl"].shift()

    # Chain a new subclass to the plain CNPJ series of the month before.
    plain = df[df["id_subclasse"] == ""][["cnpj", "month", "quota", "pl"]]
    plain = plain.assign(month=plain["month"] + 1).rename(
        columns={"quota": "plain_quota", "pl": "plain_pl"})
    df = df.merge(plain, on=["cnpj", "month"], how="left")
    first_sub = (df["id_subclasse"] != "") & df["prev_month"].isna() & df["plain_quota"].notna()
    df.loc[first_sub, "prev_month"] = df.loc[first_sub, "month"] - 1
    df.loc[first_sub, "prev_quota"] = df.loc[first_sub, "plain_quota"]
    # Split the plain CNPJ's assets across its new subclasses by their size.
    share = df.loc[first_sub, "pl"] / df.loc[first_sub].groupby("cnpj")["pl"].transform("sum")
    df.loc[first_sub, "prev_pl"] = df.loc[first_sub, "plain_pl"] * share

    consecutive = df["prev_month"].notna() & (df["prev_month"] == df["month"] - 1)
    df["ret"] = np.where(consecutive, df["quota"] / df["prev_quota"] - 1.0, np.nan)
    bad = df["ret"].notna() & ((df["ret"] > max_up) | (df["ret"] < max_down))
    stats = {
        "vehicle_months": int(len(df)),
        "returns": int(df["ret"].notna().sum()),
        "gaps": int((df["prev_month"].notna() & ~consecutive).sum()),
        "chained_subclasses": int(first_sub.sum()),
        "outliers_set_nan": int(bad.sum()),
    }
    df.loc[bad, "ret"] = np.nan
    df.loc[~consecutive, "prev_pl"] = np.nan
    return df.drop(columns=["prev_month", "prev_quota", "plain_quota", "plain_pl"]), stats


def pool(df: pd.DataFrame, group: str, *, weight: str = "prev_pl") -> pd.DataFrame:
    """Pool several vehicles into one unit per (group, month).

    The return is the asset-weighted mean of the members' returns (weights:
    last month's net assets). Net assets, holders and flows are summed. Used
    for CVM 175 subclasses of one class and for clone funds of one strategy:
    no member is chosen by its later size or survival, so no look-ahead.
    """
    d = df.copy()
    w = d[weight].where(d["ret"].notna() & (d[weight] > 0))
    d["_wr"] = w * d["ret"]
    d["_w"] = w
    g = d.groupby([group, "month"], sort=False)
    out = g.agg(_wr=("_wr", "sum"), _w=("_w", "sum"), pl=("pl", "sum"),
                prev_pl=(weight, "sum"), holders=("holders", "sum"),
                inflow=("inflow", "sum"), outflow=("outflow", "sum"),
                n_members=("ret", "size"), any_ret=("ret", "count"),
                eq_ret=("ret", "mean"))
    out["ret"] = np.where(out["_w"] > 0, out["_wr"] / out["_w"].where(out["_w"] > 0), out["eq_ret"])
    out.loc[out["any_ret"] == 0, "ret"] = np.nan
    return out.drop(columns=["_wr", "_w", "eq_ret", "any_ret"]).reset_index()


# ---------------------------------------------------------------------------
# Registry: point-in-time attributes
# ---------------------------------------------------------------------------
# cad_fi_hist_*.csv: every change of an attribute with its validity dates.
# This is what makes the classification point-in-time: a fund is judged by the
# class it had THEN, not the class it has today.
HIST_SPECS = {
    "classe": ("cad_fi_hist_classe.csv", "CLASSE", "DT_INI_CLASSE", "DT_FIM_CLASSE"),
    "sit": ("cad_fi_hist_sit.csv", "SIT", "DT_INI_SIT", "DT_FIM_SIT"),
    "fic": ("cad_fi_hist_fic.csv", "FUNDO_COTAS", "DT_INI_ST_COTAS", "DT_FIM_ST_COTAS"),
    "exclusivo": ("cad_fi_hist_exclusivo.csv", "FUNDO_EXCLUSIVO", "DT_INI_ST_EXCLUSIVO", "DT_FIM_ST_EXCLUSIVO"),
    "condom": ("cad_fi_hist_condom.csv", "CONDOM", "DT_INI_CONDOM", "DT_FIM_CONDOM"),
    "rentab": ("cad_fi_hist_rentab.csv", "RENTAB_FUNDO", "DT_INI_RENTAB", "DT_FIM_RENTAB"),
    "publico_alvo": ("cad_fi_hist_publico_alvo.csv", "PUBLICO_ALVO", "DT_INI_PUBLICO_ALVO", "DT_FIM_PUBLICO_ALVO"),
    "name": ("cad_fi_hist_denom_social.csv", "DENOM_SOCIAL", "DT_INI_DENOM_SOCIAL", "DT_FIM_DENOM_SOCIAL"),
    "gestor": ("cad_fi_hist_gestor.csv", "GESTOR", "DT_INI_GESTOR", "DT_FIM_GESTOR"),
    "taxa_adm": ("cad_fi_hist_taxa_adm.csv", "TAXA_ADM", "DT_INI_TAXA_ADM", None),
    "taxa_perfm": ("cad_fi_hist_taxa_perfm.csv", "VL_TAXA_PERFM", "DT_INI_TAXA_PERFM", None),
}


def load_registry_history(*, refresh: bool = False) -> dict[str, pd.DataFrame]:
    """Each attribute as a frame (cnpj, value, start, end)."""
    z = download(CAD_FI_HIST, data_dir() / "raw" / "cad_fi_hist.zip", refresh=refresh)
    out = {}
    with zipfile.ZipFile(z) as zf:
        for attr, (member, val, ini, fim) in HIST_SPECS.items():
            # QUOTE_NONE: the file never quotes a field but holds literal '"' in
            # names; default quoting silently folds rows together (#1287).
            df = pd.read_csv(zf.open(member), sep=";", encoding="latin1", dtype=str,
                             quoting=csv.QUOTE_NONE)
            frame = pd.DataFrame({
                "cnpj": cnpj14(df["CNPJ_FUNDO"]),
                "value": df[val],
                "start": pd.to_datetime(df[ini], errors="coerce"),
                "end": pd.to_datetime(df[fim], errors="coerce") if fim else pd.NaT,
            })
            if attr in ("taxa_adm", "taxa_perfm"):
                frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
            out[attr] = frame.dropna(subset=["start"])
    return out


def pit_lookup(keys: pd.DataFrame, hist: pd.DataFrame, *, on: str = "asof") -> pd.Series:
    """Value of an attribute valid at each (cnpj, asof) row of `keys`.

    The record that started last on or before `asof` wins. When that record
    has an end date before `asof`, the value is unknown (NaN), not carried.
    The result is aligned to `keys.index`.
    """
    k = keys[["cnpj", on]].reset_index().rename(columns={"index": "_row"})
    # One resolution on both sides: merge_asof refuses datetime64[us] against
    # datetime64[ns], and pandas 3 picks the unit from the input.
    k[on] = pd.to_datetime(k[on]).astype("datetime64[ns]")
    k["cnpj"] = k["cnpj"].astype("string")
    h = hist.assign(cnpj=hist["cnpj"].astype("string"), start=pd.to_datetime(hist["start"]).astype("datetime64[ns]"),
                    end=pd.to_datetime(hist["end"]).astype("datetime64[ns]")).sort_values("start")
    m = pd.merge_asof(k.sort_values(on), h, left_on=on, right_on="start", by="cnpj",
                      direction="backward")
    expired = m["end"].notna() & (m["end"] < m[on])
    m.loc[expired, "value"] = np.nan
    return m.set_index("_row")["value"].reindex(k["_row"]).set_axis(keys.index)


def clean_fee(rate: pd.Series, cap: float) -> tuple[pd.Series, int]:
    """Keep a fee rate (percent a year) only when it is plausible.

    The registry field is free-form at the source: some funds file a minimum
    amount in BRL or a value in basis points (values like 2,000 or 12,000).
    Rates above `cap` are set to NaN and counted, never rescaled by a guess.
    """
    bad = rate > cap
    return rate.mask(bad), int(bad.sum())


def load_registro_classe(*, refresh: bool = False) -> pd.DataFrame:
    """Today's CVM 175 class registry (a SNAPSHOT: use only as a fallback).

    It carries no history, so reading its class for a past month is look-ahead
    by construction. Notebook 01 uses it only for classes created after the
    legacy history stopped, and flags those rows `class_source='snapshot'`.
    """
    z = download(REGISTRO_CLASSE, data_dir() / "raw" / "registro_fundo_classe.zip", refresh=refresh)
    with zipfile.ZipFile(z) as zf:
        c = pd.read_csv(zf.open("registro_classe.csv"), sep=";", encoding="latin1", dtype=str)
        f = pd.read_csv(zf.open("registro_fundo.csv"), sep=";", encoding="latin1", dtype=str)
    c = c[c["Tipo_Classe"].fillna("").str.contains("FIF")]
    c = c.merge(f[["ID_Registro_Fundo", "Gestor", "Data_Adaptacao_RCVM175"]],
                on="ID_Registro_Fundo", how="left")
    return pd.DataFrame({
        "cnpj": cnpj14(c["CNPJ_Classe"]),
        "classe": c["Classificacao"],
        "rentab": c["Indicador_Desempenho"],
        "exclusivo": c["Exclusivo"],
        "condom": c["Forma_Condominio"],
        "fic": c["Classe_Cotas"],
        "name": c["Denominacao_Social"],
        "gestor": c["Gestor"],
        "start": pd.to_datetime(c["Data_Inicio"], errors="coerce"),
    }).drop_duplicates("cnpj")


# CVM class -> analysis category. Before ICVM 555 (2015) DI-tracking funds had
# their own classes (Referenciado, Curto Prazo); after it they are all
# "Renda Fixa". To keep one definition over time, fixed income is split by the
# declared benchmark: CDI or Selic -> "Renda Fixa CDI" (DI and credit funds),
# anything else -> "Renda Fixa outros" (inflation, fixed-rate, unstated).
# See split_fixed_income().
CATEGORY = {
    "Ações": "Ações",
    "Multimercado": "Multimercado",
    "Renda Fixa": "Renda Fixa",
    "Referenciado": "Renda Fixa CDI",
    "Curto Prazo": "Renda Fixa CDI",
    "Cambial": "Cambial",
}
CDI_DECLARED = {"DI de um dia", "Taxa Selic"}
CATEGORY_BENCHMARK = {
    "Ações": "IBOV", "Multimercado": "CDI", "Renda Fixa CDI": "CDI",
    "Renda Fixa outros": "CDI", "Cambial": "USD",
}


def split_fixed_income(category: pd.Series, rentab: pd.Series) -> pd.Series:
    """Split "Renda Fixa" by declared benchmark (see CATEGORY)."""
    rf = category.eq("Renda Fixa")
    cdi = rentab.isin(CDI_DECLARED)
    out = category.copy()
    out[rf & cdi] = "Renda Fixa CDI"
    out[rf & ~cdi] = "Renda Fixa outros"
    return out
# Declared benchmark (RENTAB_FUNDO / Indicador_Desempenho) -> a series we hold.
# ANBIMA indices (IMA, IRF-M, "Índice de Mercado Andima ...") are NOT mapped:
# their data cannot be used here. Those funds keep the category benchmark.
DECLARED_BENCHMARK = {
    "DI de um dia": "CDI", "Taxa Selic": "CDI", "Ibovespa": "IBOV", "IBrX": "IBXX",
    "IBrX-50": "IBXL", "Dólar comercial": "USD",
    "Índice de Preços ao Consumidor Amplo (IPCA/IBGE)": "IPCA",
}
PASSIVE_NAME = re.compile(r"\b(?:INDEX|INDEXAD[OA]|[IÍ]NDICE|PASSIV[OA]|ETF|PIBB)\b", re.I)
FOREIGN_NAME = re.compile(r"\b(?:BDR|EXTERIOR|GLOBAL|INTERNACIONAL|OFFSHORE|NASDAQ|S&P|USA|WORLD|EUROPA|CHINA|ASIA)\b", re.I)


# ---------------------------------------------------------------------------
# Benchmarks and factors
# ---------------------------------------------------------------------------
def sgs_daily(code: int, start: str, end: str) -> pd.Series:
    """One BCB SGS series. Daily series are capped at 10 years per request."""
    import httpx

    s, e = pd.Timestamp(start), pd.Timestamp(end)
    parts = []
    while s <= e:
        chunk_end = min(e, s + pd.DateOffset(years=5) - pd.Timedelta(days=1))
        url = SGS.format(code=code, d0=s.strftime("%d/%m/%Y"), d1=chunk_end.strftime("%d/%m/%Y"))
        r = httpx.get(url, timeout=120, follow_redirects=True)
        r.raise_for_status()
        rows = r.json()
        if rows:
            parts.append(pd.DataFrame(rows))
        s = chunk_end + pd.Timedelta(days=1)
    if not parts:
        raise RuntimeError(f"SGS {code} returned no rows for {start}..{end}")
    df = pd.concat(parts)
    idx = pd.to_datetime(df["data"], format="%d/%m/%Y")
    return pd.Series(pd.to_numeric(df["valor"]).values, index=idx, name=str(code)).sort_index()


def cdi_monthly(daily_pct: pd.Series) -> pd.Series:
    """Compound the daily CDI rate (percent per day) into monthly returns."""
    g = (1 + daily_pct / 100).groupby(daily_pct.index.to_period("M")).prod() - 1
    return g.rename("CDI")


def level_to_monthly(levels: pd.Series, name: str, steps: pd.Series | None = None) -> pd.Series:
    """Month-end level -> monthly return. A month with a divisor step is NaN."""
    me = levels.groupby(levels.index.to_period("M")).last()
    r = me / me.shift() - 1
    if steps is not None:
        bad = steps.groupby(steps.index.to_period("M")).any()
        r[bad.reindex(r.index, fill_value=False)] = np.nan
    return r.rename(name)


def load_nefin_monthly() -> pd.DataFrame:
    """NEFIN value-weighted factors, monthly, as fractions. Cite NEFIN-USP."""
    p = download(NEFIN_MONTHLY, data_dir() / "raw" / "nefin_factors_monthly.csv", refresh=True)
    df = pd.read_csv(p)
    df.index = pd.PeriodIndex.from_fields(year=df["year"], month=df["month"], freq="M")
    return df.drop(columns=["year", "month"]).rename(columns={
        "Rm_minus_Rf": "MKT", "Risk_Free": "RF_NEFIN"})


def tesouro_factor(prices: pd.DataFrame, title: str, target_years: float) -> pd.Series:
    """Return of a roughly constant-maturity Tesouro Direto position.

    At each month-end t, pick the title of type `title` whose maturity is
    closest to `target_years` (and at least one year away), and hold that same
    title to t+1. The choice uses only what is known at t, so no look-ahead.
    The price is PU Base Manhã, Tesouro's reference price.
    """
    p = prices[prices["title"] == title].copy()
    p["month"] = p["date"].dt.to_period("M")
    me = p.sort_values("date").groupby(["maturity", "month"]).last()["pu"].unstack(0)
    out = {}
    for i in range(len(me.index) - 1):
        t, t1 = me.index[i], me.index[i + 1]
        row = me.loc[t].dropna()
        mat_t = t.to_timestamp(how="end")
        life = (pd.to_datetime(row.index) - mat_t).days / 365.25
        ok = row[(life >= 1.0)]
        if ok.empty:
            continue
        pick = (pd.Series(life, index=row.index)[ok.index] - target_years).abs().idxmin()
        nxt = me.loc[t1, pick]
        if pd.notna(nxt):
            out[t1] = nxt / row[pick] - 1
    return pd.Series(out, name=title).sort_index()


def load_tesouro_prices() -> pd.DataFrame:
    p = download(TESOURO_PRICES, data_dir() / "raw" / "PrecoTaxaTesouroDireto.csv", refresh=True)
    df = pd.read_csv(p, sep=";", decimal=",", dtype={"Tipo Titulo": str})
    return pd.DataFrame({
        "title": df["Tipo Titulo"],
        "maturity": pd.to_datetime(df["Data Vencimento"], format="%d/%m/%Y"),
        "date": pd.to_datetime(df["Data Base"], format="%d/%m/%Y"),
        "pu": pd.to_numeric(df["PU Base Manha"], errors="coerce"),
    }).dropna(subset=["pu"])


# ---------------------------------------------------------------------------
# SPIVA-style scorecard
# ---------------------------------------------------------------------------
def _compound(x: pd.Series) -> float:
    x = x.dropna()
    return float(np.prod(1 + x.values) - 1) if len(x) else np.nan


def _fund_window_returns(window: pd.DataFrame) -> pd.Series:
    """Compound each fund's observed returns. An entirely missing series stays missing."""
    returns = window["ret"]
    fund_ids = window["fund_id"]
    # Narrow and nullable dtypes follow NumPy's scalar promotion in _compound.
    if returns.dtype != np.dtype("float64"):
        return returns.groupby(fund_ids).apply(_compound)
    return (1 + returns).groupby(fund_ids).prod(min_count=1) - 1


def _annualize(cum: float, n_months: int) -> float:
    return (1 + cum) ** (12 / n_months) - 1 if pd.notna(cum) and n_months else np.nan


SCORECARD_COLUMNS = [
    "category", "horizon_y", "start", "end", "n_start", "pct_underperform", "survivorship",
    "style_consistency", "funds_with_missing_months", "benchmark", "benchmark_ann",
    "ew_ann", "aw_ann", "q75", "q50", "q25",
]


def spiva_scorecard(panel: pd.DataFrame, bench: pd.DataFrame, end: pd.Period,
                    horizons: Iterable[int] = (1, 3, 5, 10, 15),
                    bench_col: str = "benchmark") -> pd.DataFrame:
    """The SPIVA table for horizons (years) ending at month `end`.

    `panel` has one row per (fund_id, month) with: ret, prev_pl, category,
    eligible (bool: the fund passed the entry filters by that month), and the
    column named by `bench_col` (which benchmark series applies to the fund
    that month). `bench` holds the benchmark monthly returns, one column per
    series.

    The opportunity set is every eligible fund alive at the start month t0,
    in its category AT t0, whose benchmark has every month of the window (a
    fund whose benchmark has a missing month is left out of that row). A fund
    that is not alive at `end` counts as underperforming (SPIVA's rule). A survivor beats the benchmark only if its
    compounded return over (t0, end] is strictly higher than the benchmark's.
    """
    p = panel.sort_values(["fund_id", "month"])
    last = p.groupby("fund_id")["month"].max()
    cat_end = p[p["month"] == end].set_index("fund_id")["category"]
    rows = []
    for h in horizons:
        t0 = end - 12 * h
        start = p[(p["month"] == t0) & p["eligible"]]
        if start.empty:
            continue
        window = p[(p["month"] > t0) & (p["month"] <= end) & p["fund_id"].isin(start["fund_id"])]
        cum = _fund_window_returns(window)
        missing = window["ret"].isna().groupby(window["fund_id"]).any()
        bwin = bench.loc[(bench.index > t0) & (bench.index <= end)]
        # A benchmark counts only with every month of the window: a missing
        # month (a divisor step, a gap) would shorten the compounding.
        bfull = {b: _compound(bwin[b]) for b in bwin.columns if bwin[b].notna().sum() == 12 * h}
        for cat, grp in start.groupby("category"):
            # A fund whose benchmark has no full window leaves the cohort,
            # never compared against a partial benchmark.
            grp = grp[grp[bench_col].isin(list(bfull))]
            if grp.empty:
                continue
            ids = grp["fund_id"]
            bcols = grp.set_index("fund_id")[bench_col]
            survived = (last.reindex(ids) >= end).to_numpy()
            fund_cum = cum.reindex(ids).values
            b_cum = np.array([bfull[b] for b in bcols.values])
            beat = survived & (fund_cum > b_cum)
            sv = ids[survived]
            cohort = window[window["fund_id"].isin(ids)]
            ew = cohort.groupby("month")["ret"].mean()
            aw = cohort.dropna(subset=["ret", "prev_pl"]).groupby("month").apply(
                lambda d: np.average(d["ret"], weights=d["prev_pl"]) if d["prev_pl"].sum() > 0 else np.nan)
            ann = pd.Series([_annualize(c, 12 * h) for c in fund_cum[survived]])
            main_b = bcols.mode().iat[0]
            rows.append({
                "category": cat, "horizon_y": h, "start": str(t0), "end": str(end),
                "n_start": len(ids),
                "pct_underperform": 1 - beat.mean(),
                "survivorship": survived.mean(),
                "style_consistency": (cat_end.reindex(sv) == cat).mean() if len(sv) else np.nan,
                "funds_with_missing_months": int(missing.reindex(sv).sum()),
                "benchmark": main_b,
                "benchmark_ann": _annualize(bfull[main_b], 12 * h),
                "ew_ann": _annualize(_compound(ew), 12 * h),
                "aw_ann": _annualize(_compound(aw), 12 * h),
                "q75": ann.quantile(0.75), "q50": ann.quantile(0.50), "q25": ann.quantile(0.25),
            })
    return pd.DataFrame(rows, columns=SCORECARD_COLUMNS)


def trailing_return(panel: pd.DataFrame, end: pd.Period, months_: int) -> pd.Series:
    """Compounded return over (end - months_, end] for funds alive the whole window
    with no missing month. Others get NaN (they cannot be ranked fairly)."""
    w = panel[(panel["month"] > end - months_) & (panel["month"] <= end)]
    full = w.groupby("fund_id")["ret"].count() == months_
    return _fund_window_returns(w)[full]


def persistence_consecutive(panel: pd.DataFrame, base_end: pd.Period, category: str,
                            *, window: int = 12, periods: int = 3, top: float = 0.25
                            ) -> dict:
    """Share of top-quantile funds that stay top in each of the next periods.

    Period 1 is the `window` months ending at `base_end`. Funds in `category`
    at base_end are ranked within it. A fund stays only if it is in the top
    quantile of every later period; a fund that dies or cannot be ranked
    drops out. Under no persistence the expected share is top ** (k - 1).
    """
    cat = panel[(panel["month"] == base_end) & (panel["category"] == category) & panel["eligible"]]
    ids = set(cat["fund_id"])
    sub = panel[panel["fund_id"].isin(ids)]
    r1 = trailing_return(sub, base_end, window)
    tops = set(r1[r1 >= r1.quantile(1 - top)].index)
    out = {"base_end": str(base_end), "category": category, "n_ranked": len(r1), "n_top": len(tops)}
    still = set(tops)
    for k in range(2, periods + 1):
        rk = trailing_return(sub, base_end + window * (k - 1), window)
        still &= set(rk[rk >= rk.quantile(1 - top)].index)
        out[f"stay_top_{k}"] = len(still) / len(tops) if tops else np.nan
        out[f"chance_{k}"] = top ** (k - 1)
    return out


def transition_matrix(panel: pd.DataFrame, split: pd.Period, category: str, years: int = 5
                      ) -> pd.DataFrame:
    """Quartile in period 1 (years ending at `split`) -> state in period 2.

    States in period 2: Q1..Q4 (ranked among category survivors), 'Died'
    (no quota at the end of period 2), 'Changed category'. Q1 is the best.
    Rows are percentages of the period 1 quartile.
    """
    n = 12 * years
    elig = panel[(panel["month"] == split) & (panel["category"] == category) & panel["eligible"]]
    sub = panel[panel["fund_id"].isin(elig["fund_id"])]
    r1 = trailing_return(sub, split, n)
    q1 = pd.qcut(r1.rank(method="first", ascending=False), 4, labels=["Q1", "Q2", "Q3", "Q4"])
    end2 = split + n
    last = sub.groupby("fund_id")["month"].max()
    cat2 = sub[sub["month"] == end2].set_index("fund_id")["category"]
    r2 = trailing_return(sub, end2, n)
    same = r2[cat2.reindex(r2.index) == category]
    q2 = pd.qcut(same.rank(method="first", ascending=False), 4, labels=["Q1", "Q2", "Q3", "Q4"]) \
        if len(same) >= 4 else pd.Series(dtype=object)
    state = {}
    for f in r1.index:
        if last.get(f, split) < end2:
            state[f] = "Died"
        elif f in q2.index:
            state[f] = str(q2[f])
        elif cat2.get(f) is not None and cat2.get(f) != category:
            state[f] = "Changed category"
        else:
            state[f] = "Not ranked (gaps)"
    s = pd.Series(state)
    tab = pd.crosstab(q1.astype(str), s, normalize="index") * 100
    cols = [c for c in ["Q1", "Q2", "Q3", "Q4", "Died", "Changed category", "Not ranked (gaps)"] if c in tab]
    return tab[cols].round(1)


# ---------------------------------------------------------------------------
# Regressions: OLS with Newey-West errors, written out in numpy so the method
# is visible and the tests need no extra package.
# ---------------------------------------------------------------------------
def nw_lags(n: int) -> int:
    """Newey-West (1994) automatic lag rule: floor(4 (n/100)^(2/9))."""
    return int(np.floor(4 * (n / 100) ** (2 / 9)))


def ols_nw(y: np.ndarray, X: np.ndarray, lags: int | None = None) -> dict:
    """OLS of y on [1, X] with Newey-West (Bartlett kernel) standard errors.

    Returns coefficients (alpha first), NW t-stats, plain OLS t-stats, R2, n.
    """
    y = np.asarray(y, float)
    X = np.column_stack([np.ones(len(y)), np.asarray(X, float)])
    n, k = X.shape
    XtX_inv = np.linalg.inv(X.T @ X)
    b = XtX_inv @ X.T @ y
    e = y - X @ b
    L = nw_lags(n) if lags is None else lags
    u = X * e[:, None]
    S = u.T @ u
    for l in range(1, L + 1):
        w = 1 - l / (L + 1)
        G = u[l:].T @ u[:-l]
        S += w * (G + G.T)
    V_nw = XtX_inv @ S @ XtX_inv * n / (n - k)  # small-sample scaling
    s2 = e @ e / (n - k)
    V_ols = XtX_inv * s2
    tss = ((y - y.mean()) ** 2).sum()
    return {
        "coef": b, "t_nw": b / np.sqrt(np.diag(V_nw)), "t_ols": b / np.sqrt(np.diag(V_ols)),
        "r2": 1 - (e @ e) / tss if tss > 0 else np.nan, "n": n, "lags": L, "resid": e,
    }


def fit_funds(excess: pd.DataFrame, factors: pd.DataFrame, *, min_obs: int = 36) -> pd.DataFrame:
    """Time-series regression per fund (columns of `excess`) on `factors`.

    Alpha is monthly. `alpha_ann` is 12 x alpha (a simple scaling, not
    compounding). p-values use the normal distribution on the NW t-stat.
    """
    from math import erf, sqrt

    rows = []
    F = factors.dropna()
    for fid in excess.columns:
        y = excess[fid].reindex(F.index)
        m = y.notna()
        if m.sum() < min_obs:
            continue
        r = ols_nw(y[m].values, F[m].values)
        t = r["t_nw"][0]
        p = 2 * (1 - 0.5 * (1 + erf(abs(t) / sqrt(2))))
        row = {"fund_id": fid, "n": r["n"], "alpha": r["coef"][0], "alpha_ann": 12 * r["coef"][0],
               "t_alpha_nw": t, "t_alpha_ols": r["t_ols"][0], "p_alpha": p, "r2": r["r2"]}
        row.update({f"b_{c}": v for c, v in zip(F.columns, r["coef"][1:])})
        rows.append(row)
    return pd.DataFrame(rows).set_index("fund_id")


def ff_bootstrap(excess: pd.DataFrame, factors: pd.DataFrame, *, n_sims: int = 1000,
                 min_obs: int = 36, min_obs_sim: int = 8, seed: int = 0,
                 pcts: Iterable[float] = (1, 2, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 98, 99)
                 ) -> pd.DataFrame:
    """Luck vs skill, after Fama and French (2010), "Luck versus Skill in the
    Cross-Section of Mutual Fund Returns".

    1. Fit each fund; build its zero-alpha return: fitted factor part plus
       residual, alpha removed. In this world no fund has skill.
    2. Each simulation draws calendar months with replacement, the SAME months
       for every fund, so cross-fund correlation is kept. Refit and store the
       cross-section of t(alpha) percentiles.
    3. Compare the actual percentiles with the simulated distribution. If the
       actual 95th percentile beats most simulated 95th percentiles, the right
       tail has more skill than luck alone gives.

    Simulated and actual t-stats use the same plain OLS estimator, so the
    comparison is like for like. Funds need `min_obs` months to enter and
    `min_obs_sim` drawn months to count in a simulation.
    """
    F = factors.dropna()
    Y = excess.reindex(F.index)
    keep = Y.columns[Y.notna().sum() >= min_obs]
    Y = Y[keep]
    X = np.column_stack([np.ones(len(F)), F.values])
    Yv = Y.values
    T, N = Yv.shape
    actual_t = np.empty(N)
    Ynull = np.full_like(Yv, np.nan)
    for i in range(N):
        m = ~np.isnan(Yv[:, i])
        b, *_ = np.linalg.lstsq(X[m], Yv[m, i], rcond=None)
        e = Yv[m, i] - X[m] @ b
        s2 = e @ e / (m.sum() - X.shape[1])
        actual_t[i] = b[0] / np.sqrt(s2 * np.linalg.inv(X[m].T @ X[m])[0, 0])
        Ynull[m, i] = Yv[m, i] - b[0]
    pcts = list(pcts)
    sims = np.empty((n_sims, len(pcts)))
    rng = np.random.default_rng(seed)
    for s in range(n_sims):
        idx = rng.integers(0, T, T)
        Xs, Ys = X[idx], Ynull[idx]
        ts = []
        for i in range(N):
            m = ~np.isnan(Ys[:, i])
            if m.sum() < max(min_obs_sim, X.shape[1] + 2):
                continue
            Xm = Xs[m]
            XtX = Xm.T @ Xm
            if np.linalg.cond(XtX) > 1e12:
                continue
            inv = np.linalg.inv(XtX)
            b = inv @ Xm.T @ Ys[m, i]
            e = Ys[m, i] - Xm @ b
            s2 = e @ e / (m.sum() - X.shape[1])
            if s2 <= 0:
                continue
            ts.append(b[0] / np.sqrt(s2 * inv[0, 0]))
        sims[s] = np.percentile(ts, pcts)
    act = np.percentile(actual_t, pcts)
    return pd.DataFrame({
        "pct": pcts, "actual_t": act, "sim_mean_t": sims.mean(0),
        "pct_sims_below_actual": (sims < act).mean(0) * 100,
    }).set_index("pct").assign(n_funds=N, n_sims=n_sims)


def fdr_skill(p: np.ndarray, t: np.ndarray, *, lam: float = 0.5, gamma: float = 0.10) -> dict:
    """Barras, Scaillet and Wermers (2010) false-discovery decomposition.

    pi0 is Storey's estimate of the share of zero-alpha funds: p-values of
    null funds are uniform, so the density above `lam` is mostly nulls.
    At significance `gamma` (two-sided), nulls produce false positives at
    gamma/2 per side, so the truly skilled share is S+ minus pi0 gamma / 2.
    """
    p = np.asarray(p)
    t = np.asarray(t)
    pi0 = min(1.0, float((p > lam).mean() / (1 - lam)))
    s_plus = float(((p < gamma) & (t > 0)).mean())
    s_minus = float(((p < gamma) & (t < 0)).mean())
    return {
        "n": len(p), "pi0_zero_alpha": pi0,
        "S_plus": s_plus, "S_minus": s_minus,
        "pi_plus_skilled": max(0.0, s_plus - pi0 * gamma / 2),
        "pi_minus_unskilled": max(0.0, s_minus - pi0 * gamma / 2),
        "FDR_plus": min(1.0, pi0 * gamma / 2 / s_plus) if s_plus > 0 else np.nan,
    }


def benjamini_hochberg(p: pd.Series, q: float = 0.10) -> pd.Series:
    """True where the BH procedure rejects at FDR level q (independence or PRDS)."""
    s = p.sort_values()
    m = len(s)
    thresh = q * np.arange(1, m + 1) / m
    passed = s.values <= thresh
    k = np.max(np.nonzero(passed)[0]) + 1 if passed.any() else 0
    out = pd.Series(False, index=s.index)
    out.iloc[:k] = True
    return out.reindex(p.index)


def clone_groups(wide: pd.DataFrame, groups: pd.Series, *, min_overlap: int = 24,
                 min_corr: float = 0.99) -> pd.Series:
    """Map each fund to a strategy id: funds of one manager and category whose
    monthly returns correlate at `min_corr` or more over `min_overlap` months
    are clones (feeders of one master, fee classes). Union-find over pairs.
    """
    parent = {c: c for c in wide.columns}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for _, members in groups.groupby(groups):
        cols = [c for c in members.index if c in wide.columns]
        if len(cols) < 2:
            continue
        c = wide[cols].corr(min_periods=min_overlap)
        a, b = np.where(np.triu(c.values >= min_corr, k=1))
        for i, j in zip(a, b):
            ri, rj = find(cols[i]), find(cols[j])
            if ri != rj:
                parent[rj] = ri
    return pd.Series({c: find(c) for c in wide.columns}, name="strategy_id")

"""Read the fund performance inputs from SILO's landing tables (#1286 step 4).

Each loader returns the frame shape fundlib expects, so the job runs the same
method as the notebooks. Every read is bounded by a month or a key; an empty
input raises (no fallback numbers).

Sources:
  month-end quotas  cvm_fi_month_end_hist (2005-2018) and cvm_fi_diario (2019+)
  registry history  cvm_fi_cad_hist (reader rule below), CVM 175 snapshot as fallback
  benchmarks        bacen_sgs (CDI 12, PTAX 1, IPCA 433), b3_index_level
  factors           mkt_series source 'nefin', tesouro_direto_daily
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from src.fund_performance import fundlib as fl
from src.fund_performance.fundlib import HIST_SPECS

FIRST_DAILY_YEAR = 2019   # cvm_fi_diario starts here; earlier years are month-end rows
INDEX_CODES = ("IBOV", "IBXX", "IBXL", "SMLL", "IDIV")
NEFIN_COLUMNS = {
    "NEFIN_VW_M_MKT": "MKT", "NEFIN_VW_M_SMB": "SMB", "NEFIN_VW_M_HML": "HML",
    "NEFIN_VW_M_WML": "WML", "NEFIN_VW_M_IML": "IML", "NEFIN_VW_M_RF": "RF_NEFIN",
}
# fundlib's attribute names -> cvm_fi_cad_hist.attribute
_CAD_ATTRIBUTE = {a: ("denom_social" if a == "name" else a) for a in HIST_SPECS}
_FEES = ("taxa_adm", "taxa_perfm")

_ME_COLUMNS = ["cnpj", "id_subclasse", "month", "last_date", "quota", "pl", "holders",
               "inflow", "outflow", "tp", "n_days"]


def _query(client: Any, sql: str, params: tuple = ()) -> pd.DataFrame:
    with client.cursor() as cur:
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def _num(df: pd.DataFrame, cols) -> pd.DataFrame:
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


# --------------------------------------------------------------------------- quotas
_HIST_SQL = """
SELECT cnpj, '' AS id_subclasse, competencia, dt_comptc_last AS last_date,
       vl_quota AS quota, vl_patrim_liq AS pl, nr_cotst AS holders,
       COALESCE(captc_mes, 0) AS inflow, COALESCE(resg_mes, 0) AS outflow,
       NULL::text AS tp, n_reports AS n_days
  FROM cvm_fi_month_end_hist
 WHERE competencia = %s
"""

# fundlib.month_end over one month of cvm_fi_diario: per vehicle, the last
# filed day with a quota above zero; net assets and holders are the last
# non-null value (pandas 'last'); flows summed over the priced days.
_DAILY_SQL = """
SELECT cnpj, id_subclasse, %s::date AS competencia,
       MAX(dt_comptc) AS last_date,
       (ARRAY_AGG(vl_quota ORDER BY dt_comptc DESC))[1] AS quota,
       (ARRAY_AGG(vl_patrim_liq ORDER BY dt_comptc DESC) FILTER (WHERE vl_patrim_liq IS NOT NULL))[1] AS pl,
       (ARRAY_AGG(nr_cotst ORDER BY dt_comptc DESC) FILTER (WHERE nr_cotst IS NOT NULL))[1] AS holders,
       COALESCE(SUM(captc_dia), 0) AS inflow, COALESCE(SUM(resg_dia), 0) AS outflow,
       (ARRAY_AGG(tp_fundo ORDER BY dt_comptc DESC) FILTER (WHERE tp_fundo IS NOT NULL))[1] AS tp,
       COUNT(*) AS n_days
  FROM cvm_fi_diario
 WHERE dt_comptc >= %s AND dt_comptc < %s AND vl_quota > 0
 GROUP BY cnpj, id_subclasse
"""


def month_end_panel(client: Any, start: pd.Period, end: pd.Period) -> pd.DataFrame:
    """Month-end vehicle rows for every month in [start, end]. A month with
    no row raises: a hole in the quota history would break every return."""
    frames = []
    for p in pd.period_range(start, end, freq="M"):
        first = p.to_timestamp().date()
        if p.year < FIRST_DAILY_YEAR:
            df = _query(client, _HIST_SQL, (first,))
        else:
            nxt = (p + 1).to_timestamp().date()
            df = _query(client, _DAILY_SQL, (first, first, nxt))
        if df.empty:
            raise RuntimeError(f"fund performance: no month-end quota rows for {p}")
        df["month"] = p
        frames.append(df.drop(columns=["competencia"]))
    me = pd.concat(frames, ignore_index=True)
    me["id_subclasse"] = me["id_subclasse"].fillna("")
    me["tp"] = me["tp"].fillna("")
    me["last_date"] = pd.to_datetime(me["last_date"])
    me = _num(me, ["quota", "pl", "holders", "inflow", "outflow"])
    me["n_days"] = me["n_days"].astype(int)
    return me[_ME_COLUMNS]


# --------------------------------------------------------------------------- registry
# Reader rule (migration 92): the load is upsert only, so when CVM closes an
# interval the closed row sits beside the open one. Drop the open row then.
_CAD_SQL = """
SELECT h.cnpj, h.value, h.dt_ini AS start, h.dt_fim AS "end"
  FROM cvm_fi_cad_hist h
 WHERE h.attribute = %s
   AND NOT (h.dt_fim IS NULL AND EXISTS (
        SELECT 1 FROM cvm_fi_cad_hist c
         WHERE c.attribute = h.attribute AND c.cnpj = h.cnpj AND c.dt_ini = h.dt_ini
           AND c.value IS NOT DISTINCT FROM h.value AND c.dt_fim IS NOT NULL))
"""


def registry_history(client: Any) -> dict[str, pd.DataFrame]:
    """Each attribute as (cnpj, value, start, end), like fundlib.load_registry_history."""
    out = {}
    for attr, cad in _CAD_ATTRIBUTE.items():
        df = _query(client, _CAD_SQL, (cad,))
        if df.empty:
            raise RuntimeError(f"fund performance: cvm_fi_cad_hist has no '{cad}' rows")
        df["start"] = pd.to_datetime(df["start"])
        df["end"] = pd.to_datetime(df["end"])
        if attr in _FEES:
            df["value"] = pd.to_numeric(df["value"], errors="coerce")
        out[attr] = df.dropna(subset=["start"])
    return out


_SNAPSHOT_SQL = """
SELECT c.cnpj_classe AS cnpj, c.classificacao AS classe,
       c.raw->>'Indicador_Desempenho' AS rentab, c.raw->>'Exclusivo' AS exclusivo,
       c.raw->>'Forma_Condominio' AS condom,
       CASE c.classe_cotas WHEN TRUE THEN 'S' WHEN FALSE THEN 'N' END AS fic,
       c.denominacao_social AS name, f.raw->>'Gestor' AS gestor
  FROM cvm_registro_classe c
  LEFT JOIN cvm_registro_fundo f ON f.id_registro_fundo = c.id_registro_fundo
 WHERE c.tipo_classe LIKE '%%FIF%%' AND c.cnpj_classe IS NOT NULL
"""


def registro_snapshot(client: Any) -> pd.DataFrame:
    """Today's CVM 175 class registry (fallback only, like fundlib.load_registro_classe)."""
    df = _query(client, _SNAPSHOT_SQL)
    if df.empty:
        raise RuntimeError("fund performance: cvm_registro_classe has no FIF class")
    return df.drop_duplicates("cnpj")


# --------------------------------------------------------------------------- benchmarks
def _sgs(client: Any, code: int, start, end) -> pd.Series:
    df = _query(client, "SELECT reference_date, value FROM bacen_sgs "
                        "WHERE series_code = %s AND reference_date BETWEEN %s AND %s "
                        "AND ativo AND value IS NOT NULL ORDER BY reference_date", (code, start, end))
    if df.empty:
        raise RuntimeError(f"fund performance: bacen_sgs {code} has no rows in {start}..{end}")
    return pd.Series(df["value"].astype(float).values, index=pd.to_datetime(df["reference_date"]))


def benchmarks(client: Any, start: pd.Period, end: pd.Period) -> pd.DataFrame:
    """Monthly benchmark returns, one column per series (notebook 01)."""
    d0 = (start - 2).to_timestamp().date()
    d1 = end.to_timestamp(how="end").date()
    series = {"CDI": fl.cdi_monthly(_sgs(client, fl.SGS_CDI, d0, d1))}
    for code in INDEX_CODES:
        lv = _query(client, "SELECT trade_date, level, divisor_step FROM b3_index_level "
                            "WHERE index_code = %s AND trade_date BETWEEN %s AND %s "
                            "ORDER BY trade_date", (code, d0, d1))
        if lv.empty:
            raise RuntimeError(f"fund performance: b3_index_level has no {code} rows in {d0}..{d1}")
        lv = lv.set_index(pd.to_datetime(lv["trade_date"]))
        series[code] = fl.level_to_monthly(lv["level"].astype(float), code, lv["divisor_step"].astype(bool))
    series["USD"] = fl.level_to_monthly(_sgs(client, fl.SGS_PTAX, d0, d1), "USD")
    ipca = _sgs(client, fl.SGS_IPCA, d0, d1)
    series["IPCA"] = (ipca / 100).groupby(ipca.index.to_period("M")).last().rename("IPCA")
    return pd.DataFrame(series).loc[start:end]


def nefin_factors(client: Any) -> pd.DataFrame:
    df = _query(client, "SELECT series_id, observation_date, value FROM mkt_series "
                        "WHERE source = 'nefin' AND series_id = ANY(%s)", (list(NEFIN_COLUMNS),))
    if df.empty:
        raise RuntimeError("fund performance: mkt_series has no NEFIN factors (run the market ingest)")
    df["month"] = pd.PeriodIndex(pd.to_datetime(df["observation_date"]), freq="M")
    wide = df.pivot(index="month", columns="series_id", values="value").astype(float)
    return wide.rename(columns=NEFIN_COLUMNS)[list(NEFIN_COLUMNS.values())]


def tesouro_prices(client: Any) -> pd.DataFrame:
    df = _query(client, "SELECT tipo_titulo AS title, data_vencimento AS maturity, "
                        "data_base AS date, pu_base AS pu FROM tesouro_direto_daily "
                        "WHERE tipo_titulo IN ('Tesouro Prefixado', 'Tesouro IPCA+') "
                        "AND pu_base IS NOT NULL")
    if df.empty:
        raise RuntimeError("fund performance: tesouro_direto_daily has no Prefixado or IPCA+ prices")
    df["maturity"] = pd.to_datetime(df["maturity"])
    df["date"] = pd.to_datetime(df["date"])
    df["pu"] = df["pu"].astype(float)
    return df

"""Reconciliation checks: one read-only SELECT each, one row each: (bad, total, detail).

A `join` check passes when matched/total >= JOIN_THRESHOLD. Every other kind
passes when bad == 0. total == 0 always fails, so an empty table is never green.
Contract and reference sources: docs/reference/RECONCILIATION.md.

`python tests/reconciliation/checks.py [pipeline]` prints the checks as one
UNION ALL, for running through the Supabase MCP `execute_sql` and saving the rows.
"""

from __future__ import annotations

import sys
from typing import NamedTuple

JOIN_THRESHOLD = 0.99  # PENDING owner confirmation.
WINDOW_DAYS = 90
# Share of FI rows allowed to hold quota <= 0 while PL > 0. The source files carry
# such rows (inf_diario 2026-10: 14 in the CSV, 14 stored). PENDING owner confirmation.
FI_QUOTA_SIGN_TOLERANCE = 0.0001

# B3 non-session weekdays. The four dates up to 2026-11-20 have no IBOV level.
# Extend this list from B3's calendar; past HOLIDAYS_THROUGH the calendar checks fail.
HOLIDAYS = ("2026-09-07", "2026-10-12", "2026-11-02", "2026-11-20",
            "2026-12-24", "2026-12-25", "2026-12-31")
HOLIDAYS_THROUGH = "2026-12-31"

TODAY = "(now() AT TIME ZONE 'America/Sao_Paulo')::date"
SINCE = f"({TODAY} - {WINDOW_DAYS})"


class Check(NamedTuple):
    pipeline: str
    kind: str  # join | dupes | values | calendar
    name: str
    sql: str

    @property
    def id(self) -> str:
        return f"{self.pipeline}.{self.kind}.{self.name}"


def passes(check: Check, bad: int, total: int) -> bool:
    if total <= 0:
        return False
    if check.kind == "join":
        return (total - bad) / total >= JOIN_THRESHOLD
    return bad == 0


def calendar_sql(present: str, lag: int) -> str:
    """`present` selects (d, n): rows per day. A day under half the median is a gap.
    `lag` newest sessions are not yet due (publication delay)."""
    holidays = ",".join(f"DATE '{h}'" for h in HOLIDAYS)
    return f"""
    WITH expected AS (
        SELECT g::date AS d FROM generate_series({SINCE}, {TODAY} - 1, INTERVAL '1 day') g
         WHERE extract(isodow FROM g) < 6 AND g::date NOT IN ({holidays})
         ORDER BY 1 DESC OFFSET {lag}),
    present AS ({present}),
    gaps AS (
        SELECT e.d FROM expected e LEFT JOIN present p USING (d)
         WHERE coalesce(p.n, 0) < 0.5 * (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY n) FROM present)
            OR p.n IS NULL)
    SELECT CASE WHEN {TODAY} - 1 > DATE '{HOLIDAYS_THROUGH}'
                THEN (SELECT count(*) FROM expected) ELSE (SELECT count(*) FROM gaps) END AS bad,
           (SELECT count(*) FROM expected) AS total,
           CASE WHEN {TODAY} - 1 > DATE '{HOLIDAYS_THROUGH}'
                THEN 'holiday list ends {HOLIDAYS_THROUGH}: extend HOLIDAYS'
                ELSE (SELECT count(*) || ' gaps, ' || min(d) || '..' || max(d) FROM gaps HAVING count(*) > 0) END AS detail"""


def dupes_sql(table: str, key: str, where: str) -> str:
    return f"""
    SELECT coalesce(sum(n - 1) FILTER (WHERE n > 1), 0)::bigint AS bad,
           coalesce(sum(n), 0)::bigint AS total, NULL::text AS detail
      FROM (SELECT count(*) AS n FROM {table} WHERE {where} GROUP BY {key}) k"""


def values_sql(table: str, bad: str, where: str) -> str:
    return f"""
    SELECT count(*) FILTER (WHERE {bad}) AS bad, count(*) AS total, NULL::text AS detail
      FROM {table} WHERE {where}"""


def year_like_sql(table: str, date_col: str, key: str) -> str:
    """A holder count that is really a year: equals the row's year (+-1) AND is over
    10x the same filer's median. The range alone flagged 823 ordinary FI rows."""
    return f"""
    WITH w AS (SELECT {key} AS k, {date_col} AS d, nr_cotst FROM {table} WHERE {date_col} >= {SINCE}),
    c AS (SELECT * FROM w WHERE nr_cotst BETWEEN 1990 AND 2100
             AND abs(nr_cotst - extract(year FROM d)) <= 1),
    med AS (SELECT k, percentile_cont(0.5) WITHIN GROUP (ORDER BY nr_cotst) AS m
              FROM w WHERE k IN (SELECT k FROM c) GROUP BY k)
    SELECT (SELECT count(*) FROM c JOIN med USING (k) WHERE c.nr_cotst > 10 * greatest(med.m, 1)) AS bad,
           (SELECT count(nr_cotst) FROM w) AS total, NULL::text AS detail"""


# Latest month whose perfil file is substantially complete.
PERFIL_MONTH = f"""
    (SELECT period FROM (
        SELECT period, count(*) AS n, max(count(*)) OVER () AS mx
          FROM cvm_fi_perfil WHERE period >= {TODAY} - 150 GROUP BY period) p
      WHERE n >= 0.9 * mx ORDER BY period DESC LIMIT 1)"""


def perfil_join_sql(extra: str) -> str:
    return f"""
    WITH m AS (SELECT {PERFIL_MONTH} AS p),
    d AS (SELECT DISTINCT cnpj FROM cvm_fi_diario, m
           WHERE dt_comptc >= date_trunc('month', m.p)::date AND dt_comptc <= m.p {extra})
    SELECT count(*) FILTER (WHERE d.cnpj IS NULL) AS bad, count(*) AS total, max(m.p)::text AS detail
      FROM cvm_fi_perfil f JOIN m ON f.period = m.p LEFT JOIN d ON d.cnpj = f.cnpj"""


WEEKEND_OR_FUTURE = "extract(isodow FROM {c}) > 5 OR {c} > " + TODAY

FI_W = f"dt_comptc >= {SINCE}"
B3_W = f"trade_date >= {SINCE}"

# Latest complete capture per session: B3 revisions replace, they do not add.
# fact_credit_market_full reads both storage layouts: legacy fact_credit_market rows
# and the fact_credit_observation rows a newer capture links to (migration 103).
OTC_LATEST = f"""
    (SELECT DISTINCT ON (trade_date) trade_date, capture_id FROM (
        SELECT DISTINCT f.trade_date, f.capture_id, c.observed_at
          FROM fact_credit_market_full f JOIN b3_credit_capture c USING (capture_id)
         WHERE c.status = 'complete' AND f.trade_date >= {SINCE}) z
      ORDER BY trade_date, observed_at DESC)"""
OTC_FROM = f"fact_credit_market_full f JOIN {OTC_LATEST} l USING (trade_date, capture_id)"

# COTAHIST publishes open/high/low/close = 0 with an average on some fractional
# rows (checked in COTAHIST_D08092026, BDLL3F). Stored as published.
COTAHIST_SOURCE_ZERO = """(codbdi = '96' AND tpmerc = '020' AND preco_abertura = 0
    AND preco_maximo = 0 AND preco_minimo = 0 AND preco_fechamento = 0 AND preco_medio > 0)"""

CHECKS: tuple[Check, ...] = (
    # CVM history: FI informe diario. Reference: perfil mensal, a separate CVM file.
    Check("cvm_history", "join", "perfil_to_diario", perfil_join_sql("")),
    Check("cvm_history", "dupes", "fi_diario",
          dupes_sql("cvm_fi_diario", "cnpj, dt_comptc, id_subclasse", FI_W)),
    Check("cvm_history", "values", "dates", values_sql(
        "cvm_fi_diario", WEEKEND_OR_FUTURE.format(c="dt_comptc"), FI_W)),
    Check("cvm_history", "values", "quota_sign", f"""
        SELECT CASE WHEN b > {FI_QUOTA_SIGN_TOLERANCE} * t THEN b ELSE 0 END AS bad, t AS total,
               b || ' rows with quota <= 0 and PL > 0' AS detail
          FROM (SELECT count(*) FILTER (WHERE vl_quota <= 0 AND vl_patrim_liq > 0) AS b,
                       count(*) AS t FROM cvm_fi_diario WHERE {FI_W}) x"""),
    Check("cvm_history", "calendar", "fi_diario", calendar_sql(
        f"SELECT dt_comptc AS d, count(*) AS n FROM cvm_fi_diario WHERE {FI_W} GROUP BY 1", lag=3)),

    # COTAHIST. Reference: IBOV portfolio constituents must each have a cash quote.
    Check("b3_cotahist", "join", "ibov_members", f"""
        SELECT count(*) FILTER (WHERE NOT EXISTS (
                   SELECT 1 FROM b3_cotahist q WHERE q.codneg = i.codneg
                      AND q.trade_date = i.reference_date AND q.tpmerc = '010')) AS bad,
               count(*) AS total, NULL::text AS detail
          FROM (SELECT DISTINCT reference_date, codneg FROM b3_index_portfolio
                 WHERE index_code = 'IBOV' AND reference_date >= {SINCE}
                   AND reference_date < {TODAY}) i"""),
    Check("b3_cotahist", "dupes", "cotahist",
          dupes_sql("b3_cotahist", "codneg, trade_date, tpmerc, codbdi, prazot", B3_W)),
    Check("b3_cotahist", "values", "prices", values_sql(
        "b3_cotahist",
        "least(preco_abertura, preco_maximo, preco_minimo, preco_medio, preco_fechamento) <= 0 "
        f"AND NOT {COTAHIST_SOURCE_ZERO}", B3_W)),
    Check("b3_cotahist", "values", "dates", values_sql(
        "b3_cotahist", WEEKEND_OR_FUTURE.format(c="trade_date"), B3_W)),
    Check("b3_cotahist", "calendar", "cotahist", calendar_sql(
        f"SELECT trade_date AS d, count(*) AS n FROM b3_cotahist WHERE {B3_W} GROUP BY 1", lag=0)),

    # TradeInformationConsolidatedFile, FORWARD segment. COTAHIST lacks it (migration 57),
    # so the reference is the registry's active fixed income ETFs, seen in the window.
    Check("b3_trade_consolidated", "join", "fixed_income_etfs", f"""
        SELECT count(*) FILTER (WHERE NOT EXISTS (
                   SELECT 1 FROM b3_trade_consolidated t WHERE t.ticker = e.ticker AND t.{B3_W})) AS bad,
               count(*) AS total, NULL::text AS detail
          FROM cvm_etf_registry e WHERE e.segment = 'fixed_income_br' AND e.is_active"""),
    Check("b3_trade_consolidated", "dupes", "trade_consolidated",
          dupes_sql("b3_trade_consolidated", "ticker, trade_date", B3_W)),
    Check("b3_trade_consolidated", "values", "prices", values_sql(
        "b3_trade_consolidated", "least(min_price, max_price, avg_price, last_price) <= 0", B3_W)),
    Check("b3_trade_consolidated", "values", "dates", values_sql(
        "b3_trade_consolidated", WEEKEND_OR_FUTURE.format(c="trade_date"), B3_W)),
    Check("b3_trade_consolidated", "calendar", "trade_consolidated", calendar_sql(
        f"SELECT trade_date AS d, count(*) AS n FROM b3_trade_consolidated WHERE {B3_W} GROUP BY 1", lag=0)),

    # OTC debentures. Reference: each capture's own source row count.
    Check("otc_prices", "join", "capture_rows", f"""
        SELECT coalesce(sum(dropped_rows), 0)::bigint AS bad,
               coalesce(sum(source_rows), 0)::bigint AS total, NULL::text AS detail
          FROM b3_credit_capture WHERE status = 'complete' AND requested_to >= {SINCE}"""),
    Check("otc_prices", "dupes", "latest_capture", dupes_sql(
        OTC_FROM,
        "f.instrument_code, f.trade_date, f.settlement_date, f.trade_classification, f.metric",
        f"f.{B3_W}")),
    Check("otc_prices", "values", "prices", values_sql(
        OTC_FROM, "f.value <= 0",
        f"f.{B3_W} AND f.metric IN ('min_price','avg_price','max_price','last_price','reference_price')")),
    Check("otc_prices", "values", "dates", values_sql(
        OTC_FROM, WEEKEND_OR_FUTURE.format(c="f.trade_date"), f"f.{B3_W}")),
    Check("otc_prices", "calendar", "sessions", calendar_sql(
        f"SELECT f.trade_date AS d, count(*) AS n FROM {OTC_FROM} GROUP BY 1", lag=2)),

    # Fund cotistas. Reference: perfil mensal filers must have a diario holder count.
    Check("fund_cotistas", "join", "perfil_to_diario_count",
          perfil_join_sql("AND nr_cotst IS NOT NULL")),
    Check("fund_cotistas", "dupes", "perfil", dupes_sql(
        "cvm_fi_perfil", "cnpj, period", f"period >= {SINCE}")),
    Check("fund_cotistas", "dupes", "fii", dupes_sql(
        "cvm_fii_mensal", "cnpj, period, doc_subtype, versao", f"period >= {SINCE}")),
    Check("fund_cotistas", "dupes", "fiagro", dupes_sql(
        "cvm_fiagro_mensal", "cnpj, period", f"period >= {SINCE}")),
    Check("fund_cotistas", "values", "negative", f"""
        SELECT count(*) FILTER (WHERE c < 0) AS bad, count(c) AS total, NULL::text AS detail FROM (
            SELECT nr_cotst AS c FROM cvm_fi_diario WHERE {FI_W}
            UNION ALL SELECT nr_cotst FROM cvm_fii_mensal WHERE period >= {SINCE}
            UNION ALL SELECT nr_cotst FROM cvm_fiagro_mensal WHERE period >= {SINCE}) u"""),
    Check("fund_cotistas", "values", "year_like_fi",
          year_like_sql("cvm_fi_diario", "dt_comptc", "cnpj || '|' || id_subclasse")),
    Check("fund_cotistas", "values", "year_like_fii",
          year_like_sql("cvm_fii_mensal", "period", "cnpj")),
    Check("fund_cotistas", "values", "year_like_fiagro",
          year_like_sql("cvm_fiagro_mensal", "period", "cnpj")),
    # Period conventions as stored: FII/FIAgro first of month, perfil month end.
    Check("fund_cotistas", "values", "period_convention", f"""
        SELECT count(*) FILTER (WHERE NOT ok) AS bad, count(*) AS total, NULL::text AS detail FROM (
            SELECT extract(day FROM period) = 1 AS ok FROM cvm_fii_mensal WHERE period >= {SINCE}
            UNION ALL SELECT extract(day FROM period) = 1 FROM cvm_fiagro_mensal WHERE period >= {SINCE}
            UNION ALL SELECT extract(day FROM period + 1) = 1 FROM cvm_fi_perfil WHERE period >= {SINCE}) u"""),
    Check("fund_cotistas", "calendar", "fi_daily_counts", calendar_sql(
        f"SELECT dt_comptc AS d, count(nr_cotst) AS n FROM cvm_fi_diario WHERE {FI_W} GROUP BY 1", lag=3)),
)

PIPELINES = tuple(dict.fromkeys(c.pipeline for c in CHECKS))


def combined_sql(checks: tuple[Check, ...]) -> str:
    return "\nUNION ALL\n".join(
        f"SELECT '{c.id}' AS id, q.bad, q.total, q.detail FROM ({c.sql}) q" for c in checks)


if __name__ == "__main__":
    wanted = sys.argv[1:] or PIPELINES
    print(combined_sql(tuple(c for c in CHECKS if c.pipeline in wanted)))

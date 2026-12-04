"""
BACEN data ingestor — fetches SGS time series, PTAX exchange rates, and
Expectativas (Focus bulletin) and persists to Supabase.

Fetching is src/fetchers/bacen_fetcher.BacenClient (SGS and Olinda over
httpx); audit rows go through src/pipeline/ingest_log.
"""

import asyncio
import logging
import os
import sys
from datetime import date, datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Sequence, Union

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.fetchers.bacen_fetcher import BacenClient, BacenFetchError, BacenHostUnresolved
from src.pipeline.ingest_log import Outcome, PartialIngestError, audited, describe
from src.store.pg_client import get_pg_client, upsert_rows

_pg_upsert_rows = upsert_rows

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Series / currency / endpoint configuration
# ---------------------------------------------------------------------------

# The IPCA set behind api.inflation and the /macro inflation charts:
# label → (SGS code, family, unit, BACEN's series name).
#
# Every code was verified live on 2026-09-21 against api.bcb.gov.br (values
# for 2026-06..08) and named from BACEN's open-data catalogue
# (dadosabertos.bcb.gov.br, exact bcdata.sgs.<code> resource match) or, for
# the nine IBGE groups, matched value-for-value on three months against IBGE
# SIDRA table 7060. THE GROUP CODES ARE NOT IN IBGE'S ORDER: 1640 is
# Comunicação (IBGE group 9), 1641 Saúde (6), 1642 Despesas pessoais (7) and
# 1643 Educação (8). Do not "fix" the order by intuition — it is measured.
# 13522 is BACEN's own 12-month accumulation and chains exactly from 433
# (4.22 for 2026-08, both ways). The EX1/EX3/P55 cores (27838/27839/28750 by
# convention) are deliberately absent: the catalogue does not name them.
#
# The same list is mirrored, as a VALUES driver, in api.inflation
# (19_api_contract.sql) and in dashboard/sources/supabase/macro_inflation_*.sql;
# tests/test_inflation_contract.py pins the three code sets to each other.
INFLATION_SERIES: Dict[str, tuple] = {
    # headline
    "IPCA":                     (433,   "headline",       "pct_month",  "IPCA - Variação mensal"),
    "IPCA_12M":                 (13522, "headline",       "pct_12m",    "IPCA - Variação acumulada em 12 meses"),
    "IPCA15":                   (7478,  "headline",       "pct_month",  "IPCA-15 - Variação mensal"),
    # BCB core measures
    "IPCA_CORE_MS":             (4466,  "core",           "pct_month",  "IPCA - Núcleo médias aparadas com suavização"),
    "IPCA_CORE_MA":             (11426, "core",           "pct_month",  "IPCA - Núcleo médias aparadas sem suavização"),
    "IPCA_CORE_EX0":            (11427, "core",           "pct_month",  "IPCA - Núcleo por exclusão - sem monitorados e alimentos no domicílio"),
    "IPCA_CORE_EX2":            (16121, "core",           "pct_month",  "IPCA - Núcleo por exclusão - ex2"),
    "IPCA_CORE_DP":             (16122, "core",           "pct_month",  "IPCA - Núcleo de dupla ponderação"),
    # BCB classifications
    "IPCA_MONITORADOS":         (4449,  "classification", "pct_month",  "IPCA - Preços monitorados - Total"),
    "IPCA_LIVRES":              (11428, "classification", "pct_month",  "IPCA - Itens livres"),
    "IPCA_COMERCIALIZAVEIS":    (4447,  "classification", "pct_month",  "IPCA - Comercializáveis"),
    "IPCA_NAO_COMERCIALIZAVEIS": (4448, "classification", "pct_month",  "IPCA - Não comercializáveis"),
    "IPCA_NAO_DURAVEIS":        (10841, "classification", "pct_month",  "IPCA - Bens não-duráveis"),
    "IPCA_SEMI_DURAVEIS":       (10842, "classification", "pct_month",  "IPCA - Bens semi-duráveis"),
    "IPCA_DURAVEIS":            (10843, "classification", "pct_month",  "IPCA - Duráveis"),
    "IPCA_SERVICOS":            (10844, "classification", "pct_month",  "IPCA - Serviços"),
    "IPCA_DIFUSAO":             (21379, "diffusion",      "pct_items",  "IPCA - Índice de difusão"),
    # IBGE expenditure groups (codes value-matched to SIDRA 7060, 2026-06..08)
    "IPCA_G_ALIMENTACAO":       (1635,  "group",          "pct_month",  "IPCA - 1. Alimentação e bebidas"),
    "IPCA_G_HABITACAO":         (1636,  "group",          "pct_month",  "IPCA - 2. Habitação"),
    "IPCA_G_ARTIGOS_RESIDENCIA": (1637, "group",          "pct_month",  "IPCA - 3. Artigos de residência"),
    "IPCA_G_VESTUARIO":         (1638,  "group",          "pct_month",  "IPCA - 4. Vestuário"),
    "IPCA_G_TRANSPORTES":       (1639,  "group",          "pct_month",  "IPCA - 5. Transportes"),
    "IPCA_G_COMUNICACAO":       (1640,  "group",          "pct_month",  "IPCA - 9. Comunicação"),
    "IPCA_G_SAUDE":             (1641,  "group",          "pct_month",  "IPCA - 6. Saúde e cuidados pessoais"),
    "IPCA_G_DESPESAS_PESSOAIS": (1642,  "group",          "pct_month",  "IPCA - 7. Despesas pessoais"),
    "IPCA_G_EDUCACAO":          (1643,  "group",          "pct_month",  "IPCA - 8. Educação"),
}

# BACEN fiscal statistics (Estatísticas fiscais), served by api.macro_series.
# Codes and names verified 2026-10-27 against api.bcb.gov.br (Aug/26: 82.87,
# 0.62, 9.48). NFSP = necessidades de financiamento do setor público, so a
# positive value is a deficit. Month M is dated 01/M and published about 60
# days later: the daily 30-day window never reaches it, so ingest_sgs fetches
# this set from SGS_LAGGED_LOOKBACK_DAYS back.
FISCAL_SERIES: Dict[str, int] = {
    "DBGG_PIB":          13762,  # Dívida bruta do governo geral (% PIB), metodologia a partir de 2008
    "NFSP_PRIMARIO_12M": 5793,   # NFSP sem desvalorização cambial, 12 meses, resultado primário, setor público consolidado
    "NFSP_NOMINAL_12M":  5727,   # the same, resultado nominal
    # Dívida líquida do setor público (% PIB), total, setor público consolidado.
    # Checked 2026-11-12 against BACEN's open-data catalogue (SGS 4513, monthly,
    # percent, from 2001-12) and api.bcb.gov.br (Sep/26: 69.98).
    "DLSP_PIB":          4513,
}
SGS_LAGGED_LOOKBACK_DAYS = 150

# The Índice de Commodities - Brasil (IC-Br): BACEN's monthly average of
# commodity prices in reais, weighted for Brazil, an index level dated the 1st
# of the reference month and published early in the following month. Codes
# verified 2026-09-27 against api.bcb.gov.br. Why these:
# docs/reference/research/dustin_br_data_sources.md §3.E. Served by
# api.macro_series since catalog v93 (#1283), as published, never rebased.
# Fetched in a call of its own, last, so a failure here does not stop the
# other series landing (#1031).
COMMODITY_SERIES: Dict[str, int] = {
    "ICBR":         27574,
    "ICBR_AGRO":    27575,
    "ICBR_METAL":   27576,
    "ICBR_ENERGIA": 27577,
}

SGS_SERIES: Dict[str, int] = {
    "SELIC_META":   432,
    "SELIC_DIARIA": 11,
    "CDI":          12,
    "IPCA":         433,
    "IGPM":         189,
    "INPC":         188,
    "USDBRL":       1,
    "EURBRL":       21619,
    "POUPANCA":     25,
    "PIB":          4380,
    # Fiscal, % of GDP, monthly: published about 60 days after the reference
    # month, so ingest_sgs fetches them with a longer window (FISCAL_SERIES).
    **FISCAL_SERIES,
    # IC-Br, index levels, monthly (COMMODITY_SERIES).
    **COMMODITY_SERIES,
    # The inflation set. IPCA (433) is in both and must agree.
    **{label: spec[0] for label, spec in INFLATION_SERIES.items()},
}
assert SGS_SERIES["IPCA"] == INFLATION_SERIES["IPCA"][0] == 433
assert len(set(SGS_SERIES.values())) == len(SGS_SERIES), "one code per label"
# SGS_SERIES minus INFLATION_SERIES IS api.macro_series' registry
# (26_api_events_macro.sql, pinned by tests/test_wave3_contract.py), so the
# commodity set is served: in SGS_SERIES, out of the inflation and fiscal sets.
assert all(SGS_SERIES[k] == v for k, v in COMMODITY_SERIES.items())
assert not set(COMMODITY_SERIES) & (set(INFLATION_SERIES) | set(FISCAL_SERIES))

PTAX_CURRENCIES: List[str] = ["USD", "EUR", "GBP", "JPY", "ARS"]

# Audit rows: one per source per run, written by src/pipeline/ingest_log
# (entity 'bacen'; period = the fetch window's start month — see that module
# for why a trailing window is keyed that way). The registry below is the
# single place the three sources are enumerated: doc_type, landing table,
# and how to run it. Nothing else may zip parallel lists.
LOG_ENTITY = "bacen"

# SGS outage policy (issue #537). api.bcb.gov.br stopped resolving on 2026-10-03.
# A name that is not in DNS is the source's outage, and no retry heals it, so the
# SGS slice may end `skipped` instead of failing the whole daily run, but only
# while the last successful SGS load is recent. After SGS_TOLERATE_DAYS_DEFAULT
# days without one it raises again, so a source that is gone for good cannot go
# quiet. When the host comes back the next load starts at the last successful
# one (capped), so the days missed are fetched; the upsert is keyed on
# (series_code, reference_date) and a re-read changes nothing it already has.
SGS_TOLERATE_DAYS_DEFAULT = 7      # BACEN_SGS_TOLERATE_DAYS; 0 = never tolerate
SGS_CATCHUP_MAX_DAYS_DEFAULT = 366  # BACEN_SGS_CATCHUP_MAX_DAYS; deeper gaps: run_backfill


def _env_days(name: str, default: int) -> int:
    """A non-negative day count from the environment. A mistyped value raises."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        days = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number of days, got {raw!r}") from None
    if days < 0:
        raise ValueError(f"{name} must not be negative, got {days}")
    return days


def sgs_catchup_start(start: str, last_ok: Optional[date], today: date) -> str:
    """The SGS window start, moved back to the last successful load when that is older.

    ``start`` is returned unchanged on a normal day (last load yesterday, inside
    the 30-day window), for a historical ``run_backfill`` start that is already
    older, and when no successful load is on record (nothing to catch up to, and
    never an automatic 46-year read). The move is capped at
    ``BACEN_SGS_CATCHUP_MAX_DAYS`` days back.
    """
    if last_ok is None:
        return start
    window_start = date.fromisoformat(start[:10])
    floor = today - timedelta(days=_env_days("BACEN_SGS_CATCHUP_MAX_DAYS", SGS_CATCHUP_MAX_DAYS_DEFAULT))
    gap_start = max(last_ok - timedelta(days=1), floor)
    return start if window_start <= gap_start else gap_start.isoformat()

EXPECTATIVAS_ENDPOINTS: List[str] = [
    "ExpectativasMercadoAnuais",
    # NOTE the singular "Expectativa": that is BACEN's actual resource name.
    # "ExpectativasMercadoMensais" does not exist and every fetch against it
    # failed with "Invalid name" — verified against the live OData service
    # document, which lists ExpectativaMercadoMensais.
    "ExpectativaMercadoMensais",
    "ExpectativasMercadoSelic",
    "ExpectativasMercadoInflacao12Meses",
]

# Indicators to filter per endpoint (None = all)
EXPECTATIVAS_INDICATORS: Dict[str, Optional[List[str]]] = {
    "ExpectativasMercadoAnuais":        ["IPCA", "IGP-M", "PIB Total", "Selic"],
    "ExpectativaMercadoMensais":        ["IPCA", "IGP-M"],
    "ExpectativasMercadoSelic":         None,
    "ExpectativasMercadoInflacao12Meses": ["IPCA"],
}

# Source field that holds the forecast horizon, per endpoint. The default is
# DataReferencia (a year on Anuais, a month/year on Mensais). The Selic
# endpoint has no DataReferencia: it publishes the COPOM meeting in "Reuniao"
# (e.g. "R6/2028", verified live 2026-10-13 UTC-3, issue #945). Keyed on
# DataReferencia it stored NULL, and the NULLS NOT DISTINCT key kept one
# arbitrary meeting per survey date.
EXPECTATIVAS_HORIZON_FIELD: Dict[str, str] = {
    "ExpectativasMercadoSelic": "Reuniao",
}


def expectativas_horizon(endpoint: str, rec: Dict[str, Any]) -> Optional[str]:
    """The horizon exactly as BACEN published it, or None when the row has none.

    Never synthesized: a row without the endpoint's horizon field keeps NULL.
    """
    field = EXPECTATIVAS_HORIZON_FIELD.get(endpoint, "DataReferencia")
    return rec.get(field)


# ---------------------------------------------------------------------------
# Ingestor
# ---------------------------------------------------------------------------

class BacenIngestor:
    """
    Downloads BACEN data and upserts to Supabase tables.

    Example::

        ingestor = BacenIngestor()
        await ingestor.backfill(start="2019-01-01")
    """

    def __init__(
        self,
        *,
        client: Optional[Any] = None,
        bacen_client: Optional[BacenClient] = None,
    ) -> None:
        self._client = bacen_client if bacen_client is not None else BacenClient()
        self._supabase = client if client is not None else get_pg_client()
        self._pg = self._supabase

    def _upsert(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        *,
        conflict_columns: Optional[str] = None,
    ) -> int:
        if upsert_rows is _pg_upsert_rows and callable(
            getattr(type(self._pg), "upsert_rows", None)
        ):
            return self._pg.upsert_rows(table, rows, conflict_columns=conflict_columns)
        return upsert_rows(self._pg, table, rows, conflict_columns=conflict_columns)

    @staticmethod
    def _sgs_values_equal(a: Any, b: Any) -> bool:
        if a is None and b is None:
            return True
        if a is None or b is None:
            return False
        from decimal import Decimal, InvalidOperation
        try:
            return Decimal(str(a)) == Decimal(str(b))
        except InvalidOperation:
            return float(a) == float(b)

    def _soft_upsert_sgs(self, rows: List[Dict[str, Any]]) -> int:
        """Soft-versioned upsert for bacen_sgs.

        Compares incoming rows against currently active rows (ativo = TRUE):
        - Unchanged value (IS NOT DISTINCT FROM): no-op (zero churn).
        - Changed value: deactivates prior active row (ativo = FALSE) and inserts
          the new version (ativo = TRUE, loaded_at = NOW()).
        - New key: inserts ativo = TRUE.
        """
        if not rows:
            return 0
        if upsert_rows is not _pg_upsert_rows or not callable(
            getattr(self._pg, "cursor", None)
        ):
            return self._upsert(
                "bacen_sgs", rows,
                conflict_columns="series_code,reference_date",
            )

        deduped: Dict[tuple[int, str], Dict[str, Any]] = {}
        for r in rows:
            deduped[(int(r["series_code"]), str(r["reference_date"])[:10])] = r

        keys = list(deduped.keys())
        with self._pg.cursor() as cur:
            placeholders = ", ".join(["(%s, %s::date)"] * len(keys))
            params = [item for k in keys for item in k]
            cur.execute(
                "SELECT series_code, reference_date, value "
                "FROM bacen_sgs "
                f"WHERE ativo = TRUE AND (series_code, reference_date) IN ({placeholders})",
                params,
            )
            existing: Dict[tuple[int, str], Any] = {
                (int(sc), str(rd)[:10]): val
                for sc, rd, val in cur.fetchall()
            }

            to_deactivate: List[tuple[int, str]] = []
            to_insert: List[Dict[str, Any]] = []
            for key, row in deduped.items():
                if key in existing:
                    if self._sgs_values_equal(existing[key], row["value"]):
                        continue
                    to_deactivate.append(key)
                to_insert.append(row)

            if to_deactivate:
                deact_ph = ", ".join(["(%s, %s::date)"] * len(to_deactivate))
                deact_params = [item for k in to_deactivate for item in k]
                cur.execute(
                    "UPDATE bacen_sgs SET ativo = FALSE "
                    f"WHERE ativo = TRUE AND (series_code, reference_date) IN ({deact_ph})",
                    deact_params,
                )

            if to_insert:
                ins_ph = ", ".join(["(%s, %s, %s::date, %s, TRUE, NOW())"] * len(to_insert))
                ins_params = [
                    val
                    for r in to_insert
                    for val in (r["series_code"], r["series_name"], r["reference_date"], r["value"])
                ]
                cur.execute(
                    "INSERT INTO bacen_sgs "
                    "(series_code, series_name, reference_date, value, ativo, loaded_at) "
                    f"VALUES {ins_ph}",
                    ins_params,
                )

        self._pg.commit()
        return len(to_insert)

    # ------------------------------------------------------------------
    # SGS time series
    # ------------------------------------------------------------------

    def _last_sgs_landing(self) -> Optional[date]:
        """UTC date of the newest successful SGS load that wrote rows, else None.

        A failed read raises: the caller decides on a tolerance and a catch-up
        window from it, and neither may be guessed.
        """
        with self._supabase.cursor() as cur:
            cur.execute(
                "SELECT max(finished_at) FROM cvm_ingest_log"
                " WHERE entity=%s AND doc_type='sgs' AND status='ok' AND rows_upserted > 0",
                (LOG_ENTITY,),
            )
            (when,) = cur.fetchone()
        return when.astimezone(timezone.utc).date() if when else None

    async def ingest_sgs(self, start: str, end: Optional[str] = None) -> Union[int, Outcome]:
        """
        Fetch all configured SGS series for the given date range and upsert.

        Args:
            start: ISO date "YYYY-MM-DD"
            end:   ISO date "YYYY-MM-DD" (defaults to today)

        Returns:
            Total rows upserted across all series, or an ``Outcome`` ending the
            audit row ``skipped`` when the SGS host does not exist in DNS and the
            last successful load is within ``BACEN_SGS_TOLERATE_DAYS``, or
            ``error`` (rows landed, failure named in ``error_msg``) when only the
            ``COMMODITY_SERIES`` call failed (#1031).

        The window starts at the last successful load when that is older than
        ``start`` (``sgs_catchup_start``), so the days missed during an outage
        are fetched once the host answers again.
        """
        today = datetime.now(timezone.utc).date()
        if end is None:
            end = today.isoformat()
        last_ok = self._last_sgs_landing()
        start = sgs_catchup_start(start, last_ok, today)

        logger.info(
            "SGS: start=%s end=%s series=%d",
            start, end, len(SGS_SERIES),
        )
        total = 0

        # Two calls: the lagged fiscal set needs a window that reaches back past
        # its publication delay; the rest keeps the normal (or catch-up) start.
        lagged_start = min(
            start, (today - timedelta(days=SGS_LAGGED_LOOKBACK_DAYS)).isoformat()
        )
        prompt = {k: v for k, v in SGS_SERIES.items()
                  if k not in FISCAL_SERIES and k not in COMMODITY_SERIES}
        fetched: List[tuple] = []
        try:
            for codes, since in ((prompt, start), (FISCAL_SERIES, lagged_start)):
                fetched.append((codes, await self._client.get_sgs_series(
                    codes=codes,
                    start=since,
                    end=end,
                ) or []))
        except BacenHostUnresolved as exc:
            # The one failure that is the source's and not ours: the host name
            # does not exist. Tolerated only while the last good load is recent;
            # otherwise it raises like any other broken fetch.
            tolerate = _env_days("BACEN_SGS_TOLERATE_DAYS", SGS_TOLERATE_DAYS_DEFAULT)
            if tolerate > 0 and last_ok is not None and (today - last_ok).days <= tolerate:
                note = (
                    f"SGS host does not resolve; last good load {last_ok.isoformat()}, "
                    f"tolerated for {tolerate} days, the next load starts there: {describe(exc)}"
                )
                logger.warning("SGS skipped: %s", note)
                return Outcome(0, "skipped", note)
            raise RuntimeError(f"SGS fetch failed: {exc}") from exc
        except Exception as exc:
            # Fatal, like PTAX and Expectativas. This used to log and return
            # 0, and the daily run stayed green with bacen_sgs=0 (2026-09-03,
            # runs 33721538761 and 33798733736). A per-series "no observation
            # in the window" is handled inside the fetcher and is not an
            # exception; anything that reaches here is a broken fetch.
            raise RuntimeError(f"SGS fetch failed: {exc}") from exc

        # The commodity set goes last, in a call of its own (#1031): a failure
        # there must not stop the groups above from landing, but it is never
        # silent: the audit row ends `error` with the failure named.
        research_error: Optional[str] = None
        try:
            fetched.append((COMMODITY_SERIES, await self._client.get_sgs_series(
                codes=COMMODITY_SERIES,
                start=start,
                end=end,
            ) or []))
        except BacenFetchError as exc:
            research_error = (
                f"commodity SGS series {', '.join(COMMODITY_SERIES)} not fetched; "
                f"the other series landed: {describe(exc)}"
            )
            logger.error("SGS: %s", research_error)

        if not any(records for _, records in fetched):
            # Every series empty for the window is possible only for a window
            # with no business day; visible, not silent.
            logger.warning("SGS: no data returned for %s–%s", start, end)
            return Outcome(0, "error", research_error) if research_error else 0

        # Flatten: one row per (series_name, date), each call's own labels
        rows: List[Dict[str, Any]] = []
        for codes, records in fetched:
            for rec in records:
                ref_date = rec.get("date") or rec.get("Date")
                if not ref_date:
                    continue
                for series_name, series_code in codes.items():
                    value = rec.get(series_name)
                    if value is None:
                        continue
                    rows.append({
                        "series_code":    series_code,
                        "series_name":    series_name,
                        "reference_date": str(ref_date)[:10],  # keep only date part
                        "value":          float(value) if value is not None else None,
                    })

        total = self._soft_upsert_sgs(rows)
        logger.info("SGS done: rows=%d", total)
        if research_error:
            return Outcome(total, "error", research_error)
        return total

    # ------------------------------------------------------------------
    # PTAX exchange rates
    # ------------------------------------------------------------------

    async def ingest_ptax(self, start: str, end: Optional[str] = None) -> int:
        """Fetch PTAX rates for configured currencies and upsert."""
        if end is None:
            end = date.today().isoformat()

        logger.info("PTAX: start=%s end=%s currencies=%s", start, end, PTAX_CURRENCIES)
        total = 0

        async def _fetch_currency(currency: str) -> int:
            try:
                # One path for every currency, USD included: CotacaoMoedaPeriodo
                # serves USD too (verified against the live API), and the
                # dollar-specific helper still goes through python-bcb's
                # M/D/YYYY formatting, which Olinda answers with an empty set.
                records = await self._client.get_ptax_moeda_periodo(currency, start, end)
            except Exception as exc:
                # Fatal for the same reason as Expectativas: a swallowed error
                # here is why bacen_ptax reported 0 rows indefinitely.
                raise RuntimeError(f"PTAX fetch failed currency={currency}: {exc}") from exc

            if not records:
                logger.warning(
                    "PTAX %s returned no rows for %s..%s", currency, start, end
                )
                return 0

            rows: List[Dict[str, Any]] = []
            for rec in records:
                ref_date = rec.get("date") or rec.get("dataHoraCotacao", "")
                if hasattr(ref_date, "isoformat"):
                    ref_date = ref_date.isoformat()
                ref_date = str(ref_date)[:10]

                buy  = rec.get("cotacaoCompra") or rec.get("paridadeCompra")
                sell = rec.get("cotacaoVenda")  or rec.get("paridadeVenda")

                rows.append({
                    "currency":       currency,
                    "reference_date": ref_date,
                    "buy_rate":       float(buy)  if buy  is not None else None,
                    "sell_rate":      float(sell) if sell is not None else None,
                })

            return self._upsert(
                "bacen_ptax", rows,
                conflict_columns="currency,reference_date",
            )

        results = await asyncio.gather(
            *[_fetch_currency(c) for c in PTAX_CURRENCIES],
            return_exceptions=True,
        )
        errors = [r for r in results if not isinstance(r, int)]
        for r in results:
            if isinstance(r, int):
                total += r
        if errors:
            # Surface rather than log-and-continue: a partial PTAX ingest that
            # reports success is how the FX series silently stayed empty.
            for err in errors:
                logger.error("PTAX task error: %s", err)
            raise PartialIngestError(
                f"PTAX: {len(errors)} of {len(PTAX_CURRENCIES)} currencies failed; "
                f"first error: {describe(errors[0])}",
                rows=total,
            )

        logger.info("PTAX done: total=%d", total)
        return total

    # ------------------------------------------------------------------
    # Expectativas (Focus bulletin)
    # ------------------------------------------------------------------

    async def ingest_expectativas(
        self,
        start: str,
        limit_per_call: int = 10_000,
    ) -> int:
        """Fetch Focus / market expectation data and insert."""
        logger.info("Expectativas: start=%s endpoints=%d", start, len(EXPECTATIVAS_ENDPOINTS))
        total = 0

        async def _fetch_endpoint(endpoint: str, indicador: Optional[str]) -> int:
            try:
                records = await self._client.get_expectativas(
                    endpoint_name=endpoint,
                    indicador=indicador,
                    start=start,
                    limit=limit_per_call,
                )
            except Exception as exc:
                # Deliberately fatal. This used to warn and return 0, so six of
                # seven Focus fetches failed for months while the job reported
                # success and the dashboard rendered a blank chart. A fetch that
                # cannot run is an error, not an empty week.
                raise RuntimeError(
                    f"Expectativas fetch failed {endpoint}/{indicador}: {exc}"
                ) from exc

            if not records:
                # Genuinely empty is allowed (a filter can legitimately match
                # nothing) but must be visible, not silent.
                logger.warning(
                    "Expectativas %s/%s returned no rows for start=%s",
                    endpoint, indicador, start,
                )
                return 0

            rows: List[Dict[str, Any]] = []
            for rec in records:
                ref_date = rec.get("Data") or rec.get("data") or rec.get("date")
                if ref_date:
                    ref_date = str(ref_date)[:10]

                rows.append({
                    "endpoint_name":  endpoint,
                    "indicador":      rec.get("Indicador") or indicador,
                    "reference_date": ref_date,
                    # The forecast horizon. Part of the natural key: one survey
                    # date publishes one forecast per horizon, so keying without
                    # it collapsed ~97% of the payload to an arbitrary survivor.
                    # DataReferencia, or Reuniao on the Selic endpoint (#945).
                    "horizon":        expectativas_horizon(endpoint, rec),
                    "median":         rec.get("Mediana"),
                    "mean_val":       rec.get("Media"),
                    "std_dev":        rec.get("DesvioPadrao"),
                    "raw":            rec,
                })

            return self._upsert(
                "bacen_expectativas", rows,
                conflict_columns="endpoint_name,indicador,reference_date,horizon",
            )

        tasks = []
        for endpoint in EXPECTATIVAS_ENDPOINTS:
            indicators = EXPECTATIVAS_INDICATORS.get(endpoint)
            if indicators:
                for ind in indicators:
                    tasks.append(_fetch_endpoint(endpoint, ind))
            else:
                tasks.append(_fetch_endpoint(endpoint, None))

        results = await asyncio.gather(*tasks, return_exceptions=True)
        errors = [r for r in results if not isinstance(r, int)]
        for r in results:
            if isinstance(r, int):
                total += r
        if errors:
            # This is the exact spot the Focus outage hid in: six of seven
            # fetches raised, each was logged and dropped, and the run returned
            # a healthy-looking total from the one endpoint that worked.
            for err in errors:
                logger.error("Expectativas task error: %s", err)
            raise PartialIngestError(
                f"Expectativas: {len(errors)} of {len(tasks)} fetches failed; "
                f"first error: {describe(errors[0])}",
                rows=total,
            )

        logger.info("Expectativas done: total=%d", total)
        return total

    # ------------------------------------------------------------------
    # Orchestrated run
    # ------------------------------------------------------------------

    def _sources(self, start: str, end: str, only: Optional[Sequence[str]] = None):
        """(doc_type, landing table, factory) — the only enumeration of the three.

        ``only`` narrows the run to the named doc_types (``sgs`` / ``ptax`` /
        ``expectativas``). An unknown name raises rather than silently running
        nothing: a history load that "succeeded" with zero sources is the kind
        of green run this repo has been burned by.
        """
        all_sources = (
            ("sgs",          "bacen_sgs",          lambda: self.ingest_sgs(start, end)),
            ("ptax",         "bacen_ptax",         lambda: self.ingest_ptax(start, end)),
            ("expectativas", "bacen_expectativas", lambda: self.ingest_expectativas(start)),
        )
        if only is None:
            return all_sources
        wanted = [s.strip() for s in only if s and s.strip()]
        known = {doc_type for doc_type, _, _ in all_sources}
        unknown = sorted(set(wanted) - known)
        if unknown or not wanted:
            raise ValueError(
                f"unknown BACEN source(s) {unknown or '(none given)'}; "
                f"choose from {sorted(known)}"
            )
        return tuple(src for src in all_sources if src[0] in wanted)

    async def _run_all(
        self, start: str, end: str, label: str,
        only: Optional[Sequence[str]] = None,
    ) -> Dict[str, int]:
        """Run the three sources under audit rows; raise if any failed.

        ``return_exceptions=True`` so every source finishes and records
        itself before the run fails. Failures are re-raised as an
        ``ExceptionGroup`` carrying the original exceptions, so run_daily's
        ``exc_info`` prints the real tracebacks; a child cancelled on its
        own is re-raised as the cancellation it is, never folded into a
        failure message.
        """
        window_start = date.fromisoformat(start[:10])
        sources = self._sources(start, end, only)
        results = await asyncio.gather(
            *(
                audited(
                    self._supabase, LOG_ENTITY, doc_type, factory,
                    period_year=window_start.year, period_month=window_start.month,
                )
                for doc_type, _, factory in sources
            ),
            return_exceptions=True,
        )
        totals: Dict[str, int] = {}
        failures: List[tuple[str, Exception]] = []
        for (doc_type, table, _), res in zip(sources, results):
            if isinstance(res, asyncio.CancelledError):
                raise res
            if isinstance(res, BaseException):
                if not isinstance(res, Exception):
                    raise res
                logger.error("BACEN %s: %s failed", label, doc_type, exc_info=res)
                failures.append((doc_type, res))
                totals[table] = int(getattr(res, "rows", 0) or 0)
            else:
                totals[table] = int(res)
        logger.info("BACEN %s done: %s", label, totals)
        if failures:
            raise ExceptionGroup(
                f"BACEN {label} failed for {len(failures)} source(s) — "
                + "; ".join(f"{d}: {describe(e)}" for d, e in failures),
                [e for _, e in failures],
            )
        return totals

    async def backfill(
        self,
        start: str = "2019-01-01",
        sources: Optional[Sequence[str]] = None,
    ) -> Dict[str, int]:
        """Fetch every BACEN source from ``start`` to today and upsert.

        This is the one orchestrated entry point: run_daily calls it with a
        30-day window, run_backfill with the historical start. The audit
        rows tell the two apart by the window's start month.

        ``sources`` (``run_backfill --bacen-sources sgs``) restricts the run,
        which is how the SGS history is loaded from 1980 without dragging
        the Focus survey through the same 46-year window (Olinda pages that
        at 10k rows and caps the pages, so a too-wide Expectativas fetch can
        truncate with only a warning).
        """
        end = date.today().isoformat()
        logger.info("BACEN backfill: start=%s end=%s sources=%s", start, end, sources or "all")
        return await self._run_all(start, end, "backfill", only=sources)

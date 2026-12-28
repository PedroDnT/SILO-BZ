"""Find monthly slices that are missing from a landing table.

Why this reads the table and not `cvm_ingest_log`
-------------------------------------------------
The audit log records *attempts*, so its latest row for a slice is the latest
attempt — not the state of the data. On 2026-08-27 `fi/balancete` 2026-06 had a
fresh `error` / `TimeoutError` row while the table held 2,178,163 rows from an
earlier `ok` attempt. Gap detection keyed on the newest audit row would have
re-fetched a complete month, and a "fail while any slice is not ok" gate keyed
on the same would never go green.

So: the table is the ground truth for *what we have*, and the audit log is used
for exactly one thing the table cannot express — telling a month CVM has not
published yet (`skipped`, from a 404) apart from a month we failed to load.
A month that does not exist upstream is not a gap.

The probe is one `EXISTS` per month, which rides the table's `dt_comptc` index.
Do not replace it with a `GROUP BY date_trunc('month', ...)` over the whole
table: `cvm_fi_diario` and the CDA tables are tens of millions of rows. (Balancete
is read from its one-row-per-fund-month summary, `cvm_fi_balancete_resumo`,
since the account table was retired in migration 62.)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# doc_type -> (table, date column, first year published as monthly files).
#
# The third element is the HIST cutoff, and it is what keeps --repair-gaps
# honest. CVM publishes the older years only as whole-year archives, which
# cannot be fetched one month at a time: cvm_pipeline gates the monthly tasks on
# that same year, so a month below it would be reported as a gap and then
# scheduled as nothing. Those years are filled by a plain backfill of the year,
# not by a repair. None means every year has monthly files.
FI_MONTHLY_TABLES: Dict[str, Tuple[str, str, Optional[int]]] = {
    "balancete":     ("cvm_fi_balancete_resumo", "dt_comptc", None),
    "inf_diario":    ("cvm_fi_diario",    "dt_comptc", 2021),
    "perfil_mensal": ("cvm_fi_perfil",    "period",    None),
    # The CVM lamina (migration 65). DT_COMPTC is the month end, so the month
    # window test below still finds the month; published monthly from 2019-01.
    "lamina":        ("cvm_fi_lamina",    "dt_comptc", None),
    # The Extrato (migration 66) is a snapshot plus yearly files of versions: it has
    # no monthly slice, so it is listed only so the doc-type tables agree (a parity
    # test) and missing_fi_months refuses it (SNAPSHOT_DOC_TYPES).
    "extrato":       ("cvm_fi_extrato",   "dt_comptc", None),
    "cda":           ("cvm_fi_cda",       "period",    2023),
    # CDA blocks 4 and 2 — holdings, not the aggregate. Same competency grain as
    # `cda` (first-of-month `period`) and the same 2023 cutoff, since they are
    # blocks of the same archive; but separate tables, so a gap in one says
    # nothing about the others and each is repaired on its own.
    "cda_acoes":     ("cvm_fi_cda_acoes", "period",    2023),
    "cda_cotas":     ("cvm_fi_cda_cotas", "period",    2023),
    "cda_bancos": ("cvm_fi_cda_bancos_release", "period", 2023),
    "cda_debentures": ("cvm_fi_cda_debentures", "period", 2023),
    # Month-end rows 2005-2018 from the yearly HIST archives (migration 94); a
    # month repair cannot fetch a HIST year, so missing_fi_months refuses it.
    "inf_diario_month_end": ("cvm_fi_month_end_hist", "competencia", None),
}

# Doc types with no monthly file: a gap scan by month would report every month
# in which no fund happened to file as missing and then schedule nothing.
SNAPSHOT_DOC_TYPES = frozenset({"extrato"})

# Doc types read only from yearly HIST archives: a month repair cannot fetch one.
HIST_ONLY_DOC_TYPES = frozenset({"inf_diario_month_end"})

# CVM publishes a competency month one to two months late. Probing months that
# cannot exist yet would report permanent phantom gaps, so the scan stops here.
PUBLICATION_LAG_MONTHS = 2


@dataclass(frozen=True)
class MonthGap:
    year: int
    month: int

    def __str__(self) -> str:
        return f"{self.year}-{self.month:02d}"


def _month_range(
    start_year: int, end_year: int, today: date, lag_months: int,
) -> List[Tuple[int, int]]:
    """Every (year, month) from start_year to the newest plausibly published."""
    cutoff_y, cutoff_m = today.year, today.month
    for _ in range(lag_months):
        cutoff_m -= 1
        if cutoff_m == 0:
            cutoff_y, cutoff_m = cutoff_y - 1, 12

    months: List[Tuple[int, int]] = []
    for year in range(start_year, end_year + 1):
        for month in range(1, 13):
            if (year, month) > (cutoff_y, cutoff_m):
                break
            months.append((year, month))
    return months


def _skipped_months(client: Any, doc_type: str) -> set:
    """Months whose only recorded outcome is 'skipped' (CVM 404 — unpublished).

    A month with any 'ok' or 'error' row is a month CVM served at least once, so
    it is fair game for repair. One with nothing but 'skipped' does not exist
    upstream and must not be reported as a gap.
    """
    with client.cursor() as cur:
        cur.execute(
            """
            SELECT period_year, period_month
            FROM cvm_ingest_log
            WHERE entity = 'fi' AND doc_type = %s
              AND period_year IS NOT NULL AND period_month IS NOT NULL
            GROUP BY period_year, period_month
            HAVING bool_and(status = 'skipped')
            """,
            (doc_type,),
        )
        return {(int(y), int(m)) for y, m in cur.fetchall()}


def missing_fi_months(
    client: Any,
    doc_type: str,
    start_year: int = 2019,
    end_year: Optional[int] = None,
    today: Optional[date] = None,
) -> List[MonthGap]:
    """Published months with no rows in the doc_type's landing table.

    Args:
        client:     _PgClient from src.store.pg_client.
        doc_type:   one of FI_MONTHLY_TABLES.
        start_year: first year to probe.
        end_year:   last year to probe (default: current year).
        today:      injectable for tests.

    Returns:
        MonthGap per missing month, oldest first.
    """
    if doc_type not in FI_MONTHLY_TABLES:
        raise ValueError(
            f"unsupported doc_type {doc_type!r}; "
            f"expected one of {sorted(FI_MONTHLY_TABLES)}"
        )

    if doc_type in SNAPSHOT_DOC_TYPES:
        raise ValueError(
            f"{doc_type!r} has no monthly files (a snapshot and yearly files of "
            "versions), so --repair-gaps does not apply: backfill the year instead"
        )

    if doc_type in HIST_ONLY_DOC_TYPES:
        raise ValueError(
            f"{doc_type!r} is read only from yearly HIST archives, which a month "
            "repair cannot fetch: backfill the year without --repair-gaps"
        )

    table, date_col, monthly_from = FI_MONTHLY_TABLES[doc_type]
    today = today or date.today()
    end_year = end_year or today.year

    if monthly_from is not None and start_year < monthly_from:
        logger.info(
            "gap scan fi/%s: skipping %d-%d — published only as yearly HIST "
            "archives, which a month repair cannot fetch. Backfill those years "
            "without --repair-gaps.",
            doc_type, start_year, min(monthly_from - 1, end_year),
        )
        start_year = monthly_from
    if start_year > end_year:
        return []

    unpublished = _skipped_months(client, doc_type)
    gaps: List[MonthGap] = []
    # A withdrawn first release leaves a receipt but no usable coverage.
    active = ""
    if doc_type == "cda_bancos":
        active = """AND NOT EXISTS (
            SELECT 1 FROM public.cvm_fi_cda_bancos_withdrawal w
            WHERE w.release_id = r.id AND w.withdrawn_at <= statement_timestamp()
        )"""

    for year, month in _month_range(start_year, end_year, today, PUBLICATION_LAG_MONTHS):
        if (year, month) in unpublished:
            continue
        first = date(year, month, 1)
        nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
        # EXISTS, not COUNT: we only need "is this month present", and the
        # index lookup stops at the first row instead of walking ~2M of them.
        # Table and column come from FI_MONTHLY_TABLES, never from user input.
        with client.cursor() as cur:
            cur.execute(
                f"SELECT EXISTS (SELECT 1 FROM {table} r "
                f"WHERE {date_col} >= %s AND {date_col} < %s {active})",
                (first, nxt),
            )
            if not cur.fetchone()[0]:
                gaps.append(MonthGap(year, month))

    logger.info(
        "gap scan fi/%s %d-%d: %d missing month(s)%s",
        doc_type, start_year, end_year, len(gaps),
        f" — {', '.join(str(g) for g in gaps)}" if gaps else "",
    )
    return gaps


def bank_revision_months(as_of: date) -> list[date]:
    """Completed monthly archives for an opt-in revision probe. No scheduled I/O."""
    from datetime import timedelta

    month = as_of.replace(day=1)
    months = []
    for _ in range(12):
        month = (month - timedelta(days=1)).replace(day=1)
        if month.year >= 2023:
            months.append(month)
    return months


def bank_release_health(client, period: date) -> dict:
    """Reconcile a single accepted month independently of the daily CDA window."""
    with client.cursor() as cur:
        cur.execute("""
            WITH latest AS (
                SELECT * FROM public.cvm_fi_cda_bancos_release
                WHERE period = %s ORDER BY first_observed_at DESC LIMIT 1
            )
            SELECT r.id, r.source_rows, r.fund_count, r.reported_brl, r.unresolved_rows,
                   a.rows, a.funds, a.brl, a.unresolved, w.withdrawn_at
            FROM latest r
            LEFT JOIN public.cvm_fi_cda_bancos_withdrawal w
              ON w.release_id = r.id AND w.withdrawn_at <= statement_timestamp()
            CROSS JOIN LATERAL (
                SELECT count(*) AS rows, count(DISTINCT cnpj) AS funds,
                       sum(vl_merc_pos_final) AS brl,
                       count(*) FILTER (WHERE cnpj_emissor IS NULL) AS unresolved
                FROM public.cvm_fi_cda_bancos WHERE release_id = r.id AND w.release_id IS NULL
            ) a
        """, (period,))
        row = cur.fetchone()
    if not row:
        return {"status": "unloaded"}
    if row[9] is not None:
        return {"status": "withdrawn", "release_id": row[0]}
    if row[1:5] != row[5:9]:
        raise ValueError("BLC_5 stored positions disagree with release")
    return {"status": "ok", "release_id": row[0], "rows": row[1],
            "funds": row[2], "brl": row[3], "unresolved": row[4]}

"""Set cvm_fidc_mensal.vl_patrim_liq to NULL where no valid PL was filed (#1266).

Since #1120 the column holds tab IV's filed PL (TAB_IV_A_VL_PL) in both eras.
The 2013-2024 backfill rewrote every fund-month whose tab IV row passes
validation, but two kinds of stored row were not rewritten and still hold the
old computed value (tab II carteira minus tab III passivo):

- fund-months with no tab IV row at all (about 124);
- fund-months whose filed PL is negative: the row fails validation and is
  dropped, not upserted (about 605).

From 2025 on, 669 rows store a negative filed PL from before validation
rejected it. The owner chose (2026-12-01) to set the PL of all of them to
NULL: every row and its other columns stay. NULL is "no usable filed PL".

Month by month, this script:

- 2013-2024: reads tab IV of the HIST archive through the ingest's own fetcher
  and derives the keys exactly as the ingest does (header check,
  mensal_row_error, apply_map), so the set of valid keys is the set the
  backfill wrote. The set is the union of the year's 12 members, so a row
  dated outside its member's month still counts as filed. A stored row whose
  PL is not NULL and whose key is not in that set is a target. A key in the
  set is never touched (a blank filed PL is already stored as NULL).
- 2025 onward: a target is a row with vl_patrim_liq < 0.
- With --apply, sets vl_patrim_liq = NULL on the target keys only, one
  transaction per month: the number of rows updated must equal the number of
  targets, the month's row count must not change and no target may remain, or
  the month is rolled back. No row is deleted and no other column is written.

Refusals, never guesses: a year whose tab IV cannot be read in full (a
member fails to download, is empty, or its header does not match the map) is
skipped, and so is a month with no valid tab IV key dated inside it, or one
where the targets exceed --max-share of the month's PL rows (expected share:
about 0.5%). A refused month is reported and the run exits 1; a failed fetch
is never read as "nothing filed", which would NULL a whole month.

Selection never uses fetched_at: the upsert does not refresh it on conflict,
so it cannot tell a rewritten row from a stale one.

Running it twice is safe: the second run finds no target. Every query is
bounded to one month of `period`.

    python scripts/null_fidc_unfiled_pl.py --dry-run           # every month from 2013-01
    python scripts/null_fidc_unfiled_pl.py --start 2019-06 --end 2019-06
    python scripts/null_fidc_unfiled_pl.py --apply

Needs POSTGRES_URL; the connection comes from src.store.pg_client.
"""
from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.parsers.field_maps import fidc_mensal as _mensal  # noqa: E402
from src.parsers.mapping import apply_map, assert_map_matches  # noqa: E402
from src.pipeline.ingest_fidc import mensal_row_error  # noqa: E402

logger = logging.getLogger("null_fidc_unfiled_pl")

TABLE = "cvm_fidc_mensal"
FIRST_MONTH = (2013, 1)   # the HIST archive starts here
HIST_LAST_YEAR = 2024     # tab IV from HIST through 2024; 2025+ uses the negative rule
DOC_TYPE = "hist_mensal_tab_iv"
MAX_SHARE = 0.05          # refuse a month whose targets exceed this share of its PL rows
MIN_REFUSE = 25           # ... unless the targets are this few
SAMPLE = 5

NOT_IN_TAB_IV = "not_in_tab_iv"
NEGATIVE_FILED = "negative_filed_pl"
INVALID_FILED = "invalid_filed_pl"
NEGATIVE_2025 = "negative_2025plus"

Key = Tuple[str, date]
# fetch(year, month) -> the rows of tab IV for that member, as the fetcher parses them.
Fetch = Callable[[int, int], List[Dict[str, Any]]]

# Every statement names one month: [first, next_first), or one key in it.
MONTH_ROWS_SQL = f"""
SELECT count(*) FROM {TABLE}
WHERE period >= %(first)s AND period < %(next_first)s
"""

PL_ROWS_SQL = f"""
SELECT cnpj, period, vl_patrim_liq FROM {TABLE}
WHERE period >= %(first)s AND period < %(next_first)s
  AND vl_patrim_liq IS NOT NULL
ORDER BY cnpj, period
"""

# The value guard: a row changed by another writer (a daily ingest that restates
# the month) between the read and this UPDATE is not nulled. The rowcount check in
# process_month then rolls the whole month back.
UPDATE_SQL = f"""
UPDATE {TABLE} SET vl_patrim_liq = NULL
WHERE cnpj = %(cnpj)s AND period = %(period)s
  AND period >= %(first)s AND period < %(next_first)s
  AND vl_patrim_liq = %(value)s
"""


@dataclass
class YearIndex:
    """What tab IV files for one HIST year: the keys the ingest writes, and why others drop."""

    year: int
    valid: Set[Key] = field(default_factory=set)
    rejected: Dict[Key, str] = field(default_factory=dict)   # key -> reason, for rows that fail
    rows: int = 0
    out_of_month: int = 0            # valid rows dated outside their member's month
    failures: List[str] = field(default_factory=list)

    def valid_in_month(self, first: date) -> int:
        nxt = next_month(first)
        return sum(1 for _c, p in self.valid if first <= p < nxt)


@dataclass
class MonthReport:
    first: date
    rows_before: int = 0
    rows_after: int = 0
    pl_before: int = 0
    pl_after: int = 0
    targets: List[Tuple[str, date, Any, str]] = field(default_factory=list)
    reasons: Counter = field(default_factory=Counter)
    updated: int = 0
    refused: Optional[str] = None


def next_month(first: date) -> date:
    return date(first.year + (first.month == 12), first.month % 12 + 1, 1)


def months(start: date, end: date) -> Iterator[date]:
    """First days of start..end, both included."""
    cur = start
    while cur <= end:
        yield cur
        cur = next_month(cur)


def parse_month(raw: str) -> date:
    try:
        year, month = raw.split("-")
        return date(int(year), int(month), 1)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{raw!r} is not YYYY-MM (e.g. 2019-06)")


def _count(cur: Any, sql: str, params: dict) -> int:
    cur.execute(sql, params)
    return int(cur.fetchone()[0])


def _key(row: Dict[str, Any]) -> Optional[Key]:
    typed, _ = apply_map(row, _mensal.FIELD_MAP)
    cnpj, period = typed.get("cnpj"), typed.get("period")
    if not cnpj or not period:
        return None
    return cnpj, period


def index_member(index: YearIndex, rows: List[Dict[str, Any]], month: int) -> None:
    """Add one member's keys, the way ingest_fidc_mensal derives them.

    The ingest checks the header against the map, drops a row that fails
    mensal_row_error, maps the rest and keeps those with a cnpj and a period.
    The same steps here give the same keys. A row that fails validation is
    kept aside with its reason, only to label a target.
    """
    assert_map_matches(rows, _mensal.FIELD_MAP, dataset="fidc/mensal",
                       required=("cnpj", "period"))
    first = date(index.year, month, 1)
    nxt = next_month(first)
    for row in rows:
        index.rows += 1
        error = mensal_row_error(row)
        if error is None:
            key = _key(row)
            if key is None:
                continue
            index.valid.add(key)
            if not first <= key[1] < nxt:
                index.out_of_month += 1
            continue
        try:
            key = _key(row)
        except Exception:      # a cell coercion cannot read; the reason is enough
            key = None
        if key is not None:
            index.rejected[key] = NEGATIVE_FILED if "negative" in error else INVALID_FILED


def load_year(fetch: Fetch, year: int) -> YearIndex:
    """Read the year's 12 tab IV members. A member that fails is recorded, never skipped."""
    index = YearIndex(year=year)
    for month in range(1, 13):
        try:
            rows = fetch(year, month)
            if not rows:
                raise ValueError("0 rows")
            index_member(index, rows, month)
        except Exception as exc:
            index.failures.append(f"{year}-{month:02d}: {exc}")
    # A key filed validly in one member wins over a rejected row in another.
    for key in index.valid:
        index.rejected.pop(key, None)
    return index


def find_targets(pl_rows: List[Tuple[Any, ...]], first: date,
                 index: Optional[YearIndex]) -> List[Tuple[str, date, Any, str]]:
    """The month's stored rows to NULL, each with its reason."""
    out = []
    for cnpj, period, value in pl_rows:
        if first.year <= HIST_LAST_YEAR:
            key = (cnpj, period)
            if key in index.valid:
                continue
            out.append((cnpj, period, value, index.rejected.get(key, NOT_IN_TAB_IV)))
        elif value < 0:
            out.append((cnpj, period, value, NEGATIVE_2025))
    return out


def refusal(first: date, index: Optional[YearIndex]) -> Optional[str]:
    """Why a HIST month cannot be judged, or None when it can."""
    if first.year > HIST_LAST_YEAR:
        return None
    if index is None or index.failures:
        failed = "; ".join(index.failures) if index else "not loaded"
        return f"tab IV of {first.year} not read in full ({failed})"
    if not index.valid_in_month(first):
        return "tab IV has no valid key dated in this month"
    return None


def process_month(client: Any, first: date, index: Optional[YearIndex], *, apply: bool,
                  max_share: float = MAX_SHARE, min_refuse: int = MIN_REFUSE) -> MonthReport:
    """Report one month and, with apply, NULL the PL of its targets.

    The updates and their checks are one transaction: rows updated must equal
    the targets counted just before, the month's row count must not change and
    no target may remain, or the month is rolled back.
    """
    params = {"first": first, "next_first": next_month(first)}
    rep = MonthReport(first=first)
    rep.refused = refusal(first, index)
    with client.cursor() as cur:
        rep.rows_before = rep.rows_after = _count(cur, MONTH_ROWS_SQL, params)
        cur.execute(PL_ROWS_SQL, params)
        pl_rows = cur.fetchall()
        rep.pl_before = rep.pl_after = len(pl_rows)
        if rep.refused:
            return rep
        rep.targets = find_targets(pl_rows, first, index)
        rep.reasons = Counter(t[3] for t in rep.targets)
        n = len(rep.targets)
        if first.year <= HIST_LAST_YEAR and n > min_refuse and n > max_share * rep.pl_before:
            rep.refused = (f"{n} of {rep.pl_before} PL rows would be nulled, over the "
                           f"{max_share:.0%} limit; check tab IV for this month")
            return rep
        if not (apply and n):
            return rep

        cur.execute("BEGIN")
        try:
            updated = 0
            for cnpj, period, value, _reason in rep.targets:
                cur.execute(UPDATE_SQL, {**params, "cnpj": cnpj, "period": period,
                                         "value": value})
                updated += cur.rowcount
            if updated != n:
                raise RuntimeError(
                    f"{TABLE} {first:%Y-%m}: updated {updated} rows but counted {n} "
                    "targets; rolled back"
                )
            after = _count(cur, MONTH_ROWS_SQL, params)
            cur.execute(PL_ROWS_SQL, params)
            pl_after = cur.fetchall()
            left = find_targets(pl_after, first, index)
            if after != rep.rows_before or left or len(pl_after) != rep.pl_before - n:
                raise RuntimeError(
                    f"{TABLE} {first:%Y-%m}: {rep.rows_before} rows before, {after} after; "
                    f"{len(pl_after)} PL rows after nulling {n} of {rep.pl_before}; "
                    f"{len(left)} targets left; rolled back"
                )
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise
        rep.updated, rep.rows_after, rep.pl_after = updated, after, len(pl_after)
    return rep


def log_month(rep: MonthReport, *, apply: bool, sample: int = SAMPLE) -> None:
    month = f"{rep.first:%Y-%m}"
    if rep.refused:
        logger.warning("%s: REFUSED, nothing changed: %s", month, rep.refused)
        if not rep.targets:
            return
        action = f"refused {len(rep.targets)}"
    elif not rep.targets:
        return
    else:
        action = f"nulled {rep.updated}" if apply else f"would null {len(rep.targets)}"
    reasons = ", ".join(f"{r} {c}" for r, c in sorted(rep.reasons.items()))
    logger.info(
        "%s: %d rows before, %d after; %d with a PL before, %d after; %s (%s)",
        month, rep.rows_before, rep.rows_after, rep.pl_before, rep.pl_after, action, reasons,
    )
    for cnpj, period, value, reason in rep.targets[:sample]:
        logger.info("  %s %s vl_patrim_liq=%s %s", cnpj, period, value, reason)


def run(client: Any, fetch: Fetch, start: date, end: date, *, apply: bool,
        max_share: float = MAX_SHARE, sample: int = SAMPLE) -> List[MonthReport]:
    reports: List[MonthReport] = []
    index: Optional[YearIndex] = None
    for first in months(start, end):
        if first.year <= HIST_LAST_YEAR and (index is None or index.year != first.year):
            index = load_year(fetch, first.year)
            logger.info(
                "tab IV %d: %d rows, %d valid keys, %d rejected, %d dated outside their member's month%s",
                index.year, index.rows, len(index.valid), len(index.rejected), index.out_of_month,
                f"; FAILED: {'; '.join(index.failures)}" if index.failures else "",
            )
        rep = process_month(client, first, index if first.year <= HIST_LAST_YEAR else None,
                            apply=apply, max_share=max_share)
        log_month(rep, apply=apply, sample=sample)
        reports.append(rep)
    totals: Counter = Counter()
    for r in reports:
        if not r.refused:
            totals.update(r.reasons)
    refused = [f"{r.first:%Y-%m}" for r in reports if r.refused]
    logger.info(
        "%s %s..%s (%s): %d targets (%s); %d nulled; %d months refused%s",
        TABLE, f"{start:%Y-%m}", f"{end:%Y-%m}", "applied" if apply else "dry run",
        sum(len(r.targets) for r in reports if not r.refused),
        ", ".join(f"{k} {v}" for k, v in sorted(totals.items())) or "none",
        sum(r.updated for r in reports), len(refused),
        f": {', '.join(refused)}" if refused else "",
    )
    return reports


def parse_args(argv: Optional[List[str]] = None) -> Tuple[argparse.Namespace, date, date]:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", type=parse_month, default=date(*FIRST_MONTH, 1),
                    help="first month, YYYY-MM (default: 2013-01)")
    ap.add_argument("--end", type=parse_month, default=None,
                    help="last month, YYYY-MM (default: the current month)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="report only; this is the default")
    mode.add_argument("--apply", action="store_true",
                      help="set vl_patrim_liq to NULL on the targets")
    ap.add_argument("--max-share", type=float, default=MAX_SHARE,
                    help=f"refuse a 2013-2024 month whose targets exceed this share of its "
                         f"PL rows (default: {MAX_SHARE})")
    ap.add_argument("--sample", type=int, default=SAMPLE,
                    help=f"sample rows printed per month (default: {SAMPLE})")
    args = ap.parse_args(argv)
    end = args.end or date.today().replace(day=1)
    if args.start < date(*FIRST_MONTH, 1):
        ap.error("--start is before 2013-01")
    if end < args.start:
        ap.error("--end is before --start")
    if not 0 < args.max_share <= 1:
        ap.error("--max-share must be in (0, 1]")
    if args.sample < 0:
        ap.error("--sample cannot be negative")
    return args, args.start, end


def main(argv: Optional[List[str]] = None, fetch: Optional[Fetch] = None) -> int:
    args, start, end = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from src.store.pg_client import get_pg_client

    loop = None
    if fetch is None:
        import asyncio

        from src.fetchers.cvm_fetcher import CVMFetcher

        fetcher = CVMFetcher()
        loop = asyncio.new_event_loop()

        def fetch(year: int, month: int) -> List[Dict[str, Any]]:
            return loop.run_until_complete(fetcher.fetch("fidc", DOC_TYPE, year, month))

    client = get_pg_client()
    try:
        reports = run(client, fetch, start, end, apply=args.apply,
                      max_share=args.max_share, sample=args.sample)
    finally:
        client.closeall()
        if loop is not None:
            loop.close()
    return 1 if any(r.refused for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())

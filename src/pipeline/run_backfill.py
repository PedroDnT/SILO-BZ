"""
Full historical backfill CLI.

Usage:
    # All entities and BACEN, from 2019 to today
    python -m src.pipeline.run_backfill

    # CVM only, starting 2022
    python -m src.pipeline.run_backfill --start-year 2022 --cvm-only

    # Single entity
    python -m src.pipeline.run_backfill --entity fidc --start-year 2023

    # One FI document type only (safe gap repair)
    python -m src.pipeline.run_backfill --entity fi --doc-type balancete --start-year 2021

    # Repair named months of one FI document type (nothing else refetched)
    python -m src.pipeline.run_backfill --cvm-only --entity fi --doc-type balancete \
        --months 2019-04,2019-07,2023-01

    # Or let it find the gaps itself
    python -m src.pipeline.run_backfill --cvm-only --entity fi --doc-type balancete --repair-gaps

    # BACEN only
    python -m src.pipeline.run_backfill --bacen-only --bacen-start 2020-01-01

    # The SGS history (IPCA from 1980, cores and groups from 1991), nothing else
    python -m src.pipeline.run_backfill --bacen-only --bacen-sources sgs --bacen-start 1980-01-01

    # IBGE IPCA item tree with weights (SIDRA 1419 + 7060, from 2012)
    python -m src.pipeline.run_backfill --ibge-only

    # B3 COTAHIST yearly zips (opt-in — large)
    python -m src.pipeline.run_backfill --b3-only --b3-start-year 2019

    # B3 cash-distribution history (opt-in, alone; every issuer that printed
    # since --b3-start-year, delisted ones by the name the tape printed)
    python -m src.pipeline.run_backfill --b3-cash-dividends-only --b3-start-year 2019
    # B3 corporate events: every issuer once (opt-in, alone; about 45 min)
    python -m src.pipeline.run_backfill --b3-corporate-events-full
    # B3 OTC debentures: one owner-approved slice of at most 7 days (alone)
    python -m src.pipeline.run_backfill --b3-credit-start 2026-07-01 --b3-credit-end 2026-07-07
    # FNET document register (opt-in, and alone: one delivery day per request)
    python -m src.pipeline.run_backfill --fnet-only --fnet-start 2026-08-01 --fnet-end 2026-08-31
    # ... and link every FII/FIDC in the registry to its documents (~1.5 s a fund)
    python -m src.pipeline.run_backfill --fnet-only --fnet-sweep

Required env vars: POSTGRES_URL
"""

import argparse
import asyncio
import logging
import os
import re
import sys
import time
from datetime import date
from typing import List, Optional, Sequence, Tuple

# Allow running as python -m src.pipeline.run_backfill from repo root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.pipeline.cvm_pipeline import CVMIngestor, CVMRunFailed, check_cia_vlmo_only
from src.pipeline.gaps import missing_fi_months
from src.pipeline.lease_year import CONFLICTS
from src.pipeline.bacen_pipeline import BacenIngestor
from src.pipeline.b3_pipeline import B3Ingestor
from src.pipeline.ibge_pipeline import IbgeIngestor
from src.pipeline.fnet_pipeline import FnetIngestor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger("run_backfill")

# Every option that selects another source or another slice. Several of them
# return before the CVM backfill, so --cia-vlmo-only refuses them all (#1511),
# and so does --cia-fre-only (#1589).
CIA_VLMO_CONFLICTS = (
    *(key for key in CONFLICTS if key != "cia_vlmo_only"),
    "doc_type", "fii_receipt", "fii_archive", "buyback_receipt", "buyback_archive", "ifdata_end",
)


async def run_fnet(args: argparse.Namespace) -> dict:
    """The FNET register for a delivery-date range and/or the full fund sweep."""
    from datetime import date as _date

    if not (args.fnet_start or args.fnet_sweep):
        raise SystemExit("--fnet-only needs --fnet-start and/or --fnet-sweep")
    ingestor = FnetIngestor()
    totals: dict = {}
    if args.fnet_start:
        start = _date.fromisoformat(args.fnet_start)
        end = _date.fromisoformat(args.fnet_end) if args.fnet_end else None
        logger.info("Starting FNET register backfill: %s..%s", start, end or "today")
        totals.update(await ingestor.backfill(start, end))
    if args.fnet_sweep:
        logger.info("Starting FNET fund sweep over the FII/FIDC registry")
        totals.update(await ingestor.sweep_all())
    logger.info("FNET backfill done: %s", totals)
    return totals


async def main(args: argparse.Namespace) -> None:
    totals: dict = {}
    cvm_failures: list = []
    # Both ledgers are pre-initialised: a --bacen-only or --b3-only run never
    # enters the CVM branch, and ensure_rows_landed reads them unconditionally.
    cvm_skips: List[str] = []
    start_ts = time.monotonic()
    doc_type = getattr(args, "doc_type", None)
    cia_vlmo_only = getattr(args, "cia_vlmo_only", False)
    if cia_vlmo_only:
        # First, so that no branch below can drop the flag.
        try:
            check_cia_vlmo_only(
                args.entity, args.start_year, args.end_year,
                **{key: getattr(args, key, None) for key in CIA_VLMO_CONFLICTS},
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if not args.cvm_only:
            raise SystemExit("cia_vlmo_only requires --cvm-only: without it BACEN and IBGE also run")
    cia_fre_only = getattr(args, "cia_fre_only", False)
    if cia_fre_only:
        # The same list. Both flags together were refused just above.
        if args.entity != "cia_aberta":
            raise SystemExit("--cia-fre-only requires --entity cia_aberta")
        mixed = [key for key in CIA_VLMO_CONFLICTS
                 if key != "cia_fre_only" and getattr(args, key, None) not in (None, False)]
        if mixed:
            raise SystemExit(f"cia_fre_only cannot be combined with {', '.join(mixed)}")
        if not args.cvm_only:
            raise SystemExit("cia_fre_only requires --cvm-only: without it BACEN and IBGE also run")
    if doc_type == "cda_bancos":
        from pathlib import Path
        from src.pipeline.bank_month import plan

        try:
            period, pin = plan(args, os.getenv("POSTGRES_URL", ""))
        except (ValueError, TypeError, AttributeError) as exc:
            raise SystemExit(str(exc)) from exc
        archive = Path(args.blc5_archive).read_bytes() if args.blc5_archive else None
        await CVMIngestor().backfill(
            period.year, period.year, "fi", "cda_bancos", [(period.year, period.month)],
            bank_receipt=pin, bank_archive=archive,
        )
        return
    if doc_type == "trimestral_locacao":
        from pathlib import Path
        from src.pipeline.lease_year import plan

        try:
            year, pin = plan(args, os.getenv("POSTGRES_URL", ""))
        except (ValueError, TypeError, AttributeError) as exc:
            raise SystemExit(str(exc)) from exc
        archive = Path(args.fii_archive).read_bytes() if args.fii_archive else None
        await CVMIngestor().backfill(year, year, "fii", doc_type, fii_receipt=pin, fii_archive=archive)
        return
    if doc_type == "recompra_acoes":
        from pathlib import Path
        from src.pipeline.buyback_snapshot import plan

        try:
            pin = plan(args, os.getenv("POSTGRES_URL", ""))
        except (ValueError, TypeError, AttributeError) as exc:
            raise SystemExit(str(exc)) from exc
        archive = Path(args.buyback_archive).read_bytes() if args.buyback_archive else None
        await CVMIngestor().backfill(entity_filter="cia_aberta", doc_type_filter=doc_type,
                                     buyback_receipt=pin, buyback_archive=archive)
        return
    if getattr(args, "blc5_receipt", None) or getattr(args, "blc5_archive", None):
        raise SystemExit("BLC_5 arguments require --doc-type cda_bancos")
    if getattr(args, "fii_receipt", None) or getattr(args, "fii_archive", None):
        raise SystemExit("FII rental arguments require --doc-type trimestral_locacao")
    if getattr(args, "buyback_receipt", None) or getattr(args, "buyback_archive", None):
        raise SystemExit("Share buyback arguments require --doc-type recompra_acoes")
    if doc_type and args.entity != "fi":
        raise SystemExit("--doc-type requires --entity fi")
    if (getattr(args, "months", None) or getattr(args, "repair_gaps", False)) and not doc_type:
        raise SystemExit("--months / --repair-gaps require --entity fi --doc-type <t>")

    credit_start = getattr(args, "b3_credit_start", None)
    credit_end = getattr(args, "b3_credit_end", None)
    # `is not None`, not truthiness: the daily_ingest mode passes an empty
    # string when the operator leaves a date blank, and that must stop here,
    # not fall through to a default full backfill.
    if credit_start is not None or credit_end is not None:
        if not (credit_start and credit_end):
            raise SystemExit("--b3-credit-start and --b3-credit-end are both required")
        from src.pipeline.b3_credit_pipeline import B3CreditIngestor

        start, end = date.fromisoformat(credit_start), date.fromisoformat(credit_end)
        validate_credit_window(start, end)
        # Alone, bounded weekly requests; an incomplete slice stops with a red
        # audit. Zero DEB rows is valid when all sessions contain other assets.
        await B3CreditIngestor().backfill(start, end)
        return

    # Every issuer's corporate events, once (#882). The nightly sweep in
    # run_b3_events is incremental: a share or unit issuer that printed since
    # its proof, plus a rotating 1/14 of everyone else. This is the same code
    # path with full=True. It ran 2,597 issuers in 44 minutes on 2026-10-01.
    if getattr(args, "b3_corporate_events_full", False):
        logger.info("Starting B3 corporate-event full sweep: every issuer since the tape start")
        n = await B3Ingestor().ingest_corporate_events(full=True)
        ensure_rows_landed(n)
        return

    # FNET runs alone: it is paced at one request a second against an
    # undocumented endpoint, so it never rides along with a default backfill.
    if getattr(args, "fnet_only", False):
        await run_fnet(args)
        return

    # BCB IF.data (#1456) runs alone too: ~722k rows and 64 Olinda calls per
    # quarter, from 2014Q1. Every quarter refetches every slice.
    if getattr(args, "ifdata_only", False):
        from src.pipeline.ingest_ifdata import IfDataIngestor

        logger.info("Starting BCB IF.data backfill: %s..%s", args.ifdata_start, args.ifdata_end or "last closed quarter")
        n = await IfDataIngestor().backfill(start=args.ifdata_start, end=args.ifdata_end)
        ensure_rows_landed(sum(n.values()))
        return

    # Full cash-distribution history runs alone too: it is a few thousand
    # small paged calls to B3's listed-companies proxy, and its issuer universe
    # is every code that printed since --b3-start-year. A company delisted
    # since then is not in B3's catalog, so it is queried by the name the
    # tape printed for it (B3Ingestor._tape_names); renamed codes are
    # skipped because their history comes under the current name.
    if getattr(args, "b3_cash_dividends_only", False):
        start = date(args.b3_start_year, 1, 1)
        lookback = (date.today() - start).days
        logger.info("Starting B3 cash-dividend history backfill: issuers since %s", start)
        n = await B3Ingestor().ingest_cash_dividends(
            lookback_days=lookback, full_history=True
        )
        ensure_rows_landed(n)
        return

    # B3's consolidated trade file, segment FORWARD (migration 57): the fixed
    # income ETFs COTAHIST does not carry. One file per weekday, alone, from
    # --b3-trade-consolidated-start; sessions before B3's retention edge
    # answer an empty file and are logged skipped.
    if getattr(args, "b3_trade_consolidated_start", None):
        start = date.fromisoformat(args.b3_trade_consolidated_start)
        logger.info("Starting B3 consolidated trades backfill from %s", start)
        tc_totals = await B3Ingestor().backfill_trade_consolidated(start)
        ensure_rows_landed(sum(tc_totals.values()))
        return

    if not args.bacen_only and not args.b3_only and not args.ibge_only:
        logger.info(
            "Starting CVM backfill: start_year=%d entity=%s doc_type=%s",
            args.start_year,
            args.entity or "all",
            doc_type or "all",
        )
        ingestor = CVMIngestor()

        months = parse_months(getattr(args, "months", None))
        if getattr(args, "repair_gaps", False):
            if months:
                raise SystemExit("--repair-gaps and --months are mutually exclusive")
            months = [
                (g.year, g.month)
                for g in missing_fi_months(
                    ingestor._supabase, doc_type,
                    start_year=args.start_year, end_year=args.end_year,
                )
            ]
            if not months:
                logger.info(
                    "No fi/%s gaps between %d and %s — nothing to repair.",
                    doc_type, args.start_year, args.end_year or "today",
                )
                return
        if months is not None and not months:
            raise SystemExit("--months matched no slices")

        # A failed slice raises CVMRunFailed after every other slice ran (#691).
        # The other sources still run; ensure_no_failed_slices fails the
        # process at the end, from the same ledger.
        try:
            cvm_totals = await ingestor.backfill(
                start_year=args.start_year,
                end_year=args.end_year,
                entity_filter=args.entity,
                doc_type_filter=doc_type,
                months=months,
                cia_fre_only=cia_fre_only,
                cia_vlmo_only=cia_vlmo_only,
            )
        except CVMRunFailed as exc:
            cvm_totals = exc.totals
        totals.update(cvm_totals)
        cvm_failures = list(ingestor.failures)
        cvm_skips = list(ingestor.skips)

    if not args.cvm_only and not args.b3_only and not args.ibge_only:
        bacen_sources = parse_bacen_sources(getattr(args, "bacen_sources", None))
        logger.info(
            "Starting BACEN backfill: start=%s sources=%s",
            args.bacen_start, bacen_sources or "all",
        )
        bacen_ingestor = BacenIngestor()
        bacen_totals = await bacen_ingestor.backfill(
            start=args.bacen_start, sources=bacen_sources,
        )
        totals.update(bacen_totals)

    # IBGE SIDRA: the IPCA item tree with weights (tables 1419 + 7060). Runs
    # with the default everything-backfill and with --ibge-only; a
    # --bacen-only run stays BACEN-only so the workflow's BACEN job is
    # unchanged.
    if args.ibge_only or not (args.cvm_only or args.b3_only or args.bacen_only):
        logger.info("Starting IBGE IPCA backfill: start=%s", args.ibge_start)
        ibge_totals = await IbgeIngestor().backfill(start=args.ibge_start)
        totals.update(ibge_totals)

    # Yearly COTAHIST zips are large (options + cash). Opt-in only so a default
    # CVM+BACEN backfill does not stall on millions of B3 rows.
    if args.b3_only or args.include_b3:
        logger.info(
            "Starting B3 COTAHIST backfill: start_year=%d end_year=%s",
            args.b3_start_year,
            args.end_year,
        )
        b3_ingestor = B3Ingestor()
        b3_totals = await b3_ingestor.backfill(
            start_year=args.b3_start_year,
            end_year=args.end_year,
        )
        totals.update(b3_totals)

    elapsed = time.monotonic() - start_ts
    total_rows = sum(totals.values())
    logger.info(
        "Backfill complete in %.1fs — %d total rows: %s",
        elapsed, total_rows, totals,
    )
    ensure_rows_landed(total_rows, skips=cvm_skips, failures=cvm_failures)
    ensure_no_failed_slices(cvm_failures)


# One B3 credit backfill dispatch is one recovery slice. OPEN_ITEMS item 18:
# the owner approves each slice on its own (13 weekly slices for 01/07 to
# 29/09/2026; one week of raw CSV measured 82.13 MB), and no annual backfill.
CREDIT_BACKFILL_MAX_DAYS = 7


def validate_credit_window(start: date, end: date) -> None:
    """Refuse an empty or over-wide B3 credit window. Never trim it."""
    if end < start:
        raise SystemExit(f"B3 credit window is empty: end {end} is before start {start}")
    days = (end - start).days + 1
    if days > CREDIT_BACKFILL_MAX_DAYS:
        raise SystemExit(
            f"B3 credit window is {days} days; one dispatch takes at most "
            f"{CREDIT_BACKFILL_MAX_DAYS} (one owner-approved slice, OPEN_ITEMS item 18)"
        )


def ensure_rows_landed(
    total_rows: int,
    skips: Sequence[str] = (),
    failures: Sequence = (),
) -> None:
    """Fail the process when a backfill upserts nothing it should have.

    A backfill exists to land rows; zero across every slice usually means every
    fetch failed (e.g. CVM refusing the runner's IP — the 2026-06-10 run spent
    4h failing each download, printed "0 total rows", and exited 0, so CI showed
    green while the 2024/2025 partitions stayed empty). Exiting non-zero makes
    that visible in CI instead of masquerading as success. Re-running over
    already-complete years still lands rows: upsert_rows counts rows PROCESSED,
    not rows the server changed, so #183's IS DISTINCT FROM guard did not turn
    an idempotent re-run into a false zero here.

    Two zeros are not that failure, and this used to conflate all three:

    * **Every requested slice was skipped.** Run 33659046190 asked for exactly
      one slice, fi/cda_debentures/2005. #184 correctly classified it 'skipped'
      — the 2005 HIST archive predates block 6, and its five sibling blocks
      prove it is the right archive — and then this guard failed the job with
      "every fetch likely failed; check network/CVM availability", which was
      false in every clause. A source that has not published what you asked for
      is not an outage, and a red run that means "working as intended" is how
      people learn to ignore red runs.
    * **Slices failed.** Then ensure_no_failed_slices() reports it next, naming
      each one. Exiting here first would replace that specific list with a
      guess about the network.

    Only an unexplained zero — nothing skipped, nothing failed, nothing landed —
    is still fatal.
    """
    if total_rows:
        return
    if failures:
        # Deliberately quiet: ensure_no_failed_slices names the slices.
        return
    if skips:
        logger.info(
            "Backfill upserted 0 rows because every requested slice was skipped "
            "— the source has not published them. Not a failure:"
        )
        for skip in skips:
            logger.info("  %s", skip)
        return
    logger.error(
        "Backfill upserted 0 rows across all slices, with nothing skipped and "
        "nothing recorded as failed — treating as failure (check network/CVM "
        "availability, and that the requested filters match any slice)"
    )
    sys.exit(1)


def parse_bacen_sources(raw: Optional[str]) -> Optional[List[str]]:
    """Parse "sgs,ptax" into ["sgs", "ptax"]; None when nothing was requested.

    Validation of the names is BacenIngestor._sources' job (it owns the
    list); this only splits. An empty string is a mistake, not "all".
    """
    if raw is None:
        return None
    names = [part.strip() for part in raw.split(",") if part.strip()]
    if not names:
        raise SystemExit("--bacen-sources: expected sgs, ptax and/or expectativas")
    return names


def parse_months(raw: Optional[str]) -> Optional[List[Tuple[int, int]]]:
    """Parse "2019-04,2019-07,2023-01" into [(2019, 4), (2019, 7), (2023, 1)].

    Returns None when nothing was requested (the normal full-range backfill).
    Raises SystemExit on anything malformed: a repair run is aimed at named
    slices, and silently dropping one the operator listed would leave a gap
    they believe is closed.
    """
    if raw is None:
        return None
    months: List[Tuple[int, int]] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        match = re.fullmatch(r"(\d{4})-(\d{1,2})", token)
        if not match:
            raise SystemExit(
                f"--months: {token!r} is not YYYY-MM (e.g. 2019-04,2023-01)"
            )
        year, month = int(match.group(1)), int(match.group(2))
        if not 1 <= month <= 12:
            raise SystemExit(f"--months: {token!r} has no month {month}")
        months.append((year, month))
    return sorted(set(months))


def ensure_no_failed_slices(failures: Sequence) -> None:
    """Fail the process when any requested slice ended in 'error'.

    ensure_rows_landed() only catches the all-zero case. The 2026-08-27
    balancete backfill upserted ~81.7M rows and exited 0 while 32 monthly
    slices had failed — every ingest_* method then caught its own exception,
    wrote the audit row and returned 0, so the totals looked healthy and CI
    was green. Since #691 a failed slice raises; backfill() raises CVMRunFailed
    after every slice ran, and this check fails the process from the ledger.
    A backfill that did not load what it was asked to load is a failed backfill.

    'skipped' slices (CVM 404 for a month that is not published yet) are not in
    the ledger and never fail a run — see CVMIngestor._record_failure.
    """
    if not failures:
        return
    logger.error(
        "Backfill finished with %d failed slice(s) — the rows it did upsert "
        "are real, but the requested range is incomplete:", len(failures),
    )
    for failure in failures:
        logger.error("  %s", failure)
    sys.exit(1)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Full historical CVM + BACEN backfill")
    parser.add_argument(
        "--start-year", type=int, default=2019,
        help="First year to download (default: 2019)"
    )
    parser.add_argument(
        "--end-year", type=int, default=None,
        help="Last year (inclusive, default: current year)"
    )
    parser.add_argument(
        "--entity", type=str, default=None,
        choices=["fi", "fidc", "fip", "fiagro", "fii", "securit", "cia_aberta", "etf", "oferta"],
        help="Limit CVM download to one entity (fi | fidc | fip | fiagro | fii | securit | cia_aberta | etf)"
    )
    parser.add_argument(
        "--doc-type",
        choices=["inf_diario", "inf_diario_month_end", "cda", "cda_acoes", "cda_cotas", "cda_debentures", "cda_bancos",
                 "perfil_mensal", "balancete", "lamina", "extrato", "trimestral_locacao",
                 "recompra_acoes"],
        default=None,
        help="Limit an --entity fi backfill to one document type "
             "(local rehearsals: trimestral_locacao with --entity fii, recompra_acoes with --entity cia_aberta)",
    )
    parser.add_argument("--blc5-receipt", help="Reviewed audit JSON, one BLC_5 month only")
    parser.add_argument("--blc5-archive", help="Local CDA ZIP for a network-free BLC_5 rehearsal")
    parser.add_argument("--fii-receipt", help="Reviewed audit JSON, one FII quarterly archive year only")
    parser.add_argument("--fii-archive", help="Local quarterly ZIP for a network-free FII rental rehearsal")
    parser.add_argument("--buyback-receipt", help="Reviewed audit JSON, one share-buyback snapshot only")
    parser.add_argument("--buyback-archive", help="Local buyback ZIP for a network-free rehearsal")
    parser.add_argument(
        "--cia-fre-only", action="store_true",
        help="Limit an --entity cia_aberta backfill to the FRE tables (no ITR/DFP, IPE, FCA, VLMO). Requires --cvm-only",
    )
    parser.add_argument(
        "--cia-vlmo-only", action="store_true",
        help="Limit an --entity cia_aberta backfill to the two VLMO tables, 2018 on (no ITR/DFP, IPE, FCA, FRE). Requires --cvm-only",
    )
    parser.add_argument(
        "--months", type=str, default=None,
        help=(
            "Repair only these competency months, comma-separated YYYY-MM "
            "(e.g. 2019-04,2023-01). Requires --entity fi --doc-type; replaces "
            "the year range for the FI monthly loop so nothing else is refetched."
        ),
    )
    parser.add_argument(
        "--repair-gaps", action="store_true",
        help=(
            "Resolve --months automatically: every published month with no rows "
            "in the --doc-type table. Requires --entity fi --doc-type."
        ),
    )
    parser.add_argument(
        "--bacen-start", type=str, default="2019-01-01",
        help="Start date for BACEN data (ISO format, default: 2019-01-01)"
    )
    parser.add_argument(
        "--bacen-sources", type=str, default=None,
        help=(
            "Comma-separated BACEN sources to run: sgs, ptax, expectativas "
            "(default: all three). The SGS history load is "
            "--bacen-only --bacen-sources sgs --bacen-start 1980-01-01."
        ),
    )
    parser.add_argument(
        "--ibge-start", type=str, default="2012-01-01",
        help=(
            "First month of the IBGE IPCA item tree (ISO date, default: "
            "2012-01-01 — where SIDRA table 1419 begins; 7060 takes over at 2020-01)"
        ),
    )
    parser.add_argument(
        "--ibge-only", action="store_true",
        help="Skip CVM, BACEN and B3; backfill only the IBGE IPCA item tree"
    )
    parser.add_argument(
        "--cvm-only", action="store_true",
        help="Skip BACEN ingestion"
    )
    parser.add_argument(
        "--bacen-only", action="store_true",
        help="Skip CVM ingestion"
    )
    parser.add_argument(
        "--include-b3", action="store_true",
        help="Also backfill B3 COTAHIST yearly quotation zips (large)"
    )
    parser.add_argument(
        "--b3-only", action="store_true",
        help="Skip CVM and BACEN; backfill only B3 COTAHIST yearly zips"
    )
    parser.add_argument(
        "--fnet-only", action="store_true",
        help="Skip everything else; backfill only the FNET document register (B3 Fundos.NET)"
    )
    parser.add_argument(
        "--fnet-start", type=str, default=None,
        help="First FNET delivery day (ISO date). One request-set per day, paced at 1/s."
    )
    parser.add_argument(
        "--fnet-end", type=str, default=None,
        help="Last FNET delivery day (ISO date, default: today)"
    )
    parser.add_argument(
        "--fnet-sweep", action="store_true",
        help="Link every FII/FIDC in cvm_fund_registry to its FNET documents (cnpjFundo queries)"
    )
    parser.add_argument(
        "--b3-cash-dividends-only", action="store_true",
        help="Skip everything else; backfill B3's full cash-distribution history "
             "for every issuer that printed since --b3-start-year"
    )
    parser.add_argument(
        "--b3-trade-consolidated-start", type=str, default=None,
        help="Skip everything else; backfill B3's consolidated trade file "
             "(fixed income ETFs, segment FORWARD) from this ISO date to today"
    )
    parser.add_argument(
        "--b3-start-year", type=int, default=2019,
        help="First year of B3 COTAHIST yearly zips (default: 2019)"
    )
    parser.add_argument(
        "--b3-credit-start", default=None,
        help="Only OTC debenture ConsolidatedRecords, from this ISO date (weekly slices)"
    )
    parser.add_argument(
        "--b3-credit-end", default=None,
        help="Last completed day for --b3-credit-start; does not assume M-18 is available. "
             "The window is at most 7 days: one owner-approved slice (OPEN_ITEMS item 18)"
    )
    parser.add_argument(
        "--b3-corporate-events-full", action="store_true",
        help="Skip everything else; sweep every issuer's B3 corporate events once "
             "(the nightly run sweeps a rotating 1/14)"
    )
    parser.add_argument(
        "--ifdata-only", action="store_true",
        help="Skip everything else; backfill BCB IF.data quarters (bank register + 16 reports)"
    )
    parser.add_argument(
        "--ifdata-start", type=str, default="201403",
        help="First IF.data quarter, YYYYMM quarter-end (default: 201403 = 2014Q1)"
    )
    parser.add_argument(
        "--ifdata-end", type=str, default=None,
        help="Last IF.data quarter, YYYYMM quarter-end (default: the last closed quarter)"
    )
    return parser.parse_args()


if __name__ == "__main__":
    asyncio.run(main(parse_args()))

"""One inspected FII quarterly archive per rehearsal. No production dispatcher (#1527)."""

import json
import re
from datetime import date

from src.parsers.fii_locacao import FIRST_YEAR, MEMBERS, PARSER_VERSION
from src.pipeline.bank_month import local_target as _local_target
from src.store.fii_locacao import LABEL, TEST_DATABASE, count_rows, current_filings

DOC_TYPE = "trimestral_locacao"
# Every other source selector of run_backfill. One of them set is a mixed scope.
CONFLICTS = ("months", "repair_gaps", "cia_fre_only", "cia_vlmo_only", "include_b3", "b3_only", "bacen_only",
             "ibge_only", "fnet_only", "fnet_start", "fnet_end", "fnet_sweep",
             "b3_cash_dividends_only", "b3_trade_consolidated_start", "b3_corporate_events_full",
             "ifdata_only", "bacen_sources", "b3_credit_start", "b3_credit_end",
             "blc5_receipt", "blc5_archive")


def local_target(url: str) -> None:
    _local_target(url, LABEL, TEST_DATABASE)


def check_receipt(pin, year: int) -> dict:
    """The reviewed output of scripts.audit_fii_locacao for exactly this year."""
    members = pin.get("members") if isinstance(pin, dict) else None
    if (not isinstance(members, dict) or members.keys() != MEMBERS.keys()
            or pin.get("archive_year") != year or pin.get("parser_version") != PARSER_VERSION
            or pin.get("unattributed_rows") != 0
            or type(pin.get("previous_id", 0)) is not int or pin.get("previous_id", 0) < 0
            or not all(re.fullmatch("[0-9a-f]{64}", str(sha))
                       for sha in (pin.get("archive_sha256"), *(m.get("sha256") for m in members.values())))):
        raise ValueError(f"{LABEL} require the reviewed audit JSON for that archive year")
    return pin


def plan(args, url: str) -> tuple[int, dict]:
    """Validate every boundary before opening a connection or fetching bytes."""
    local_target(url)
    if (args.entity != "fii" or args.doc_type != DOC_TYPE or not args.cvm_only
            or any(getattr(args, key, None) not in (None, False) for key in CONFLICTS)):
        raise ValueError(f"{LABEL} require only --cvm-only --entity fii and one archive year")
    year = args.start_year
    if not FIRST_YEAR <= year <= date.today().year or args.end_year != year:
        raise ValueError(f"{LABEL} need one archive year, {FIRST_YEAR} onwards")
    return year, check_receipt(json.loads(args.fii_receipt or "{}"), year)


def revision_years(as_of: date) -> list[int]:
    """Archives the source still regenerates, newest first. No scheduled I/O.

    On 26 December 2026 the source rewrote the files of 2022 to 2026 and had
    left 2021 alone since December 2025. That is this year and the four before
    it, so an opt-in probe costs at most five conditional requests.
    """
    return [year for year in range(as_of.year, as_of.year - 5, -1) if year >= FIRST_YEAR]


def release_health(client, year: int) -> dict:
    """Reconcile the latest accepted state of one archive year with its receipts."""
    with client.cursor() as cur:
        cur.execute("""
            SELECT r.id, r.first_observed_at, r.filings,
                   (SELECT count(DISTINCT (j.cnpj, j.data_referencia))
                    FROM public.cvm_fii_locacao_reject j WHERE j.release_id = r.id)
            FROM public.cvm_fii_locacao_release r
            WHERE r.archive_year = %s ORDER BY r.first_observed_at DESC LIMIT 1
        """, (year,))
        release = cur.fetchone()
        if not release:
            return {"status": "unloaded"}
        filings = current_filings(cur, year)
        rows = count_rows(cur, filings)
    return {"status": "ok", "release_id": release[0], "first_observed_at": release[1],
            "filings": len(filings), "held_filings": release[3], "rows": rows,
            "first_reference_date": min((day for _, day in filings), default=None)}

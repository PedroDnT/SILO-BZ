"""One inspected CDA release per rehearsal. No production dispatcher (#1527)."""

import json
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from psycopg2 import ProgrammingError
from psycopg2.extensions import parse_dsn

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.fi_cda_bancos import PARSER_VERSION
from src.store.cda_bancos import check_rehearsal_target


def local_target(url: str, label: str = "BLC_5", dbname: str = "silo_blc5_test") -> None:
    # parse_dsn only sees the URI. libpq also reads a service profile and
    # can route by hostaddr independently of the explicitly supplied host.
    for key in ("PGHOSTADDR", "PGSERVICE"):
        if key in os.environ:
            raise ValueError(f"{label} rehearsal requires {key} to be unset")
    if not url.startswith(("postgres://", "postgresql://")) or "?" in url or "#" in url:
        raise ValueError(f"{label} requires a local PostgreSQL URL without options")
    try:
        target = parse_dsn(url)
    except ProgrammingError:
        raise ValueError(f"{label} requires a local PostgreSQL URL") from None
    check_rehearsal_target(target, label, dbname)


def plan(args, url: str) -> tuple[date, dict]:
    """Validate every boundary before opening a connection or fetching bytes."""
    local_target(url)
    conflicts = ("repair_gaps", "cia_fre_only", "cia_vlmo_only", "include_b3", "b3_only", "bacen_only",
                 "ibge_only", "fnet_only", "fnet_start", "fnet_end", "fnet_sweep",
                 "b3_cash_dividends_only", "b3_trade_consolidated_start", "b3_corporate_events_full",
                 "ifdata_only", "bacen_sources")
    if (args.entity != "fi" or args.doc_type != "cda_bancos" or not args.cvm_only
            or any(getattr(args, key, None) for key in conflicts)
            or any(getattr(args, key, None) is not None for key in ("b3_credit_start", "b3_credit_end"))
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", args.months or "")):
        raise ValueError("BLC_5 requires only --cvm-only --entity fi and one --months YYYY-MM")
    month = date.fromisoformat(args.months + "-01")
    if not (2023 <= month.year == args.start_year == args.end_year and month <= date.today()):
        raise ValueError("BLC_5 needs one matching monthly archive year, 2023 onwards")
    pin = json.loads(args.blc5_receipt or "{}")
    pattern = DatasetConfig.FI_DATASETS["cda_bancos"]["csv_name_pattern"]
    expected = pattern.format(year=month.year, month=month.month)
    if (not isinstance(pin, dict) or pin.get("period") != month.isoformat()
            or pin.get("member", "").rsplit("/", 1)[-1].casefold() != expected.casefold()
            or pin.get("parser_version") != PARSER_VERSION
            or not all(re.fullmatch("[0-9a-f]{64}", str(pin.get(k))) for k in ("archive_sha256", "member_sha256"))
            or not all(type(pin.get(k)) is int and pin[k] > 0 for k in ("source_rows", "funds_or_classes"))
            or pin["source_rows"] < pin["funds_or_classes"]
            or type(pin.get("previous_id", 0)) is not int or pin.get("previous_id", 0) < 0
            or "reported_brl" not in pin):
        raise ValueError("BLC_5 requires the reviewed audit JSON for that month")
    try:
        if pin["reported_brl"] is not None and not Decimal(str(pin["reported_brl"])).is_finite():
            raise ValueError("invalid reported BRL")
    except InvalidOperation as exc:
        raise ValueError("invalid reported BRL") from exc
    return month, pin

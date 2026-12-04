"""U.S. Treasury, Cboe, EIA and OFR files → `mkt_series` rows.

One long shape for every non-Brazilian daily series:
``{source, series_id, observation_date, value, unit}``. A cell the source left
empty is not a row (null stays absent, never 0). A header we do not know
raises: Treasury adds tenors over time (``1.5 Month`` and ``4 Mo`` appear in
2026 and not in 2008, measured), and a silently skipped new column is a
series that quietly never lands.

Contracts measured 2026-09-26/27:

* Treasury "Daily Treasury Par Yield Curve Rates", one CSV per year:
  ``Date,"1 Mo",…,"30 Yr"``, dates MM/DD/YYYY, newest first, values in %.
* Cboe ``VIX_History.csv``: ``DATE,OPEN,HIGH,LOW,CLOSE``, MM/DD/YYYY,
  1990-01-02 onward, index points. Licence-gated: see market_pipeline.
* EIA API v2 ``petroleum/pri/spt/data`` for series ``RBRTE`` (Europe Brent
  Spot Price FOB): JSON ``response.data[]`` with ``period`` (YYYY-MM-DD),
  ``series``, ``value`` (a string) and ``units`` (``$/BBL``).
* OFR Financial Stress Index ``fsi.csv``: ``Date`` (YYYY-MM-DD, oldest
  first, U.S. business days from 2000-01-03), the index, then its
  contributions: five categories that sum to it and three regions that sum
  to it again (checked on 2000-01-03). Zero is average stress; measured
  range -5.3 to 29.3. Kept: the index and its Volatility category.
* OFR's revision-history workbook: the values OFR replaced, per revision
  (see ``parse_ofr_fsi_revisions``).
"""

from __future__ import annotations

import csv
import io
import logging
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Tuple

from src.parsers.validation import DataValidator

logger = logging.getLogger(__name__)

TABLE = "mkt_series"
CONFLICT = ("source", "series_id", "observation_date")

SOURCE_TREASURY = "us_treasury"
SOURCE_CBOE = "cboe"
SOURCE_EIA = "eia"
SOURCE_OFR = "ofr"
SOURCE_NEFIN = "nefin"

# Treasury CSV header → series_id. Every header ever seen goes here; an
# unknown one raises (see module docstring).
TREASURY_TENORS: Dict[str, str] = {
    "1 Mo": "UST_PAR_1M",
    "1.5 Month": "UST_PAR_6W",
    "2 Mo": "UST_PAR_2M",
    "3 Mo": "UST_PAR_3M",
    "4 Mo": "UST_PAR_4M",
    "6 Mo": "UST_PAR_6M",
    "1 Yr": "UST_PAR_1Y",
    "2 Yr": "UST_PAR_2Y",
    "3 Yr": "UST_PAR_3Y",
    "5 Yr": "UST_PAR_5Y",
    "7 Yr": "UST_PAR_7Y",
    "10 Yr": "UST_PAR_10Y",
    "20 Yr": "UST_PAR_20Y",
    "30 Yr": "UST_PAR_30Y",
}
CBOE_VIX_COLUMNS: Dict[str, str] = {
    "OPEN": "VIX_OPEN", "HIGH": "VIX_HIGH", "LOW": "VIX_LOW", "CLOSE": "VIX_CLOSE",
}
EIA_BRENT = "RBRTE"
EIA_BRENT_SERIES_ID = "BRENT_SPOT_FOB"
# fsi.csv's header, whole and in order: a renamed or moved column raises.
OFR_FSI_HEADER: Tuple[str, ...] = (
    "Date", "OFR FSI", "Credit", "Equity valuation", "Safe assets", "Funding", "Volatility",
    "United States", "Other advanced economies", "Emerging markets",
)
OFR_FSI_SERIES: Dict[str, str] = {"OFR FSI": "OFR_FSI", "Volatility": "OFR_FSI_VOLATILITY"}
# The value a date had before OFR revised it, as its own series.
OFR_FIRST_RELEASE: Dict[str, str] = {s: f"{s}_FIRST_RELEASE" for s in OFR_FSI_SERIES.values()}

# Plausibility bounds per unit. A value outside is dropped and counted.
_BOUNDS = {
    "pct": (Decimal("-5"), Decimal("30")),
    "index_pts": (Decimal("0"), Decimal("200")),
    "usd_per_bbl": (Decimal("0"), Decimal("1000")),
    # OFR FSI and its contributions: signed, zero is average stress.
    "index": (Decimal("-100"), Decimal("100")),
    # NEFIN monthly factor returns as fractions (0.01 = 1%): a month outside
    # -100%..+100% is not a factor return.
    "fraction": (Decimal("-1"), Decimal("1")),
}

_validator = DataValidator()


class MarketFormatError(ValueError):
    """The file is not the documented shape."""


def _us_date(text: str, origin: str) -> date:
    try:
        return datetime.strptime(text.strip(), "%m/%d/%Y").date()
    except ValueError as exc:
        raise MarketFormatError(f"{origin}: unreadable date {text!r}") from exc


def _decimal(text: Any, origin: str) -> Any:
    if text is None or str(text).strip() in ("", "N/A", "NA", "."):
        return None
    try:
        return Decimal(str(text).strip())
    except InvalidOperation as exc:
        raise MarketFormatError(f"{origin}: non-numeric value {text!r}") from exc


def _keep(row: Dict[str, Any]) -> bool:
    errors, _ = _validator.validate_record(
        row, ["source", "series_id", "observation_date", "value"], {"observation_date": "date"}
    )
    if errors:
        return False
    # Open intervals: VIX and Brent must be strictly positive; yields may be
    # slightly negative (short bills, 2020); the FSI is signed.
    lo, hi = _BOUNDS[row["unit"]]
    return lo < row["value"] < hi


def _finish(rows: Iterable[Dict[str, Any]], origin: str) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    kept: List[Dict[str, Any]] = []
    seen: set = set()
    dropped = 0
    for row in rows:
        key = (row["series_id"], row["observation_date"])
        if key in seen:
            raise MarketFormatError(f"{origin}: {key} appears twice")
        seen.add(key)
        if _keep(row):
            kept.append(row)
        else:
            dropped += 1
    if dropped:
        logger.warning("%s: dropped %d implausible observations", origin, dropped)
    return kept, {"kept": len(kept), "dropped_invalid": dropped}


def parse_treasury_par_csv(text: str, *, origin: str = "treasury") -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    try:
        header = next(reader)
    except StopIteration:
        raise MarketFormatError(f"{origin}: empty file")
    if not header or header[0].strip() != "Date":
        raise MarketFormatError(f"{origin}: first column is {header[:1]}, expected Date")
    unknown = [h for h in header[1:] if h.strip() not in TREASURY_TENORS]
    if unknown:
        raise MarketFormatError(f"{origin}: unknown Treasury column(s) {unknown}")
    tenors = [TREASURY_TENORS[h.strip()] for h in header[1:]]

    def rows():
        for rec in reader:
            if not rec or not rec[0].strip():
                continue
            if len(rec) != len(header):
                raise MarketFormatError(f"{origin}: row {rec[:1]} has {len(rec)} fields, header {len(header)}")
            obs = _us_date(rec[0], origin)
            for series_id, cell in zip(tenors, rec[1:]):
                value = _decimal(cell, origin)
                if value is None:
                    continue
                yield {"source": SOURCE_TREASURY, "series_id": series_id,
                       "observation_date": obs, "value": value, "unit": "pct"}

    return _finish(rows(), origin)


def parse_cboe_vix_csv(text: str, *, origin: str = "cboe") -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    header = [h.strip().upper() for h in next(reader, [])]
    if header != ["DATE", *CBOE_VIX_COLUMNS]:
        raise MarketFormatError(f"{origin}: header {header}, expected DATE,OPEN,HIGH,LOW,CLOSE")

    def rows():
        for rec in reader:
            if not rec or not rec[0].strip():
                continue
            obs = _us_date(rec[0], origin)
            for column, cell in zip(CBOE_VIX_COLUMNS.values(), rec[1:]):
                value = _decimal(cell, origin)
                if value is None:
                    continue
                yield {"source": SOURCE_CBOE, "series_id": column,
                       "observation_date": obs, "value": value, "unit": "index_pts"}

    return _finish(rows(), origin)


def parse_eia_spot(records: List[Dict[str, Any]], *, origin: str = "eia") -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    def rows():
        for rec in records:
            if rec.get("series") != EIA_BRENT:
                raise MarketFormatError(f"{origin}: series {rec.get('series')!r}, asked for {EIA_BRENT}")
            if rec.get("units") != "$/BBL":
                raise MarketFormatError(f"{origin}: units {rec.get('units')!r}, expected $/BBL")
            value = _decimal(rec.get("value"), origin)
            if value is None:
                continue
            try:
                obs = date.fromisoformat(str(rec.get("period")))
            except ValueError as exc:
                raise MarketFormatError(f"{origin}: unreadable period {rec.get('period')!r}") from exc
            yield {"source": SOURCE_EIA, "series_id": EIA_BRENT_SERIES_ID,
                   "observation_date": obs, "value": value, "unit": "usd_per_bbl"}

    return _finish(rows(), origin)


def _ofr_row(series_id: str, obs: date, value: Decimal) -> Dict[str, Any]:
    return {"source": SOURCE_OFR, "series_id": series_id, "observation_date": obs,
            "value": value, "unit": "index"}


def parse_ofr_fsi_csv(text: str, *, origin: str = "ofr") -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    header = tuple(h.strip() for h in next(reader, []))
    if header != OFR_FSI_HEADER:
        raise MarketFormatError(f"{origin}: header {list(header)}, expected {list(OFR_FSI_HEADER)}")
    columns = {OFR_FSI_HEADER.index(name): series_id for name, series_id in OFR_FSI_SERIES.items()}

    def rows():
        for rec in reader:
            if not rec or not rec[0].strip():
                continue
            if len(rec) != len(OFR_FSI_HEADER):
                raise MarketFormatError(f"{origin}: row {rec[:1]} has {len(rec)} fields, header {len(OFR_FSI_HEADER)}")
            try:
                obs = date.fromisoformat(rec[0].strip())
            except ValueError as exc:
                raise MarketFormatError(f"{origin}: unreadable date {rec[0]!r}") from exc
            for i, series_id in columns.items():
                value = _decimal(rec[i], origin)
                if value is not None:
                    yield _ofr_row(series_id, obs, value)

    return _finish(rows(), origin)


def _cell(value: Any) -> str:
    return "" if value is None else str(value).strip()


def parse_ofr_fsi_revisions(payload: bytes, *, origin: str = "OFR FSI revisions"
                            ) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """First releases of every date OFR revised, from its revision workbook.

    One sheet per revision, named ``Revision YYYY-MM-DD``, holding each
    revised date's value before and after. Two layouts, both in the
    2023-06-27 edition (measured):

    * 2018 sheets: one header row ``Date, Old OFR FSI, Updated OFR FSI, …,
      Old Volatility, Updated Volatility, …``.
    * 2023 sheet: a row marking ``Old Values`` and ``New Values``, then two
      ten-column blocks, each headed like fsi.csv; the old block first.

    Returns the OLD values under the ``OFR_FIRST_RELEASE`` series ids.
    Sheets are read oldest revision first and a date keeps the value from
    its first revision: that is what was published before any revision. The
    current values are fsi.csv's (checked: identical to every "updated"
    value in the workbook).
    """
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(payload), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 — re-raised as a format error, never swallowed
        raise MarketFormatError(f"{origin}: not a readable xlsx workbook ({exc})") from exc
    sheets = []
    for ws in wb.worksheets:
        if not ws.title.startswith("Revision "):
            continue
        try:
            sheets.append((date.fromisoformat(ws.title[len("Revision "):].strip()), ws))
        except ValueError as exc:
            raise MarketFormatError(f"{origin}: sheet {ws.title!r} is not 'Revision YYYY-MM-DD'") from exc
    if not sheets:
        raise MarketFormatError(f"{origin}: no 'Revision YYYY-MM-DD' sheet")

    out: List[Dict[str, Any]] = []
    earlier: set = set()
    for _, ws in sorted(sheets, key=lambda s: s[0]):
        grid = [tuple(r) for r in ws.iter_rows(values_only=True)]
        at = next((i for i, r in enumerate(grid) if r and _cell(r[0]) == "Date"), None)
        if at is None:
            raise MarketFormatError(f"{origin} {ws.title}: no 'Date' header row")
        header = [_cell(c) for c in grid[at]]
        if "Old OFR FSI" in header:
            labels, width = {"OFR_FSI": "Old OFR FSI", "OFR_FSI_VOLATILITY": "Old Volatility"}, len(header)
        else:
            marker = [_cell(c) for c in grid[at - 1]] if at else []
            width = header.index("Date", 1) if header.count("Date") == 2 else 0
            if "Old Values" not in marker[:width] or "New Values" not in marker[width:]:
                raise MarketFormatError(f"{origin} {ws.title}: neither the Old/Updated nor the Old/New Values layout")
            labels = {"OFR_FSI": "OFR FSI", "OFR_FSI_VOLATILITY": "Volatility"}
        index = {}
        for series_id, label in labels.items():
            if label not in header[:width]:
                raise MarketFormatError(f"{origin} {ws.title}: no {label!r} column among the old values")
            index[series_id] = header.index(label)
        dates = set()
        for r in grid[at + 1:]:
            if not r or all(c is None for c in r):
                continue
            if not isinstance(r[0], datetime):
                raise MarketFormatError(f"{origin} {ws.title}: a row starts with {r[0]!r}, not a date")
            obs = r[0].date()
            if obs in earlier:
                continue
            dates.add(obs)
            for series_id, i in index.items():
                value = _decimal(r[i], origin)
                if value is not None:
                    out.append(_ofr_row(OFR_FIRST_RELEASE[series_id], obs, value))
        earlier |= dates
    return _finish(out, origin)


# NEFIN-USP monthly risk factors, value weighted (#1286 step 2). Owner decision
# 2026-12-02: internal use only (mkt_series has no client grant); the API serves
# fund alphas and betas, never these series. Cite: NEFIN (2026). Risk Factors.
# Center for Research in Financial Economics, University of São Paulo.
# Header and units read from the live file on 2026-12-02: one row per complete
# month, returns as fractions, each factor the spread of two portfolios' monthly
# returns (not compounded daily factors).
NEFIN_MONTHLY_HEADER: Tuple[str, ...] = (
    "year", "month", "Rm_minus_Rf", "SMB", "HML", "WML", "IML", "Risk_Free",
)
NEFIN_SERIES: Dict[str, str] = {
    "Rm_minus_Rf": "NEFIN_VW_M_MKT", "SMB": "NEFIN_VW_M_SMB", "HML": "NEFIN_VW_M_HML",
    "WML": "NEFIN_VW_M_WML", "IML": "NEFIN_VW_M_IML", "Risk_Free": "NEFIN_VW_M_RF",
}


def parse_nefin_monthly_csv(text: str, *, origin: str = "nefin monthly"
                            ) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """NEFIN's monthly value-weighted factor file → mkt_series rows.

    observation_date is the first day of the factor's month. A changed header
    raises; a blank cell stores nothing (null stays null).
    """
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    header = tuple(h.strip().strip('"') for h in next(reader, []))
    if header != NEFIN_MONTHLY_HEADER:
        raise MarketFormatError(f"{origin}: header {list(header)}, expected {list(NEFIN_MONTHLY_HEADER)}")

    def rows():
        for rec in reader:
            if not rec or not "".join(rec).strip():
                continue
            if len(rec) != len(NEFIN_MONTHLY_HEADER):
                raise MarketFormatError(f"{origin}: row {rec[:2]} has {len(rec)} fields, header {len(NEFIN_MONTHLY_HEADER)}")
            try:
                obs = date(int(rec[0]), int(rec[1]), 1)
            except ValueError as exc:
                raise MarketFormatError(f"{origin}: unreadable month {rec[:2]!r}") from exc
            for i, name in enumerate(NEFIN_MONTHLY_HEADER[2:], start=2):
                value = _decimal(rec[i], origin)
                if value is not None:
                    yield {"source": SOURCE_NEFIN, "series_id": NEFIN_SERIES[name],
                           "observation_date": obs, "value": value, "unit": "fraction"}

    return _finish(rows(), origin)

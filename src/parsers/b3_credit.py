"""B3 ConsolidatedRecords: debenture observations, never holdings marks.

The published grain is (trade date, Código IF, settlement date, classification).
Last/reference PU are instrument-wide, unlike the grouped min/avg/max PU and
volume. The reference PU can be modeled. No rate is inferred from a price.
See docs/reference/research/debenture-secondary-market-capture.md.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from src.parsers.b3_bdi import B3BdiParseError, _norm, parse_date, parse_number
from src.parsers.validation import DataValidator

SOURCE = "b3_bdi_consolidated_records"
TABLE_NAME = "ConsolidatedRecords"

# Discover by label, never offset. Labels are from B3's consolidated glossary.
FIELDS = {
    "trade_date": "Data Negócio",
    "instrument_type": "Instrumento Financeiro",
    "instrument_code": "Código IF",
    "isin": "Código ISIN",
    "issuer_name": "Emissor",
    "settlement_date": "Data Liquidação",
    "quantity": "Quantidade Negociada",
    "min_price": "Preço Mínimo",
    "avg_price": "Preço Médio",
    "max_price": "Preço Máximo",
    "last_price": "Último Preço",
    "reference_price": "Preço de Referência",
    "trade_count": "Número de Negócios",
    "volume_brl": "Volume Financeiro (R$)",
    "trade_classification": "Classificação do Negócio",
    "oscillation_pct": "Oscilação",
}
UNITS = {
    "quantity": "units", "min_price": "BRL/unit", "avg_price": "BRL/unit",
    "max_price": "BRL/unit", "last_price": "BRL/unit",
    "reference_price": "BRL/unit", "trade_count": "trades",
    "volume_brl": "BRL", "oscillation_pct": "percent",
}
_NUMBER = re.compile(r"^-?(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d+)?%?$")
_VALIDATOR = DataValidator()


@dataclass
class ParsedCredit:
    rows: list[dict]
    delivered_dates: list[date]
    debenture_gap_dates: list[date]
    source_rows: int
    dropped_rows: int


def _number(text: str, field: str) -> Decimal | None:
    text = text.strip().replace("\xa0", "")
    if text in {"", "-", "--"}:
        return None
    if not _NUMBER.fullmatch(text):
        raise ValueError(f"invalid {field}")
    if text.endswith("%") and field != "oscillation_pct":
        raise ValueError(f"unexpected percent in {field}")
    value = parse_number(text)
    if value is None or not value.is_finite():
        raise ValueError(f"invalid {field}")
    if field != "oscillation_pct" and value < 0:
        raise ValueError(f"negative {field}")
    if field.endswith("price") and value == 0:
        raise ValueError(f"zero {field}")
    if field == "trade_count" and value != value.to_integral_value():
        raise ValueError("fractional trade_count")
    return value


def parse(text: str, start: date, end: date) -> ParsedCredit:
    """Parse a range, counting invalid rows and refusing ambiguous identity.

    Count publication dates across all instruments and note delivered dates with
    no DEB rows. Only a parse without dropped rows can confirm those gaps.
    The caller must mark any drop/missing session incomplete.
    """
    if end < start:
        raise ValueError("end precedes start")
    lines = list(csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=";"))
    required = {_norm(v) for v in FIELDS.values()}
    header_at = next((i for i, row in enumerate(lines)
                      if required <= {_norm(c) for c in row}), None)
    if header_at is None:
        raise B3BdiParseError("ConsolidatedRecords: missing published column labels")
    header = [c.strip() for c in lines[header_at]]
    normalized = [_norm(c) for c in header]
    if any(normalized.count(label) != 1 for label in required):
        raise B3BdiParseError("ConsolidatedRecords: duplicate column labels")
    ix = {name: normalized.index(_norm(label)) for name, label in FIELDS.items()}
    last_column = max(ix.values())
    out: dict[tuple, dict] = {}
    dates: set[date] = set()
    debenture_dates: set[date] = set()
    source_rows = dropped = 0
    for cells in lines[header_at + 1:]:
        if not any(c.strip() for c in cells):
            continue
        source_rows += 1
        if len(cells) <= last_column:
            dropped += 1
            continue
        session = parse_date(cells[ix["trade_date"]].strip())
        instrument_type = cells[ix["instrument_type"]].strip().upper()
        if session is None or instrument_type in {"", "-", "--"}:
            dropped += 1
            continue
        if not start <= session <= end:
            raise B3BdiParseError(f"ConsolidatedRecords: date {session} outside {start}..{end}")
        dates.add(session)
        if instrument_type != "DEB":
            continue
        debenture_dates.add(session)
        raw = {k: cells[i].strip() for k, i in ix.items()}
        settlement = parse_date(raw["settlement_date"])
        if settlement is None:
            dropped += 1
            continue
        record = {
            "instrument_code": raw["instrument_code"], "trade_date": session,
            "settlement_date": settlement,
            "trade_classification": raw["trade_classification"],
            "isin": raw["isin"] or None, "issuer_name": raw["issuer_name"] or None,
        }
        try:
            metrics = {key: _number(raw[key], key) for key in UNITS}
        except ValueError:
            dropped += 1
            continue
        errors, _ = _VALIDATOR.validate_record(
            {**record, **metrics},
            ["instrument_code", "trade_date", "settlement_date", "trade_classification"],
            {"trade_date": "date", "settlement_date": "date",
             **{key: "numeric" for key in UNITS}},
        )
        if errors or settlement < session:
            dropped += 1
            continue
        # Hash the complete original row, including newly added source columns.
        envelope = dict(zip(header, cells))
        record["row_sha256"] = hashlib.sha256(json.dumps(
            envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()).hexdigest()
        record["metrics"] = metrics
        key = (session, record["instrument_code"], settlement, record["trade_classification"])
        if key in out and out[key] != record:
            raise B3BdiParseError(f"ConsolidatedRecords: conflicting rows for {key}")
        out[key] = record
    if not source_rows:
        raise B3BdiParseError("ConsolidatedRecords: header without data, not a proven empty slice")
    return ParsedCredit(
        rows=list(out.values()),
        delivered_dates=sorted(dates),
        debenture_gap_dates=[] if dropped else sorted(dates - debenture_dates),
        source_rows=source_rows,
        dropped_rows=dropped,
    )


def sha256_text(text: str) -> str:
    """Hex SHA-256 of the UTF-8 bytes, the same digest as payload_sha256."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _line_cells(line: str) -> list[str]:
    """One line's cells, for cutting only. A line csv cannot read is undated."""
    try:
        return next(csv.reader([line.rstrip("\r\n")], delimiter=";"), [])
    except csv.Error:
        return []


def split_by_trade_date(text: str) -> list[tuple[date | None, str]]:
    """Cut a raw export into consecutive pieces, one run of lines per trade date.

    Lossless by construction: the pieces, joined in order, are the exact input
    (every line keeps its own newline). Lines before and including the header,
    and any line whose trade date does not parse, form pieces dated None. A file
    whose header is not found is one undated piece. This only decides where to
    cut the stored bytes; it never validates or drops a row (``parse`` does).
    It never raises: the raw file is saved before anything may fail on it.
    """
    lines = text.split("\n")
    lines = [line + "\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])
    if not lines:
        return [(None, text)]
    required = {_norm(v) for v in FIELDS.values()}
    header_at = date_at = None
    for i, line in enumerate(lines):
        normalized = [_norm(c) for c in _line_cells(line.lstrip("\ufeff"))]
        if required <= set(normalized):
            header_at, date_at = i, normalized.index(_norm(FIELDS["trade_date"]))
            break
    if header_at is None:
        return [(None, text)]
    pieces: list[tuple[date | None, str]] = [(None, "".join(lines[:header_at + 1]))]
    run_date, run = None, []
    for line in lines[header_at + 1:]:
        cells = _line_cells(line)
        session = parse_date(cells[date_at].strip()) if len(cells) > date_at else None
        if run and session != run_date:
            pieces.append((run_date, "".join(run)))
            run = []
        run_date = session
        run.append(line)
    if run:
        pieces.append((run_date, "".join(run)))
    if "".join(body for _, body in pieces) != text:
        return [(None, text)]  # unreachable by construction; the whole file is still exact
    return pieces


def facts(parsed: ParsedCredit, capture_id: str) -> list[dict]:
    """Long facts with an explicit NULL for every unavailable source metric."""
    return [
        {**{k: v for k, v in row.items() if k != "metrics"},
         "capture_id": capture_id, "source": SOURCE,
         "metric": metric, "unit": unit, "value": row["metrics"][metric]}
        for row in parsed.rows for metric, unit in UNITS.items()
    ]

"""CVM VLMO ingest: monthly insider positions and trades of listed companies (#1457).

Two members of the yearly ``CIA_ABERTA/DOC/VLMO`` ZIP (2018 onward):

    ingest_vlmo_filing    vlmo_cia_aberta_{year}.csv      -> cvm_vlmo_filing
    ingest_vlmo_movement  vlmo_cia_aberta_con_{year}.csv  -> cvm_vlmo_movement

Integrity (AGENTS.md):

* A row whose CNPJ fails the check digits, whose ``Data_Referencia`` or a
  filled date is not a valid ISO date, whose ``Versao`` is not a positive
  integer, or whose filled number does not parse is dropped and counted,
  never coerced. Empty optional cells stay NULL.
* Numbers are kept as ``Decimal`` (the source writes ``44.0000000000``), so
  nothing is rounded through a float.
* No CPF or birth date is stored. The files have no such column; a free-text
  cell (``Motivo_Reapresentacao``, ``Descricao_Movimentacao``) that carries a
  CPF-shaped number is stored as NULL and counted, the row is kept.
* Movements have no row id: the key ends in ``ordinal``, the row's 1-based
  position within its filing in source order, counted before any drop. A
  re-read filing is replaced whole (``replace_scoped_rows``), so a filing that
  shrinks between two reads keeps no stale ordinal.
"""
from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from src.parsers.field_maps import cia_vlmo_filing as _filing
from src.parsers.field_maps import cia_vlmo_movement as _movement
from src.parsers.mapping import assert_map_matches, map_rows
from src.parsers.validation import parse_versao, validate_cnpj
from src.store.pg_client import replace_scoped_rows, upsert_rows

logger = logging.getLogger(__name__)

FIRST_YEAR = 2018

_FILING_KEY_SOURCE = ("CNPJ_Companhia", "Data_Referencia", "Versao")
_NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?$")
# 000.000.000-00, or 11 digits standing alone. Free text only; never a column.
_CPF_RE = re.compile(r"(?<!\d)(\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)")


class _Drops(Counter):
    """Dropped rows by reason, plus withheld free-text cells."""


def _iso_date(value: Optional[str]) -> Tuple[bool, Optional[date]]:
    """(ok, date): empty is (True, None); anything but YYYY-MM-DD is (False, None)."""
    if value is None:
        return True, None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return False, None
    return (True, parsed) if parsed.isoformat() == value else (False, None)


def _number(value: Optional[str]) -> Tuple[bool, Optional[Decimal]]:
    """(ok, Decimal): empty is (True, None); a value that is not a plain number fails."""
    if value is None:
        return True, None
    if not _NUMBER_RE.match(value):
        return False, None
    try:
        return True, Decimal(value)
    except InvalidOperation:  # pragma: no cover - the regex already rules it out
        return False, None


def _withhold_cpf(typed: Dict[str, Any], column: str, drops: _Drops) -> None:
    text = typed.get(column)
    if text and _CPF_RE.search(text):
        typed[column] = None
        drops[f"{column}_withheld_cpf"] += 1


def _key_ok(typed: Dict[str, Any], drops: _Drops) -> bool:
    """Validate the filing key in place; count and refuse a bad one."""
    cnpj = typed.get("cnpj")
    if not cnpj or not validate_cnpj(cnpj):
        drops["invalid_cnpj"] += 1
        return False
    if typed.get("data_referencia") is None:
        drops["invalid_data_referencia"] += 1
        return False
    ok, versao = parse_versao(typed.get("versao"))
    if not ok or versao is None:
        drops["invalid_versao"] += 1
        return False
    typed["versao"] = versao
    return True


def _log(dataset: str, total: int, kept: int, drops: _Drops) -> None:
    if drops:
        logger.warning("%s: %d of %d source rows kept; %s", dataset, kept, total, dict(drops))


# ---------------------------------------------------------------------------
# Filing index
# ---------------------------------------------------------------------------

def parse_vlmo_filings(raw_rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], _Drops]:
    """Map and validate the filing index; one record per (cnpj, data_referencia, versao).

    A key the source repeats keeps its last row (what the upsert would keep)
    and every distinct protocol of the key in ``protocolos_entrega``, in
    source order. ``is_current`` marks the newest versao of each cnpj and
    month in the file.
    """
    assert_map_matches(
        raw_rows, _filing.FIELD_MAP, dataset="cia/vlmo",
        required=("cnpj", "data_referencia", "versao"),
    )
    drops = _Drops()
    by_key: Dict[tuple, Dict[str, Any]] = {}
    protocols: Dict[tuple, List[str]] = defaultdict(list)
    for _row, typed, _residual in map_rows(raw_rows, _filing.FIELD_MAP):
        if not _key_ok(typed, drops):
            continue
        ok, entrega = _iso_date(typed.get("data_entrega"))
        if not ok:
            drops["invalid_data_entrega"] += 1
            continue
        typed["data_entrega"] = entrega
        _withhold_cpf(typed, "motivo_reapresentacao", drops)
        key = tuple(typed[c] for c in _filing.CONFLICT)
        if key in by_key:
            drops["repeated_key_collapsed"] += 1
        by_key[key] = typed
        proto = typed.get("protocolo_entrega")
        if proto and proto not in protocols[key]:
            protocols[key].append(proto)

    newest: Dict[tuple, int] = {}
    for cnpj, ref, versao in by_key:
        newest[(cnpj, ref)] = max(versao, newest.get((cnpj, ref), 0))
    records = []
    for key, typed in by_key.items():
        typed["protocolos_entrega"] = protocols.get(key) or None
        typed["is_current"] = typed["versao"] == newest[key[:2]]
        records.append(typed)
    return records, drops


def ingest_vlmo_filing(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Upsert one year of VLMO filings into cvm_vlmo_filing."""
    records, drops = parse_vlmo_filings(raw_rows)
    _log("cia/vlmo", len(raw_rows), len(records), drops)
    if not records:
        return 0
    return upsert_rows(conn, _filing.TABLE, records, conflict_columns=",".join(_filing.CONFLICT))


# ---------------------------------------------------------------------------
# Consolidated movements
# ---------------------------------------------------------------------------

_MOVEMENT_NUMBERS = ("quantidade", "preco_unitario", "volume")


def parse_vlmo_movements(raw_rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], _Drops]:
    """Map and validate the movements, numbering each row within its filing."""
    assert_map_matches(
        raw_rows, _movement.FIELD_MAP, dataset="cia/vlmo_con",
        required=("cnpj", "data_referencia", "versao"),
    )
    drops = _Drops()
    ordinals: Counter = Counter()
    records: List[Dict[str, Any]] = []
    for row, typed, _residual in map_rows(raw_rows, _movement.FIELD_MAP):
        # Counted on the source cells, before any check, so a dropped row
        # keeps its place and never shifts the rows after it.
        source_key = tuple((row.get(c) or "").strip() for c in _FILING_KEY_SOURCE)
        ordinals[source_key] += 1
        if not _key_ok(typed, drops):
            continue
        ok, moved = _iso_date(typed.get("data_movimentacao"))
        if not ok:
            drops["invalid_data_movimentacao"] += 1
            continue
        typed["data_movimentacao"] = moved
        bad = None
        for col in _MOVEMENT_NUMBERS:
            ok, value = _number(typed.get(col))
            if not ok:
                bad = col
                break
            typed[col] = value
        if bad:
            drops[f"invalid_{bad}"] += 1
            continue
        _withhold_cpf(typed, "descricao_movimentacao", drops)
        typed["ordinal"] = ordinals[source_key]
        records.append(typed)
    return records, drops


def ingest_vlmo_movement(
    conn: Any, raw_rows: List[Dict[str, Any]], stats: Optional[Dict[str, int]] = None,
) -> int:
    """Replace, filing by filing, one year of VLMO movements in cvm_vlmo_movement.

    ``stats["rows_deleted"]`` counts the stored rows the replace removed; the
    slice's audit row reports it.
    """
    records, drops = parse_vlmo_movements(raw_rows)
    _log("cia/vlmo_con", len(raw_rows), len(records), drops)
    if not records:
        return 0
    return replace_scoped_rows(
        conn,
        _movement.TABLE,
        records,
        conflict_columns=",".join(_movement.CONFLICT),
        nulls_distinct=True,
        scope_columns=("cnpj", "data_referencia", "versao"),
        stats=stats,
    )

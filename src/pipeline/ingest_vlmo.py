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
* The files have no CPF or birth-date column. Free-text cells
  (``Motivo_Reapresentacao``, ``Descricao_Movimentacao``) are stored as
  published, a CPF in them included (owner decision 2026-12-18, #1474).
* Movements have no row id: the key ends in ``ordinal``, the row's 1-based
  position within its filing in source order, counted before any drop. A
  clean re-read replaces a filing whole. A rejected row protects every
  stored filing compatible with the valid parts of its key.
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
from src.pipeline.ingest_log import PartialIngestError
from src.store.pg_client import execute_upsert, transaction

logger = logging.getLogger(__name__)

FIRST_YEAR = 2018

_NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?$")
# 000.000.000-00, or 11 digits standing alone. Free text only; never a column.


class _Drops(Counter):
    """Dropped rows by reason, plus withheld free-text cells.

    ``emptied`` holds the valid filing keys whose every source row was dropped,
    ``partial`` those with a kept movement and a possible rejection,
    ``kept`` the filing keys with at least one kept row, and ``years`` the
    reference years of the valid filing keys in the file.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.emptied: set = set()
        self.partial: set = set()
        self.kept: set = set()
        self.years: set = set()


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


class WrongYearError(ValueError):
    """The file carries a reference month outside the slice's year."""


def _check_year(dataset: str, year: Optional[int], years: set) -> None:
    """Refuse, before any write, a file whose reference months are not all in ``year``.

    Every version of a month is in the ZIP of that month's year, so a row of
    another year means the wrong archive was served (or CVM changed the
    layout). Writing it would replace another year's rows and hide stale data
    in the requested year. ``year`` None (direct calls in tests) skips it.
    """
    if year is None:
        return
    other = sorted(y for y in years if y != year)
    if other:
        raise WrongYearError(
            f"{dataset} {year}: the file holds reference months of {other}, "
            f"not only {year}; nothing was written"
        )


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
    # Every mapped column must be in the header: a renamed or missing column
    # would read as NULL on every row and overwrite stored values. A column
    # that is present with an empty cell stays NULL.
    assert_map_matches(
        raw_rows, _filing.FIELD_MAP, dataset="cia/vlmo", required=tuple(_filing.FIELD_MAP),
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


# After the upsert, is_current is set again from what is STORED for each
# company and month the file carries: a version stored by an earlier read that
# this file no longer holds (or now fails validation) still counts, so exactly
# one version of each month is current.
_REFRESH_CURRENT_SQL = """
UPDATE cvm_vlmo_filing AS f
   SET is_current = (f.versao = m.newest)
  FROM (SELECT s.cnpj, s.data_referencia, max(s.versao) AS newest
          FROM cvm_vlmo_filing AS s
          JOIN unnest(%s::text[], %s::date[]) AS k(cnpj, data_referencia)
            ON s.cnpj = k.cnpj AND s.data_referencia = k.data_referencia
         GROUP BY s.cnpj, s.data_referencia) AS m
 WHERE f.cnpj = m.cnpj AND f.data_referencia = m.data_referencia
   AND f.is_current IS DISTINCT FROM (f.versao = m.newest)
"""


def refresh_vlmo_current(cur: Any, records: List[Dict[str, Any]]) -> int:
    """Re-derive is_current from the stored versions of the months in ``records``.

    Runs on ``cur``, inside the caller's transaction.
    """
    pairs = sorted({(r["cnpj"], r["data_referencia"]) for r in records})
    if not pairs:
        return 0
    cur.execute(_REFRESH_CURRENT_SQL, ([p[0] for p in pairs], [p[1] for p in pairs]))
    return cur.rowcount if isinstance(cur.rowcount, int) and cur.rowcount > 0 else 0


def ingest_vlmo_filing(conn: Any, raw_rows: List[Dict[str, Any]], year: Optional[int] = None) -> int:
    """Upsert one year of VLMO filings and settle is_current, in ONE transaction.

    The upsert and the is_current refresh run on one pooled connection between
    one BEGIN and one COMMIT (pg_client.transaction): if the refresh fails, the
    upsert rolls back with it, so no read ever sees the new rows with stale
    flags. A failure raises, and the slice's audit row is 'error'.
    """
    records, drops = parse_vlmo_filings(raw_rows)
    _check_year("cia/vlmo", year, {r["data_referencia"].year for r in records})
    _log("cia/vlmo", len(raw_rows), len(records), drops)
    if not records:
        return 0
    with transaction(conn) as cur:
        # Two concurrent first versions cannot see each other's uncommitted
        # rows. Serialize writers before the first upsert, leaving readers free.
        cur.execute("LOCK TABLE cvm_vlmo_filing IN SHARE ROW EXCLUSIVE MODE")
        n = execute_upsert(cur, _filing.TABLE, records, ",".join(_filing.CONFLICT))
        flipped = refresh_vlmo_current(cur, records)
    if flipped:
        logger.warning("cia/vlmo: is_current reset on %d stored row(s) by versions the file no longer holds",
                       flipped)
    return n


# ---------------------------------------------------------------------------
# Consolidated movements
# ---------------------------------------------------------------------------

_MOVEMENT_NUMBERS = ("quantidade", "preco_unitario", "volume")


def parse_vlmo_movements(raw_rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], _Drops]:
    """Map and validate the movements, numbering each row within its filing."""
    # Every mapped column must be in the header (see parse_vlmo_filings): a
    # missing Quantidade would otherwise replace stored quantities with NULL.
    assert_map_matches(
        raw_rows, _movement.FIELD_MAP, dataset="cia/vlmo_con", required=tuple(_movement.FIELD_MAP),
    )
    drops = _Drops()
    ordinals: Counter = Counter()
    records: List[Dict[str, Any]] = []
    valid_keys: set = set()
    kept_keys: set = set()
    # Group damaged keys by which fields survived validation. At most seven
    # projections are needed, even when many rows have the same defect.
    rejected_keys: Dict[tuple, set] = defaultdict(set)
    for row, typed, _residual in map_rows(raw_rows, _movement.FIELD_MAP):
        # Counted before any check, so a dropped row keeps its place and never
        # shifts the rows after it. The filing key is the one stored (CNPJ
        # digits, parsed date and versao, so "1" and "01" are one filing);
        # a cell that does not parse counts under its source text.
        ok_v, versao = parse_versao(typed.get("versao"))
        ordinal_key = (
            typed.get("cnpj") or "",
            typed.get("data_referencia") or (row.get("Data_Referencia") or "").strip(),
            versao if ok_v and versao is not None else (row.get("Versao") or "").strip(),
        )
        ordinals[ordinal_key] += 1
        if not _key_ok(typed, drops):
            # A malformed key can move the next row to ordinal 1. Use the
            # remaining fields only to rule filings out, never to fill a key.
            cnpj = typed.get("cnpj")
            parts = (
                cnpj if cnpj and validate_cnpj(cnpj) else None,
                typed.get("data_referencia"),
                versao if ok_v else None,
            )
            positions = tuple(i for i, part in enumerate(parts) if part is not None)
            rejected_keys[positions].add(tuple(parts[i] for i in positions))
            continue
        filing_key = (typed["cnpj"], typed["data_referencia"], typed["versao"])
        valid_keys.add(filing_key)
        ok, moved = _iso_date(typed.get("data_movimentacao"))
        if not ok:
            drops["invalid_data_movimentacao"] += 1
            drops.partial.add(filing_key)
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
            drops.partial.add(filing_key)
            continue
        typed["ordinal"] = ordinals[ordinal_key]
        records.append(typed)
        kept_keys.add(filing_key)
    drops.emptied = valid_keys - kept_keys
    drops.partial.intersection_update(kept_keys)
    for positions, signatures in rejected_keys.items():
        # With no usable field, the empty tuple matches the whole slice.
        # Only changed, previously stored filings will actually be held.
        drops.partial.update(
            key for key in kept_keys if tuple(key[i] for i in positions) in signatures
        )
    drops.kept = kept_keys
    drops.years = {k[1].year for k in valid_keys}
    return records, drops


# The filings with stored movements in the file's reference years (every
# version of a month is in that year's file). Bounded by year, on
# idx_cvm_vlmo_movement_ref.
_STORED_FILINGS_SQL = """
SELECT DISTINCT m.cnpj, m.data_referencia, m.versao
  FROM cvm_vlmo_movement AS m
 WHERE m.data_referencia >= make_date(%s, 1, 1)
   AND m.data_referencia <  make_date(%s + 1, 1, 1)
"""


def stored_vlmo_filings(cur: Any, years: set) -> List[tuple]:
    """Read stored keys on the same locked cursor as the replacement."""
    out: set = set()
    for year in sorted(years):
        cur.execute(_STORED_FILINGS_SQL, (year, year))
        out.update(tuple(r) for r in cur.fetchall())
    return sorted(out)


# Ordinals alone cannot detect a movement that changed position or value.
_MOVEMENT_COLUMNS = (*_movement.FIELD_MAP, "ordinal")
_UPSERT_CHUNK = 5000


def _movement_key(row: Dict[str, Any]) -> tuple:
    return row["cnpj"], row["data_referencia"], row["versao"]


def _stored_movements(cur: Any, keys: set) -> List[tuple]:
    columns = ", ".join(f"m.{col}" for col in _MOVEMENT_COLUMNS)
    cur.execute(
        f"SELECT {columns} FROM cvm_vlmo_movement AS m "
        "JOIN unnest(%s::text[], %s::date[], %s::int[]) AS k(cnpj, data_referencia, versao) "
        "USING (cnpj, data_referencia, versao)",
        tuple(list(values) for values in zip(*keys)),
    )
    return cur.fetchall()


def _changed_partial_filings(cur: Any, keys: set, records: List[Dict[str, Any]]) -> set:
    if not keys:
        return set()
    previous: Dict[tuple, set] = defaultdict(set)
    incoming: Dict[tuple, set] = defaultdict(set)
    for row in _stored_movements(cur, keys):
        key = _movement_key(dict(zip(_MOVEMENT_COLUMNS, row)))
        previous[key].add(tuple(row))
    for row in records:
        key = _movement_key(row)
        if key in keys:
            incoming[key].add(tuple(row[c] for c in _MOVEMENT_COLUMNS))
    return {k for k in keys if previous[k] != incoming[k]}


def _prune_movements(cur: Any, lengths: Counter) -> int:
    """Only clean filings have dense ordinals from 1 to their row count."""
    if not lengths:
        return 0
    cur.execute("""
        DELETE FROM cvm_vlmo_movement AS m
         USING unnest(%s::text[], %s::date[], %s::int[], %s::int[])
            AS f(cnpj, data_referencia, versao, n)
         WHERE m.cnpj = f.cnpj AND m.data_referencia = f.data_referencia
           AND m.versao = f.versao AND m.ordinal > f.n
    """, (*[list(column) for column in zip(*lengths)], list(lengths.values())))
    return cur.rowcount


def ingest_vlmo_movement(
    conn: Any, raw_rows: List[Dict[str, Any]], stats: Optional[Dict[str, int]] = None,
    year: Optional[int] = None,
) -> int:
    """Replace, filing by filing, one year of VLMO movements in cvm_vlmo_movement.

    ``stats["rows_deleted"]`` counts the stored rows the replace removed; the
    slice's audit row reports it.
    """
    records, drops = parse_vlmo_movements(raw_rows)
    # Every valid filing key of the file must be in the slice's year; the
    # stale-filing check then looks at that year only, never at a year the
    # rows happen to name.
    _check_year("cia/vlmo_con", year, drops.years)
    _log("cia/vlmo_con", len(raw_rows), len(records), drops)
    # A stored filing that this read leaves without a single kept row is not
    # in ``records``, so the replace below cannot touch it and its stored
    # movements would stay and read as current. Two ways to get there: every
    # row of the filing now fails validation, or the filing has no row at all
    # in this year's movement file (still listed in the filing CSV, or not).
    # They are never deleted on a bad read (a broken file must not erase data);
    # the slice fails instead, after the good filings land, so the stale
    # filing shows as an 'error' audit row until the source or the parser is
    # fixed.
    check_years = {year} if year is not None else drops.years
    # The protection decision and all writes share one transaction. A
    # separate pooled lookup could miss a concurrent first load, even with
    # SELECT FOR UPDATE, since a new filing has no rows to lock yet.
    with transaction(conn) as cur:
        cur.execute("LOCK TABLE cvm_vlmo_movement IN SHARE ROW EXCLUSIVE MODE")
        stored = set(stored_vlmo_filings(cur, check_years))
        missing = stored - drops.kept
        held = _changed_partial_filings(cur, stored & drops.partial, records)
        if held:
            records = [r for r in records if _movement_key(r) not in held]
        lengths = Counter(_movement_key(r) for r in records)
        for key in drops.partial:
            lengths.pop(key, None)
        deleted = _prune_movements(cur, lengths)
        n = 0
        for i in range(0, len(records), _UPSERT_CHUNK):
            n += execute_upsert(cur, _movement.TABLE, records[i:i + _UPSERT_CHUNK], ",".join(_movement.CONFLICT))

    # Only committed rows count. Report the protected filings after commit
    # so unrelated valid filings remain available.
    if stats is not None:
        stats["rows_deleted"] = stats.get("rows_deleted", 0) + deleted
    stale = sorted(missing | held)
    if stale:
        emptied = sum(1 for k in stale if k in drops.emptied)
        shown = ", ".join(f"{c} {d.isoformat()} v{v}" for c, d, v in stale[:5])
        raise PartialIngestError(
            f"cia/vlmo_con: {len(stale)} stored filing(s) protected from replacement "
            f"({len(held)} partial, {emptied} with every row invalid, {len(missing) - emptied} absent from the "
            f"file: {shown}{', ...' if len(stale) > 5 else ''}); their stored movements "
            f"were kept, not deleted, and may be stale. Check the dropped-row counts.",
            rows=n,
        )
    return n

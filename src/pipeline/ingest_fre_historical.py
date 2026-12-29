"""CVM FRE historical ingest: the 25 members of the yearly FRE ZIP that ended
in 2016, 2022 or 2023 (#1512, group A).

    fre_<member> -> cvm_fre_<member>   (see ``cia_fre_historical.MEMBERS``)

Backfill only. The source publishes no such member for the current or the
previous year, so the daily run has no slice for them and ``LAST_YEAR`` bounds
the backfill.

The rules are those of the other FRE members: the parsing, the wrong-year
refusal and the stored-document check of ``ingest_fre_governance``, and the write
step of ``ingest_fre_workforce``. A document with a dropped row never replaces a
stored one. A file with a row whose document key does not parse is refused whole.

One rule is added. A natural row key that is empty, or that two or more rows of
one document share, breaks the key: all of those rows are refused and counted,
never merged. The keys are counted on the source rows, before any other check.
The other rows are written, and the slice ends in an error with the count.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from src.parsers.field_maps.cia_fre_historical import DOC_KEY, MEMBERS, ORDINAL, Member
from src.parsers.streaming import RAGGED_ROW
from src.pipeline import ingest_fre_governance as gov
from src.pipeline.ingest_fre_workforce import load_parsed_member
from src.pipeline.ingest_log import PartialIngestError

_MIDNIGHT = " 00:00:00.000"
_KEY_DROPS = ("empty_row_key", "repeated_row_key")
_SQL_TYPES = {int: "bigint", date: "date", str: "text"}


def _without_midnight(row: Dict[str, Any], headers: Tuple[str, ...]) -> Dict[str, Any]:
    """``row`` with "2010-02-22 00:00:00.000" as "2010-02-22"; any other time stays, and fails."""
    out = dict(row)
    for header in headers:
        value = out.get(header)
        if isinstance(value, str):
            out[header] = value.strip().removesuffix(_MIDNIGHT)
    return out


def parse_historical_member(fm: Member, raw_rows: List[Dict[str, Any]], dataset: str) -> gov.Parsed:
    """``gov.parse_fre_member``, less the rows that break the member's natural key.

    Every member is parsed by position, so the shared parser never merges two rows.
    """
    if fm.DATETIME_HEADERS:
        raw_rows = [_without_midnight(row, fm.DATETIME_HEADERS) for row in raw_rows]
    by_position = SimpleNamespace(
        FIELD_MAP=fm.FIELD_MAP, INTEGERS=fm.INTEGERS, NUMBERS=fm.NUMBERS, DATES=fm.DATES,
        DOCUMENTS=fm.DOCUMENTS, ROW_KEY="ordinal", CONFLICT=DOC_KEY + ORDINAL,
    )
    parsed = gov.parse_fre_member(by_position, raw_rows, dataset)
    if fm.ROW_KEY == ORDINAL:
        return parsed

    keys = _source_keys(fm, raw_rows, dataset)
    seen = Counter(keys)
    empty = {key for key in seen if None in key}
    repeated = {key for key, n in seen.items() if n > 1 and key not in empty}
    for reason, broken in zip(_KEY_DROPS, (empty, repeated)):
        if broken:
            parsed.drops[reason] = sum(seen[key] for key in broken)
            parsed.partial_docs |= {key[:len(DOC_KEY)] for key in broken}

    kept = []
    for record in parsed.records:
        if tuple(record[c] for c in fm.CONFLICT) in empty | repeated:
            continue
        del record["ordinal"]
        kept.append(record)
    parsed.records = kept
    parsed.kept_docs = {tuple(r[c] for c in DOC_KEY) for r in kept}
    return parsed


def _source_keys(fm: Member, raw_rows: List[Dict[str, Any]], dataset: str) -> List[tuple]:
    """The natural key of every source row whose key cells parse.

    Only the key columns are read, and the ragged-line mark is ignored, so a row
    that another check drops still counts: it can never leave its twin looking
    unique. Such a row is in ``drops`` under both reasons.
    """
    columns = set(fm.CONFLICT) | {"data_referencia"}
    key_view = SimpleNamespace(
        FIELD_MAP={c: spec for c, spec in fm.FIELD_MAP.items() if c in columns},
        INTEGERS=tuple(c for c in fm.INTEGERS if c in columns),
        NUMBERS=(), DATES=tuple(c for c in fm.DATES if c in columns), DOCUMENTS=(),
        ROW_KEY="ordinal", CONFLICT=DOC_KEY + ORDINAL,
    )
    rows = [{h: v for h, v in row.items() if h != RAGGED_ROW} for row in raw_rows]
    return [tuple(r[c] for c in fm.CONFLICT)
            for r in gov.parse_fre_member(key_view, rows, dataset).records]


# Within the documents passed (each fully valid in this read), delete the
# stored rows whose row key the read no longer has. NOT IN, so that Postgres
# hashes the keys: NOT EXISTS compares every pair (minutes for one large year).
# No key column can be NULL.
_DELETE_REPLACED_SQL = """
DELETE FROM {table} AS t
 USING (SELECT DISTINCT cnpj_companhia, id_documento, versao
          FROM unnest({arrays}) AS u({columns})) AS s
 WHERE t.cnpj_companhia = s.cnpj_companhia AND t.id_documento = s.id_documento
   AND t.versao = s.versao
   AND ({stored}) NOT IN (SELECT {columns} FROM unnest({arrays}) AS k({columns}))
"""


def delete_replaced_rows(
    cur: Any, table: str, row_key: Tuple[str, ...], records: List[Dict[str, Any]]
) -> int:
    """Delete the stored rows of these documents that ``records`` no longer has.

    ``gov.delete_replaced_rows`` for a row key of several columns or of none
    (one row per document, which the upsert replaces). Runs on ``cur``, inside
    the caller's transaction.
    """
    if not records or not row_key:
        return 0
    columns = DOC_KEY + row_key
    arrays = ", ".join(f"%s::{_SQL_TYPES[type(records[0][c])]}[]" for c in columns)
    values = [[r[c] for r in records] for c in columns]
    cur.execute(
        _DELETE_REPLACED_SQL.format(
            table=table, arrays=arrays, columns=", ".join(columns),
            stored=", ".join(f"t.{c}" for c in columns),
        ),
        values + values,
    )
    return cur.rowcount if isinstance(cur.rowcount, int) and cur.rowcount > 0 else 0


def ingest_fre_historical_member(
    conn: Any,
    doc_type: str,
    raw_rows: List[Dict[str, Any]],
    year: Optional[int] = None,
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Load one year of one FRE historical member; returns the rows written."""
    fm = MEMBERS[doc_type]
    dataset = f"cia/{doc_type}"
    parsed = parse_historical_member(fm, raw_rows, dataset)
    n = load_parsed_member(conn, fm, dataset, parsed, len(raw_rows), year, stats, delete_replaced_rows)
    broken = {reason: parsed.drops[reason] for reason in _KEY_DROPS if parsed.drops[reason]}
    if broken:
        raise PartialIngestError(
            f"{dataset} {year}: {sum(broken.values())} row(s) refused because they break the key "
            f"({', '.join(fm.CONFLICT)}): {broken}; the other rows were written", rows=n,
        )
    return n

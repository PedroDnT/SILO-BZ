"""Shared mapped-ingest helper for declarative field-map pipelines.

Deepens the repeated ``assert_map_matches -> apply_map -> filter/transform ->
upsert_rows`` skeleton shared across ``ingest_fi``, ``ingest_fii``,
``ingest_fidc``, ``ingest_securit``, and ``ingest_cia``.

Each caller passes its own module's ``upsert_rows`` binding (``upsert=``) so
per-module test mocks intercept writes identically to direct ``upsert_rows``
calls.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from src.parsers.mapping import CoerceType, apply_map, assert_map_matches
from src.store.pg_client import upsert_rows

FieldMap = Mapping[str, Tuple[Sequence[str], CoerceType]]
RowTransform = Callable[[Dict[str, Any], Dict[str, Any], Dict[str, Any]], Optional[Dict[str, Any]]]
BatchTransform = Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]
UpsertFn = Callable[..., int]


def ingest_mapped_rows(
    conn: Any,
    raw_rows: Sequence[Dict[str, Any]],
    *,
    field_map: FieldMap,
    table: str,
    conflict: Union[str, Sequence[str]],
    dataset: str,
    required: Sequence[str] = (),
    strict_headers: bool = False,
    reject_empty: bool = False,
    keep_raw: bool = True,
    require_truthy: Sequence[str] = (),
    require_not_none: Sequence[str] = (),
    extra_fields: Optional[Mapping[str, Any]] = None,
    validate: Optional[Callable[[Dict[str, Any]], bool]] = None,
    header_check: Optional[Callable[[Sequence[Dict[str, Any]]], Any]] = None,
    transform: Optional[RowTransform] = None,
    post_process: Optional[BatchTransform] = None,
    on_complete: Optional[Callable[[int, int], None]] = None,
    upsert: Optional[UpsertFn] = None,
) -> int:
    """Assert header compatibility, map/filter/transform rows, and upsert.

    Steps:
      1. ``assert_map_matches(raw_rows, field_map, dataset=dataset, required=required)``,
         or ``header_check(raw_rows)`` in its place when given: for a map that
         also lists columns read from other files, so the header of
         ``raw_rows`` is checked against its own columns only. It must raise
         on drift exactly as ``assert_map_matches`` does. ``strict_headers`` enables
         exact spelling for the default header check. ``reject_empty`` fails an
         empty member before either check.
      2. For each raw row:
         - Run ``validate(row)`` on the raw source cells if given; returning
           ``False`` drops the row before any coercion, so a row that fails
           validation is dropped and counted even when one of its cells would
           make ``coerce`` raise (e.g. an ``int`` that overflows)
         - ``typed, residual = apply_map(row, field_map)``
         - Attach ``extra_fields`` (if any) and ``typed["raw"] = residual`` (when ``keep_raw``)
         - Drop if any column in ``require_truthy`` is falsy or any in ``require_not_none`` is None
         - Run ``transform(typed, residual, row)`` if given; returning ``None`` drops the row
      3. Call ``on_complete(len(raw_rows), len(records))`` if given (e.g. to log drop counts)
      4. If ``records`` is empty, return ``0`` without calling ``upsert``
      5. Run ``post_process(records)`` if given (e.g. sorting, deduplicating, summarizing)
      6. If still empty, return ``0``; otherwise call ``(upsert or upsert_rows)(conn, table, records, conflict_columns=...)``
    """
    if header_check is not None and (raw_rows or not reject_empty):
        header_check(raw_rows)
    else:
        assert_map_matches(
            raw_rows, field_map, dataset=dataset, required=required,
            strict_headers=strict_headers, reject_empty=reject_empty,
        )

    records: List[Dict[str, Any]] = []
    for row in raw_rows:
        if validate is not None and not validate(row):
            continue
        typed, residual = apply_map(row, field_map)
        if extra_fields:
            typed.update(extra_fields)
        if keep_raw:
            typed["raw"] = residual
        if any(not typed.get(col) for col in require_truthy):
            continue
        if any(typed.get(col) is None for col in require_not_none):
            continue
        if transform is not None:
            typed = transform(typed, residual, row)
            if typed is None:
                continue
        records.append(typed)

    if on_complete is not None:
        on_complete(len(raw_rows), len(records))

    if not records:
        return 0

    if post_process is not None:
        records = post_process(records)
        if not records:
            return 0

    conflict_columns = conflict if isinstance(conflict, str) else ",".join(conflict)
    return (upsert or upsert_rows)(
        conn,
        table,
        records,
        conflict_columns=conflict_columns,
    )

"""In-memory ``Store`` implementation for offline ingestor tests.

Implements ``src.store.pg_client.Store`` so ingestors can be tested via
dependency injection (``Ingestor(client=FakeStore(), ...)``) without
monkeypatching module-level ``get_pg_client`` or ``upsert_rows``.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.store.pg_client import _conflict_keys, _strip_raw_duplicates


class FakeStoreCursor:
    """Minimal cursor backing ``FakeStore.cursor()``."""

    def __init__(self, store: "FakeStore") -> None:
        self._store = store
        self.rowcount = 0
        self._result_rows: List[Tuple[Any, ...]] = []

    def execute(self, sql: str, params: Any = None) -> None:
        self._store.executed_queries.append((sql, params))
        if self._store._cursor_results:
            nxt = self._store._cursor_results.pop(0)
            if isinstance(nxt, list):
                self._result_rows = list(nxt)
            else:
                self._result_rows = [nxt]
        else:
            self._result_rows = [(None,)]

    def fetchone(self) -> Optional[Tuple[Any, ...]]:
        if not self._result_rows:
            return None
        return self._result_rows.pop(0)

    def fetchall(self) -> List[Tuple[Any, ...]]:
        rows = list(self._result_rows)
        self._result_rows.clear()
        return rows

    def close(self) -> None:
        pass


class FakeStore:
    """In-memory ``Store`` for testing ingestors without patching globals.

    Applies the same conflict-key last-write-wins deduplication and
    ``_strip_raw_duplicates`` normalization as ``_PgClient`` so tests assert
    on the exact row shape that would land in Postgres.
    """

    def __init__(
        self,
        *,
        cursor_results: Optional[Sequence[Any]] = None,
    ) -> None:
        self.tables: Dict[str, List[Dict[str, Any]]] = {}
        self.calls: List[Tuple[str, List[Dict[str, Any]], Optional[str]]] = []
        self.executed_queries: List[Tuple[str, Any]] = []
        self._cursor_results: List[Any] = list(cursor_results or [])

    @contextmanager
    def cursor(self):
        cur = FakeStoreCursor(self)
        try:
            yield cur
        finally:
            cur.close()

    def reconnect(self) -> None:
        pass

    def upsert_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        conflict_columns: Optional[str] = None,
        *,
        use_copy: bool = False,
    ) -> int:
        if not rows:
            return 0

        incoming = [deepcopy(r) for r in rows]
        _strip_raw_duplicates(incoming)
        keys = _conflict_keys(conflict_columns)

        if keys:
            seen: Dict[tuple, int] = {}
            deduped: List[Dict[str, Any]] = []
            for row in incoming:
                key = tuple(row.get(k) for k in keys)
                if key in seen:
                    deduped[seen[key]] = row
                else:
                    seen[key] = len(deduped)
                    deduped.append(row)
            incoming = deduped

        self.calls.append((table, deepcopy(incoming), conflict_columns))

        existing = self.tables.setdefault(table, [])
        if not keys:
            existing.extend(incoming)
            return len(incoming)

        index = {tuple(r.get(k) for k in keys): idx for idx, r in enumerate(existing)}
        for row in incoming:
            key = tuple(row.get(k) for k in keys)
            if key in index:
                merged = dict(existing[index[key]])
                merged.update(row)
                existing[index[key]] = merged
            else:
                index[key] = len(existing)
                existing.append(row)
        return len(incoming)

    def upsert_sgs_versions(self, rows: List[Dict[str, Any]]) -> int:
        observations = {
            (row["series_code"], row["reference_date"]): row for row in rows
        }
        table = self.tables.setdefault("bacen_sgs", [])
        current = {
            (row["series_code"], row["reference_date"]): row
            for row in table if row["ativo"]
        }
        written = 0
        for key, row in observations.items():
            value = row["value"]
            if value is not None:
                value = Decimal(str(value)).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
            previous = current.get(key)
            if previous is not None:
                if previous["value"] == value:
                    continue
                previous["ativo"] = False
            table.append({**row, "value": value, "ativo": True})
            written += 1
        return written

    def copy_upsert_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        conflict_columns: Optional[str] = None,
    ) -> int:
        return self.upsert_rows(
            table, rows, conflict_columns=conflict_columns, use_copy=True
        )

    def replace_scoped_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        conflict_columns: str,
        *,
        nulls_distinct: bool,
        scope_columns: Sequence[str] = ("cnpj", "period"),
        stats: Optional[Dict[str, int]] = None,
    ) -> int:
        if not rows:
            return 0

        keys = _conflict_keys(conflict_columns)
        missing = [c for c in scope_columns if c not in keys]
        if missing:
            raise ValueError(
                f"scope columns {missing} are not in the conflict key of {table}"
            )
        for r in rows:
            if any(r.get(c) is None for c in scope_columns):
                raise ValueError(
                    f"{table}: a row has no {'/'.join(scope_columns)}; refusing to replace"
                )

        incoming_scopes = {tuple(r.get(c) for c in scope_columns) for r in rows}
        incoming_keys = {tuple(r.get(k) for k in keys) for r in rows}

        existing = self.tables.setdefault(table, [])
        kept: List[Dict[str, Any]] = []
        deleted = 0
        for stored in existing:
            scope = tuple(stored.get(c) for c in scope_columns)
            if scope not in incoming_scopes:
                kept.append(stored)
                continue
            stored_key = tuple(stored.get(k) for k in keys)
            has_null = any(v is None for v in stored_key)
            if stored_key in incoming_keys and not (nulls_distinct and has_null):
                kept.append(stored)
            else:
                deleted += 1
        self.tables[table] = kept
        if stats is not None:
            stats["rows_deleted"] = stats.get("rows_deleted", 0) + deleted

        return self.upsert_rows(table, rows, conflict_columns=conflict_columns)

    def rows(self, table: str) -> List[Dict[str, Any]]:
        return list(self.tables.get(table, []))

    def audit_rows(self) -> List[Dict[str, Any]]:
        return self.rows("cvm_ingest_log")

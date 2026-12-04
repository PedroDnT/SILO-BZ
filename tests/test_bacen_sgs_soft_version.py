"""Tests for in-table soft-versioning of bacen_sgs in BacenIngestor."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import pytest

from src.pipeline.bacen_pipeline import BacenIngestor


class _FakeCursor:
    def __init__(self, store: "_SoftVersionFakeStore") -> None:
        self._store = store
        self._results: List[Tuple[Any, ...]] = []

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self._store.executed.append((sql, list(params) if params is not None else []))
        upper = sql.strip().upper()
        if upper.startswith("SELECT SERIES_CODE, REFERENCE_DATE, VALUE"):
            keys = set()
            for i in range(0, len(params), 2):
                keys.add((int(params[i]), str(params[i + 1])[:10]))
            self._results = [
                (r["series_code"], r["reference_date"], r["value"])
                for r in self._store.rows
                if r["ativo"] and (r["series_code"], r["reference_date"]) in keys
            ]
        elif upper.startswith("UPDATE BACEN_SGS SET ATIVO = FALSE"):
            keys = set()
            for i in range(0, len(params), 2):
                keys.add((int(params[i]), str(params[i + 1])[:10]))
            for r in self._store.rows:
                if r["ativo"] and (r["series_code"], r["reference_date"]) in keys:
                    r["ativo"] = False
        elif upper.startswith("INSERT INTO BACEN_SGS"):
            for i in range(0, len(params), 4):
                self._store.rows.append({
                    "series_code": int(params[i]),
                    "series_name": params[i + 1],
                    "reference_date": str(params[i + 2])[:10],
                    "value": params[i + 3],
                    "ativo": True,
                })

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return list(self._results)


class _SoftVersionFakeStore:
    def __init__(self, initial_rows: Optional[List[Dict[str, Any]]] = None) -> None:
        self.rows: List[Dict[str, Any]] = list(initial_rows or [])
        self.executed: List[Tuple[str, List[Any]]] = []
        self.committed = False

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)

    def commit(self) -> None:
        self.committed = True


class _LegacyFakeStore:
    def __init__(self) -> None:
        self.upserts: List[Tuple[str, List[Dict[str, Any]], Optional[str]]] = []

    def upsert_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        *,
        conflict_columns: Optional[str] = None,
    ) -> int:
        self.upserts.append((table, list(rows), conflict_columns))
        return len(rows)


def test_soft_upsert_inserts_new_rows_as_active() -> None:
    store = _SoftVersionFakeStore()
    ingestor = BacenIngestor(client=store)

    written = ingestor._soft_upsert_sgs([
        {
            "series_code": 433,
            "series_name": "ipca",
            "reference_date": "2026-01-01",
            "value": 0.52,
        }
    ])

    assert written == 1
    assert store.committed is True
    assert len(store.rows) == 1
    assert store.rows[0]["ativo"] is True
    assert store.rows[0]["value"] == 0.52


def test_soft_upsert_skips_unchanged_value_with_zero_churn() -> None:
    store = _SoftVersionFakeStore([
        {
            "series_code": 433,
            "series_name": "ipca",
            "reference_date": "2026-01-01",
            "value": Decimal("0.52"),
            "ativo": True,
        }
    ])
    ingestor = BacenIngestor(client=store)

    written = ingestor._soft_upsert_sgs([
        {
            "series_code": 433,
            "series_name": "ipca",
            "reference_date": "2026-01-01",
            "value": 0.52,
        }
    ])

    assert written == 0
    assert len(store.rows) == 1
    assert store.rows[0]["ativo"] is True
    assert not any(sql.startswith("UPDATE") or sql.startswith("INSERT") for sql, _ in store.executed)


def test_soft_upsert_deactivates_prior_and_inserts_new_on_revision() -> None:
    store = _SoftVersionFakeStore([
        {
            "series_code": 433,
            "series_name": "ipca",
            "reference_date": "2026-01-01",
            "value": Decimal("0.52"),
            "ativo": True,
        }
    ])
    ingestor = BacenIngestor(client=store)

    written = ingestor._soft_upsert_sgs([
        {
            "series_code": 433,
            "series_name": "ipca",
            "reference_date": "2026-01-01",
            "value": 0.55,
        }
    ])

    assert written == 1
    assert len(store.rows) == 2
    assert store.rows[0]["ativo"] is False
    assert store.rows[0]["value"] == Decimal("0.52")
    assert store.rows[1]["ativo"] is True
    assert store.rows[1]["value"] == 0.55


def test_soft_upsert_falls_back_for_legacy_fake_store() -> None:
    store = _LegacyFakeStore()
    ingestor = BacenIngestor(client=store)

    written = ingestor._soft_upsert_sgs([
        {
            "series_code": 433,
            "series_name": "ipca",
            "reference_date": "2026-01-01",
            "value": 0.52,
        }
    ])

    assert written == 1
    assert len(store.upserts) == 1
    assert store.upserts[0][0] == "bacen_sgs"

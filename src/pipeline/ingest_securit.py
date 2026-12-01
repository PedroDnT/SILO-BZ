"""SECURIT ingest module — thin wrapper around declarative field maps.

Handles:
  - securit_mensal  (monthly emissions: cra_mensal, cri_mensal, ots_mensal)
  - securit_serie   (per-series: cra_classe, cri_classe, ots_classe)
  - securit_fluxo   (cash flows: cra_fluxo, cri_fluxo, ots_fluxo)
  - securit_dfin    (financial statements: dfin_cra, dfin_cri)
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Sequence, Tuple

from src.parsers.field_maps import securit_mensal as _mensal
from src.parsers.field_maps import securit_serie as _serie
from src.parsers.field_maps import securit_fluxo as _fluxo
from src.parsers.field_maps import securit_dfin as _dfin
from src.pipeline.mapped_ingest import ingest_mapped_rows
from src.store.pg_client import upsert_rows

logger = logging.getLogger(__name__)

# Maps doc_type suffix -> instrument_type label for _mensal table
_DOC_TO_INSTRUMENT = {
    "cra_classe": "cra_mensal",
    "cri_classe": "cri_mensal",
    "ots_classe": "ots_mensal",
    "cra_fluxo":  "cra_mensal",
    "cri_fluxo":  "cri_mensal",
    "ots_fluxo":  "ots_mensal",
}


def _resolve_instrument_type(doc_type: str) -> str:
    return _DOC_TO_INSTRUMENT.get(doc_type, doc_type.rsplit("_", 1)[0] + "_mensal")


def _number_occurrences(
    pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]],
    group: Sequence[str],
    dataset: str,
) -> List[Dict[str, Any]]:
    """Give every distinct source row its own key: `occurrence` 1..k per group.

    `pairs` is (typed record, source CSV row). `group` is the conflict key
    without `occurrence`. CVM files several different rows for what these
    tables key as one (a series and class, a certificate-month) and no column
    tells them apart. upsert_rows dedupes rows that share a key, last write
    wins, so without a number every row but one was dropped with no error
    (migration 52, issue #349).

    Rows are numbered in the order of their full content, so the same file
    lands on the same keys on every re-ingest. A byte-identical repeat carries
    nothing the first copy does not (CRI 2026: the same ISIN filed two to four
    times) and is kept once, counted in the log.
    """
    buckets: Dict[tuple, Dict[str, Dict[str, Any]]] = {}
    repeats = 0
    for rec, src in pairs:
        key = tuple(rec.get(c) for c in group)
        content = json.dumps(src, sort_keys=True, ensure_ascii=False, default=str)
        bucket = buckets.setdefault(key, {})
        if content in bucket:
            repeats += 1
            continue
        bucket[content] = rec

    records: List[Dict[str, Any]] = []
    for bucket in buckets.values():
        for n, content in enumerate(sorted(bucket), start=1):
            rec = bucket[content]
            rec["occurrence"] = n
            records.append(rec)
    if repeats:
        logger.info("%s: %d byte-identical source rows kept once", dataset, repeats)
    return records


def ingest_securit_mensal(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    instrument_type: str,
    year: int,
) -> int:
    """Parse and upsert SECURIT monthly emissions.

    Args:
        conn            -- _PgClient instance
        raw_rows        -- rows from CVMFetcher
        instrument_type -- cra_mensal | cri_mensal | ots_mensal
        year            -- period year (injected)
    Returns:
        number of rows upserted
    """
    pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []

    def _collect(typed: Dict[str, Any], _residual: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
        pairs.append((typed, row))
        return typed

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_mensal.FIELD_MAP,
        table=_mensal.TABLE,
        conflict=_mensal.CONFLICT,
        dataset="securit/mensal",
        required=("codigo_identificacao", "dt_emissao"),
        extra_fields={"instrument_type": instrument_type, "period_year": year},
        transform=_collect,
        post_process=lambda _records: _number_occurrences(
            pairs, _mensal.GROUP, f"securit/{instrument_type} {year}",
        ),
        upsert=upsert_rows,
    )


def ingest_securit_serie(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    doc_type: str,
    year: int,
) -> int:
    """Parse and upsert SECURIT per-series data (classe CSV).

    Args:
        doc_type -- cra_classe | cri_classe | ots_classe
    Returns:
        number of rows upserted
    """
    instrument_type = _resolve_instrument_type(doc_type)
    pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []

    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
        # Ensure non-null key parts per CONFLICT
        if not typed.get("codigo_identificacao"):
            typed["codigo_identificacao"] = ""
        pairs.append((typed, row))
        return typed

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_serie.FIELD_MAP,
        table=_serie.TABLE,
        conflict=_serie.CONFLICT,
        dataset="securit/serie",
        required=("codigo_identificacao",),
        extra_fields={"instrument_type": instrument_type},
        require_not_none=("data_referencia",),  # date is required in conflict key
        transform=_prepare,
        post_process=lambda _records: _number_occurrences(
            pairs, _serie.GROUP, f"securit/{doc_type} {year}",
        ),
        upsert=upsert_rows,
    )


def ingest_securit_fluxo(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    doc_type: str,
    year: int,
) -> int:
    """Parse and upsert SECURIT per-tranche cash flows (fluxo_caixa CSV).

    Args:
        doc_type -- cra_fluxo | cri_fluxo | ots_fluxo
    Returns:
        number of rows upserted
    """
    instrument_type = _resolve_instrument_type(doc_type)

    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any]:
        if not typed.get("codigo_identificacao"):
            typed["codigo_identificacao"] = ""
        return typed

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_fluxo.FIELD_MAP,
        table=_fluxo.TABLE,
        conflict=_fluxo.CONFLICT,
        dataset="securit/fluxo",
        required=("codigo_identificacao",),
        extra_fields={"instrument_type": instrument_type},
        require_not_none=("data_referencia",),
        transform=_prepare,
        upsert=upsert_rows,
    )


def ingest_securit_dfin(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    instrument_type: str,
    year: int,
) -> int:
    """Parse and upsert SECURIT financial statements.

    Args:
        instrument_type -- dfin_cra | dfin_cri
    Returns:
        number of rows upserted
    """
    pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []

    def _collect(typed: Dict[str, Any], _residual: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
        pairs.append((typed, row))
        return typed

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_dfin.FIELD_MAP,
        table=_dfin.TABLE,
        conflict=_dfin.CONFLICT,
        dataset="securit/dfin",
        required=("codigo_identificacao", "data_referencia"),
        extra_fields={"instrument_type": instrument_type, "period_year": year},
        transform=_collect,
        post_process=lambda _records: _number_occurrences(
            pairs, _dfin.GROUP, f"securit/{instrument_type} {year}",
        ),
        upsert=upsert_rows,
    )

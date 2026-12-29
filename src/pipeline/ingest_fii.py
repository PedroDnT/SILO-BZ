"""FII ingest module — thin wrapper around declarative field maps.

Handles three subtypes that all target cvm_fii_mensal (discriminated by
doc_subtype), the periodic reports (cvm_fii_periodic), and the INF_TRIMESTRAL
property register (cvm_fii_imovel, its own grain). ``ingest_fii_locacao`` is an
explicit rehearsal of two more quarterly members and is on no schedule (#1525).

cvm_fii_mensal and cvm_fii_periodic keep EVERY CVM version of a filing
(migration 43): ``Versao`` is in both conflict keys, so a restatement lands as a
new row instead of overwriting the original. Readers that want one row per
filing go through vw_fii_mensal_latest / vw_fii_periodic_latest.

Each public function is called by CVMIngestor and returns the number of rows
upserted.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from src.parsers.mapping import row_hash
from src.parsers.validation import parse_versao
from src.parsers.field_maps import fii_geral as _geral
from src.parsers.field_maps import fii_ativo_passivo as _ap
from src.parsers.field_maps import fii_complemento as _comp
from src.parsers.field_maps import fii_periodic as _periodic
from src.parsers.field_maps import fii_trimestral_geral as _tri_geral
from src.parsers.field_maps import fii_trimestral_complemento as _tri_comp
from src.parsers.field_maps import fii_imovel as _imovel
from src.pipeline.mapped_ingest import ingest_mapped_rows
from src.store.pg_client import upsert_rows

logger = logging.getLogger(__name__)


def _apply_versao(typed: Dict[str, Any]) -> bool:
    """Replace typed["versao"] (the source text) with a validated int in place.

    Returns False when the row must be dropped: CVM's ``Versao`` is present but
    is not an integer >= 1. An absent/empty version stays NULL — the unique keys
    are NULLS NOT DISTINCT, so such a row keys exactly as it did before versions
    were kept (migration 43). See src/parsers/validation.parse_versao.
    """
    ok, versao = parse_versao(typed.get("versao"))
    typed["versao"] = versao
    return ok


# Map doc_type string -> (subtype label, field_map module)
_SUBTYPE_MAP = {
    "mensal_geral":         (_geral.DOC_SUBTYPE,    _geral.FIELD_MAP),
    "mensal_ativo_passivo": (_ap.DOC_SUBTYPE,       _ap.FIELD_MAP),
    "mensal_complemento":   (_comp.DOC_SUBTYPE,     _comp.FIELD_MAP),
}


def ingest_fii_mensal(conn: Any, raw_rows: List[Dict[str, Any]], doc_type: str) -> int:
    """Parse and upsert FII monthly rows for a given doc_type/subtype.

    Args:
        conn      -- _PgClient instance
        raw_rows  -- rows from CVMFetcher (list of dicts from CSV)
        doc_type  -- one of: mensal_geral | mensal_ativo_passivo | mensal_complemento
    Returns:
        number of rows upserted
    """
    if doc_type not in _SUBTYPE_MAP:
        logger.error("ingest_fii_mensal: unknown doc_type %r", doc_type)
        return 0

    subtype, field_map = _SUBTYPE_MAP[doc_type]
    bad_versao = 0

    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any] | None:
        nonlocal bad_versao
        # Versao is part of the key (migration 43): every CVM version of a
        # filing is its own row. A malformed one is dropped and counted.
        if not _apply_versao(typed):
            bad_versao += 1
            return None
        return typed

    def _log_drops(_total: int, _kept: int) -> None:
        if bad_versao:
            logger.warning(
                "fii/%s: dropped %d row(s) with a malformed Versao (not an integer >= 1)",
                doc_type, bad_versao,
            )

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=field_map,
        table=_geral.TABLE,  # same table for all three subtypes
        conflict=_geral.CONFLICT,
        dataset=f"fii/{doc_type}",
        required=("cnpj",),
        extra_fields={"doc_subtype": subtype},
        require_truthy=("cnpj",),
        transform=_prepare,
        on_complete=_log_drops,
        upsert=upsert_rows,
    )


# doc_type -> field map for the periodic reports. Each INF_TRIMESTRAL member is
# a different table in the source archive with its own header, so each gets its
# own map; `anual` and `dfin` still share the generic minimal map.
_PERIODIC_MAP = {
    "trimestral_geral":       _tri_geral.FIELD_MAP,
    "trimestral_complemento": _tri_comp.FIELD_MAP,
}


def ingest_fii_periodic(conn: Any, raw_rows: List[Dict[str, Any]], doc_type: str, year: int) -> int:
    """Parse and upsert FII periodic report rows.

    Args:
        conn      -- _PgClient instance
        raw_rows  -- rows from CVMFetcher
        doc_type  -- trimestral_geral | trimestral_complemento | anual | dfin
        year      -- period year (injected, not from CSV)
    Returns:
        number of rows upserted
    """
    field_map = _PERIODIC_MAP.get(doc_type, _periodic.FIELD_MAP)
    bad_versao = 0

    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any] | None:
        nonlocal bad_versao
        if not typed.get("cnpj"):
            typed["cnpj"] = None  # allow NULL per table constraint
        # Versao is part of the key (migration 43); malformed -> drop + count.
        if not _apply_versao(typed):
            bad_versao += 1
            return None
        return typed

    def _log_drops(_total: int, _kept: int) -> None:
        if bad_versao:
            logger.warning(
                "fii/%s %d: dropped %d row(s) with a malformed Versao (not an integer >= 1)",
                doc_type, year, bad_versao,
            )

    # Every member carries the key (anual and dfin too, back to 2016); a header
    # that no longer does is drift and must fail loudly rather than upsert a
    # table full of NULLs.
    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=field_map,
        table=_periodic.TABLE,
        conflict=_periodic.CONFLICT,
        dataset=f"fii/{doc_type}",
        required=("cnpj", "data_referencia"),
        extra_fields={"doc_type": doc_type, "period_year": year},
        transform=_prepare,
        on_complete=_log_drops,
        upsert=upsert_rows,
    )


def ingest_fii_imovel(conn: Any, raw_rows: List[Dict[str, Any]], year: int) -> int:
    """Parse and upsert the FII property register (INF_TRIMESTRAL _imovel_ member).

    Separate from ingest_fii_periodic because the grain differs: many properties
    per fund per quarter, so it targets cvm_fii_imovel keyed
    (cnpj, data_referencia, row_hash).

    Rows missing cnpj or data_referencia are dropped and counted — the key
    cannot be guessed.

    Args:
        conn      -- _PgClient instance
        raw_rows  -- rows from CVMFetcher
        year      -- archive year (injected, not from CSV)
    Returns:
        number of rows upserted
    """
    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
        typed["row_hash"] = row_hash(row)
        return typed

    def _log_drops(total: int, kept: int) -> None:
        dropped = total - kept
        if dropped:
            logger.warning(
                "fii/trimestral_imovel %d: dropped %d row(s) with no cnpj/data_referencia",
                year, dropped,
            )

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_imovel.FIELD_MAP,
        table=_imovel.TABLE,
        conflict=_imovel.CONFLICT,
        dataset="fii/trimestral_imovel",
        required=("cnpj", "data_referencia"),
        extra_fields={"period_year": year},
        require_truthy=("cnpj", "data_referencia"),
        transform=_prepare,
        on_complete=_log_drops,
        upsert=upsert_rows,
    )


def ingest_fii_locacao(conn: Any, archive: bytes, year: int, receipt: Dict[str, Any],
                       source_url: str) -> int:
    """Store the tenant-sector and contract members of one reviewed yearly ZIP (#1525).

    The receipt is the audit output a person reviewed. Everything it states is
    recomputed from the bytes before any write. Reads no other member and
    leaves cvm_fii_imovel and the periodic tables alone.
    """
    from hashlib import sha256
    from io import BytesIO
    from zipfile import ZipFile

    from src.parsers.fii_locacao import evidence, read
    from src.store.fii_locacao import store_release

    with ZipFile(BytesIO(archive)) as zf:
        parsed = read(zf, year)
    digest = sha256(archive).hexdigest()
    if any(receipt.get(key) != value for key, value in evidence(parsed, digest).items()):
        raise ValueError("FII rental archive does not match the reviewed receipt")
    return store_release(conn, parsed, digest, source_url, receipt.get("previous_id", 0))

"""CVM FRE workforce ingest: the eleven 2023+ diversity and headcount members
of the yearly FRE ZIP (#1512, group B).

    fre_<member> -> cvm_fre_<member>   (see ``MEMBERS``)

The rules are those of the FRE governance members, and the parsing, the
wrong-year refusal, the stored-document check and the document-scoped delete
are theirs (``ingest_fre_governance``). Every member here is keyed on
``ordinal`` and holds counts only, so there is no document splitting and no
native-section recovery. One rule is added: a row with a negative count is
dropped and counted.
"""
from __future__ import annotations

import logging
from types import ModuleType
from typing import Any, Callable, Dict, List, Optional

from src.parsers.field_maps import cia_fre_administrador_declaracao_genero as _adm_genero
from src.parsers.field_maps import cia_fre_administrador_declaracao_raca as _adm_raca
from src.parsers.field_maps import cia_fre_administrador_pcd as _adm_pcd
from src.parsers.field_maps import cia_fre_empregado_local_declaracao_genero as _local_genero
from src.parsers.field_maps import cia_fre_empregado_local_declaracao_raca as _local_raca
from src.parsers.field_maps import cia_fre_empregado_local_faixa_etaria as _local_idade
from src.parsers.field_maps import cia_fre_empregado_pcd as _emp_pcd
from src.parsers.field_maps import cia_fre_empregado_posicao_declaracao_genero as _pos_genero
from src.parsers.field_maps import cia_fre_empregado_posicao_declaracao_raca as _pos_raca
from src.parsers.field_maps import cia_fre_empregado_posicao_faixa_etaria as _pos_idade
from src.parsers.field_maps import cia_fre_empregado_posicao_local as _pos_local
from src.pipeline import ingest_fre_governance as gov
from src.pipeline.ingest_log import PartialIngestError
from src.store.pg_client import execute_upsert, transaction

logger = logging.getLogger(__name__)

# doc_type (cvm_config key) -> field map module. Order is the task order.
MEMBERS: Dict[str, ModuleType] = {
    "fre_administrador_declaracao_genero": _adm_genero,
    "fre_administrador_declaracao_raca": _adm_raca,
    "fre_administrador_pcd": _adm_pcd,
    "fre_empregado_local_declaracao_genero": _local_genero,
    "fre_empregado_local_declaracao_raca": _local_raca,
    "fre_empregado_local_faixa_etaria": _local_idade,
    "fre_empregado_posicao_declaracao_genero": _pos_genero,
    "fre_empregado_posicao_declaracao_raca": _pos_raca,
    "fre_empregado_posicao_faixa_etaria": _pos_idade,
    "fre_empregado_posicao_local": _pos_local,
    "fre_empregado_pcd": _emp_pcd,
}

_UPSERT_CHUNK = 5000


def _doc(record: Dict[str, Any]) -> tuple:
    return tuple(record[c] for c in gov.DOC_KEY)


def parse_workforce_member(fm: ModuleType, raw_rows: List[Dict[str, Any]], dataset: str) -> gov.Parsed:
    """``gov.parse_fre_member``, less the rows with a count below zero."""
    parsed = gov.parse_fre_member(fm, raw_rows, dataset)
    negative = [r for r in parsed.records
                if any(r[c] is not None and r[c] < 0 for c in fm.NUMBERS)]
    if negative:
        parsed.drops["negative_count"] += len(negative)
        parsed.partial_docs.update(_doc(r) for r in negative)
        parsed.records = [r for r in parsed.records if r not in negative]
        parsed.kept_docs = {_doc(r) for r in parsed.records}
    return parsed


def ingest_fre_workforce_member(
    conn: Any,
    doc_type: str,
    raw_rows: List[Dict[str, Any]],
    year: Optional[int] = None,
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Load one year of one FRE workforce member; returns the rows written."""
    fm = MEMBERS[doc_type]
    dataset = f"cia/{doc_type}"
    parsed = parse_workforce_member(fm, raw_rows, dataset)
    return load_parsed_member(conn, fm, dataset, parsed, len(raw_rows), year, stats)


def load_parsed_member(
    conn: Any,
    fm: Any,
    dataset: str,
    parsed: gov.Parsed,
    source_rows: int,
    year: Optional[int],
    stats: Optional[Dict[str, int]],
    delete_rows: Optional[Callable[[Any, str, Any, List[Dict[str, Any]]], int]] = None,
) -> int:
    """Check and write one parsed file; returns the rows written. The historical
    members (``ingest_fre_historical``) use it too, with their own ``delete_rows``.

    Fully valid documents replace their stored rows, a stored document with a
    dropped row is kept as stored, and a stored document that this read neither
    carries nor supersedes is kept and fails the slice.
    ``stats["rows_deleted"]`` counts the rows that the replaced documents lost.
    """
    gov._check_year(dataset, year, parsed.years)
    if parsed.unattributed:
        raise gov.UnattributedRowError(
            f"{dataset} {year}: {parsed.unattributed} row(s) with a document key that does not "
            f"parse ({dict(parsed.drops)}); their documents' ordinals cannot be trusted, so "
            f"nothing was written"
        )
    if parsed.drops:
        logger.warning("%s: %d of %d source rows kept; %s",
                       dataset, len(parsed.records), source_rows, dict(parsed.drops))
    if source_rows and not parsed.records:
        raise PartialIngestError(
            f"{dataset}: {source_rows} published rows, none valid "
            f"({dict(parsed.drops)}); nothing was written", rows=0,
        )

    check_years = {year} if year is not None else parsed.years
    stored = gov.stored_fre_documents(conn, fm.TABLE, check_years)
    stale = gov.stale_documents(stored, parsed.kept_docs, parsed.refs)
    held = parsed.partial_docs & {s[:3] for s in stored}
    records = [r for r in parsed.records if _doc(r) not in held]
    if held:
        logger.warning("%s: %d stored document(s) with a dropped row in this read kept as "
                       "stored, not rewritten", dataset, len(held))

    n = 0
    if records:
        clean = [r for r in records if _doc(r) not in parsed.partial_docs]
        conflict = ",".join(fm.CONFLICT)
        with transaction(conn) as cur:
            deleted = (delete_rows or gov.delete_replaced_rows)(
                cur, fm.TABLE, fm.ROW_KEY, clean)
            for i in range(0, len(records), _UPSERT_CHUNK):
                n += execute_upsert(cur, fm.TABLE, records[i:i + _UPSERT_CHUNK], conflict)
        if stats is not None:
            stats["rows_deleted"] = stats.get("rows_deleted", 0) + deleted

    if stale:
        shown = ", ".join(f"{c} doc {d} v{v}" for c, d, v in stale[:5])
        raise PartialIngestError(
            f"{dataset}: {len(stale)} stored document(s) have no valid row in this read and "
            f"no newer version ({shown}{', ...' if len(stale) > 5 else ''}); their stored rows "
            f"were kept, not deleted, and may be stale. Check the dropped-row counts.", rows=n,
        )
    return n

"""ITR / DFP parecer ingest: auditor's report and statements (#1512).

    dfp_parecer, itr_parecer -> cia_parecer

The rules are those of the FRE members (``ingest_fre_governance``), with the
document ``(cnpj_cia, doc_type, dt_refer, versao)``:

* Every mapped column must be in the header, or the slice raises before any
  write. An empty cell stays NULL; the texts are stored as published.
* A row whose document key does not parse refuses the whole read: it would
  shift the ordinals of its document.
* A ragged row, or a NUM_ITEM that is not a positive integer, is dropped and
  counted.
* The file must hold only the requested year's reference dates.
* Writes run in one transaction. A fully valid document replaces its stored
  rows. A stored document with a dropped row is kept as stored. A document
  that the read does not carry is never touched.
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import Any, Dict, List, Optional, Set

from src.parsers.field_maps import cia_parecer as _parecer
from src.parsers.mapping import assert_map_matches, map_rows
from src.parsers.streaming import RAGGED_ROW
from src.parsers.validation import parse_versao, validate_cnpj
from src.pipeline.ingest_fre_governance import (
    UnattributedRowError,
    WrongYearError,
    _iso_date,
    _positive_int,
)
from src.pipeline.ingest_log import PartialIngestError
from src.store.pg_client import execute_upsert, transaction

logger = logging.getLogger(__name__)

# First year whose yearly ZIP exists (checked 2026-12-27: there is no ITR 2010).
FIRST_YEAR = {"dfp": 2010, "itr": 2011}

# A row carries up to 8,000 characters of text.
_UPSERT_CHUNK = 1000

_STORED_DOCS_SQL = """
SELECT DISTINCT cnpj_cia, dt_refer, versao
  FROM cia_parecer
 WHERE doc_type = %s
   AND dt_refer >= make_date(%s, 1, 1) AND dt_refer < make_date(%s + 1, 1, 1)
"""

# The ordinals of a fully valid document are 1..n, so a stored row past n is
# one the source no longer has.
_DELETE_TAIL_SQL = """
DELETE FROM cia_parecer AS t
 USING unnest(%s::text[], %s::date[], %s::int[], %s::int[]) AS s(c, d, v, n)
 WHERE t.doc_type = %s AND t.cnpj_cia = s.c AND t.dt_refer = s.d
   AND t.versao = s.v AND t.ordinal > s.n
"""


def parse_parecer(raw_rows: List[Dict[str, Any]], doc_type: str, year: int):
    """(records, drops, partial documents) of one parecer member.

    Raises before returning if a document key does not parse or a reference
    date is outside ``year``. A document is ``(cnpj_cia, dt_refer, versao)``.
    """
    dataset = f"cia/{doc_type}_parecer"
    assert_map_matches(raw_rows, _parecer.FIELD_MAP, dataset=dataset,
                       required=tuple(_parecer.FIELD_MAP))
    records: List[Dict[str, Any]] = []
    drops: Counter = Counter()
    ordinals: Counter = Counter()
    partial: Set[tuple] = set()
    years: Set[int] = set()
    unattributed: Counter = Counter()
    for row, typed, _residual in map_rows(raw_rows, _parecer.FIELD_MAP):
        cnpj = typed.get("cnpj_cia")
        ok_d, ref = _iso_date(typed.get("dt_refer"))
        ok_v, versao = parse_versao(typed.get("versao"))
        if not cnpj or not validate_cnpj(cnpj):
            unattributed["invalid_cnpj_cia"] += 1
            continue
        if not ok_d or ref is None:
            unattributed["invalid_dt_refer"] += 1
            continue
        if not ok_v or versao is None:
            unattributed["invalid_versao"] += 1
            continue
        doc = (cnpj, ref, versao)
        years.add(ref.year)
        ordinals[doc] += 1
        ok_n, num_item = _positive_int(typed.get("num_item"))
        if row.get(RAGGED_ROW) or not ok_n:
            drops["ragged_row" if row.get(RAGGED_ROW) else "invalid_num_item"] += 1
            partial.add(doc)
            continue
        records.append({
            "cnpj_cia": cnpj, "doc_type": doc_type, "dt_refer": ref, "versao": versao,
            "ordinal": ordinals[doc], "denom_cia": typed.get("denom_cia"),
            "tp_relat": typed.get("tp_relat"),
            "tp_parecer_decl": typed.get("tp_parecer_decl"),
            "num_item": num_item, "txt_parecer_decl": typed.get("txt_parecer_decl"),
        })
    if unattributed:
        raise UnattributedRowError(
            f"{dataset} {year}: {sum(unattributed.values())} row(s) with a document key that "
            f"does not parse ({dict(unattributed)}); nothing was written"
        )
    other = sorted(y for y in years if y != year)
    if other:
        raise WrongYearError(
            f"{dataset} {year}: the file holds reference dates of {other}, "
            f"not only {year}; nothing was written"
        )
    return records, drops, partial


def ingest_cia_parecer(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    doc_type: str,
    year: int,
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Load one year of the ITR or DFP parecer member; returns the rows written.

    ``stats["rows_deleted"]`` counts the stored rows that fully valid
    documents no longer hold.
    """
    if doc_type not in FIRST_YEAR:
        raise ValueError(f"cia_parecer: doc_type must be itr or dfp, not {doc_type!r}")
    dataset = f"cia/{doc_type}_parecer"
    records, drops, partial = parse_parecer(raw_rows, doc_type, year)
    if drops:
        logger.warning("%s: %d of %d source rows kept; %s",
                       dataset, len(records), len(raw_rows), dict(drops))
    if raw_rows and not records:
        raise PartialIngestError(
            f"{dataset}: {len(raw_rows)} published rows, none valid ({dict(drops)}); "
            f"nothing was written", rows=0,
        )
    if not records:
        return 0

    def doc(r: Dict[str, Any]) -> tuple:
        return r["cnpj_cia"], r["dt_refer"], r["versao"]

    if partial:
        with conn.cursor() as cur:
            cur.execute(_STORED_DOCS_SQL, (doc_type, year, year))
            held = partial & {tuple(r) for r in cur.fetchall()}
        if held:
            records = [r for r in records if doc(r) not in held]
            logger.warning("%s: %d stored document(s) with a dropped row in this read "
                           "kept as stored, not rewritten", dataset, len(held))
    last: Dict[tuple, int] = {}
    for r in records:
        if doc(r) not in partial:
            last[doc(r)] = max(r["ordinal"], last.get(doc(r), 0))

    n = 0
    deleted = 0
    if records:
        with transaction(conn) as cur:
            if last:
                cnpjs, refs, versoes = (list(c) for c in zip(*last))
                cur.execute(_DELETE_TAIL_SQL,
                            (cnpjs, refs, versoes, list(last.values()), doc_type))
                deleted = max(cur.rowcount or 0, 0)
            conflict = ",".join(_parecer.CONFLICT)
            for i in range(0, len(records), _UPSERT_CHUNK):
                n += execute_upsert(cur, _parecer.TABLE, records[i:i + _UPSERT_CHUNK], conflict)
    if stats is not None:
        stats["rows_deleted"] = stats.get("rows_deleted", 0) + deleted
    return n

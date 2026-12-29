"""CVM FRE governance ingest: members of the yearly FRE ZIP (#1458, #1471-#1473).

    fre_posicao_acionaria                     -> cvm_fre_posicao_acionaria
    fre_remuneracao_total_orgao               -> cvm_fre_remuneracao_orgao
    fre_transacao_parte_relacionada           -> cvm_fre_transacao_parte_relacionada
    fre_administrador_membro_conselho_fiscal  -> cvm_fre_administrador
    fre_membro_comite                         -> cvm_fre_membro_comite
    fre_remuneracao_maxima_minima_media       -> cvm_fre_remuneracao_maxima_minima_media
    fre_remuneracao_variavel                  -> cvm_fre_remuneracao_variavel
    fre_remuneracao_acao                      -> cvm_fre_remuneracao_acao
    fre_acao_entregue                         -> cvm_fre_acao_entregue
    fre_relacao_familiar                      -> cvm_fre_relacao_familiar
    fre_relacao_subordinacao                  -> cvm_fre_relacao_subordinacao
    fre_participacao_sociedade                -> cvm_fre_participacao_sociedade
    fre_posicao_acionaria_classe_acao         -> cvm_fre_posicao_acionaria_classe_acao
    fre_capital_social_classe_acao            -> cvm_fre_capital_social_classe_acao
    fre_capital_social_titulo_conversivel     -> cvm_fre_capital_social_titulo_conversivel
    fre_distribuicao_capital_classe_acao      -> cvm_fre_distribuicao_capital_classe_acao
    fre_titulo_exterior                       -> cvm_fre_titulo_exterior
    fre_mercado_estrangeiro                   -> cvm_fre_mercado_estrangeiro
    fre_titular_valor_mobiliario              -> cvm_fre_titular_valor_mobiliario
    fre_documento (the filing index)          -> cvm_fre_documento
    fre_auditor                               -> cvm_fre_auditor
    fre_responsavel                           -> cvm_fre_responsavel

To add a member: a field map module, a line in ``MEMBERS``, the config in
``cvm_config``, the slice in ``conditional.py``, the table in ``_ALL_TABLES``,
a migration and ``schema.sql``. A member that starts after 2010 sets
``FIRST_YEAR`` in its field map.

Every table is keyed on the document, ``(cnpj_companhia, id_documento,
versao)``, plus a row key: ``id_acionista`` for the shareholders,
``id_sociedade`` for the stakes in other companies, ``id_auditor`` for the
auditors, and for the other members, which have no row id, ``ordinal``, the
row's 1-based position within its document in source order, counted over every
source row before any drop. The filing index has one row per document, so the
document is its whole key.

Integrity (AGENTS.md):

* Every mapped column must be in the header, or the slice raises before any
  write. A present column with an empty cell stays NULL.
* Numbers and dates are read verbatim and parsed strictly: a placeholder
  ("-", "N/A", "NULL", "NÃO INFORMADO") fails the row, which is dropped and
  counted, never NULLed. Numbers stay ``Decimal``.
* A row with more or fewer fields than the header (the fetcher's
  ``RAGGED_ROW``) is dropped and counted: its cells are shifted.
* CPF is stored (owner decision, 2026-12-18, #1470); birth date is not: the
  Data_Nascimento column of directors and committee members is not mapped. A
  document cell is split by person type. A ``PJ`` cell is stored in its
  ``cnpj_*`` column only when it holds exactly 14 digits with valid check
  digits (never padded: padding an 11-digit CPF would make a CNPJ); a column
  that holds only CNPJs is read the same way. A ``PF`` cell, and a column that
  holds only CPFs, is stored in its ``cpf*`` column only when, with ``.``,
  ``-`` and spaces stripped, it is exactly 11 digits with valid check digits.
  Anything else is NULL and counted; the row stays. Free text is stored as
  published.
* The file must hold only the requested year's reference dates, else nothing
  is written.
* Writes run in ONE transaction (pg_client.transaction). A document whose
  every row is valid replaces its stored rows (rows it no longer has are
  deleted). A document with any dropped row never deletes: shareholders and
  stakes are upserted by their stable id, and in the ordinal members a stored
  partial document is left as stored (a position is no identity), while one
  with nothing stored is written.
* A row whose document key does not parse belongs to no known document, so
  no document of that read is pruned; in the ordinal members it would
  also shift the ordinals of its document, so the read is refused before any
  write.
* The archive keeps the newest version of each form, and each version has its
  own ``id_documento`` (``versao`` counts per company and reference date). A
  stored document that this read neither carries (all-invalid rows count as
  absent) nor supersedes with a higher ``versao`` for the same company and
  ``data_referencia`` is kept, not deleted, and the slice fails (audit
  'error').
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from types import ModuleType
from typing import Any, Dict, List, Optional, Set, Tuple

from src.parsers.field_maps import cia_fre_acao_entregue as _acao_entregue
from src.parsers.field_maps import cia_fre_administrador as _administrador
from src.parsers.field_maps import cia_fre_auditor as _auditor
from src.parsers.field_maps import cia_fre_capital_social_classe_acao as _capital_classe
from src.parsers.field_maps import cia_fre_capital_social_titulo_conversivel as _conversivel
from src.parsers.field_maps import cia_fre_distribuicao_capital_classe_acao as _distribuicao_classe
from src.parsers.field_maps import cia_fre_documento as _documento
from src.parsers.field_maps import cia_fre_membro_comite as _comite
from src.parsers.field_maps import cia_fre_mercado_estrangeiro as _mercado_estrangeiro
from src.parsers.field_maps import cia_fre_participacao_sociedade as _participacao
from src.parsers.field_maps import cia_fre_posicao_acionaria as _posicao
from src.parsers.field_maps import cia_fre_posicao_acionaria_classe_acao as _posicao_classe
from src.parsers.field_maps import cia_fre_relacao_familiar as _familiar
from src.parsers.field_maps import cia_fre_relacao_subordinacao as _subordinacao
from src.parsers.field_maps import cia_fre_remuneracao_acao as _remuneracao_acao
from src.parsers.field_maps import cia_fre_remuneracao_maxima_minima_media as _remuneracao_faixa
from src.parsers.field_maps import cia_fre_remuneracao_total_orgao as _remuneracao
from src.parsers.field_maps import cia_fre_remuneracao_variavel as _remuneracao_variavel
from src.parsers.field_maps import cia_fre_responsavel as _responsavel
from src.parsers.field_maps import cia_fre_titular_valor_mobiliario as _titular
from src.parsers.field_maps import cia_fre_titulo_exterior as _titulo_exterior
from src.parsers.field_maps import cia_fre_transacao_parte_relacionada as _transacao
from src.parsers.mapping import assert_map_matches, map_rows
from src.parsers.streaming import RAGGED_ROW
from src.parsers.validation import parse_versao, validate_cnpj, validate_cpf
from src.pipeline.ingest_log import PartialIngestError
from src.store.pg_client import execute_upsert, transaction

logger = logging.getLogger(__name__)

FIRST_YEAR = 2010

# doc_type (cvm_config key) -> field map module. Order is the task order.
MEMBERS: Dict[str, ModuleType] = {
    "fre_posicao_acionaria": _posicao,
    "fre_remuneracao_total_orgao": _remuneracao,
    "fre_transacao_parte_relacionada": _transacao,
    "fre_administrador_membro_conselho_fiscal": _administrador,
    "fre_membro_comite": _comite,
    "fre_remuneracao_maxima_minima_media": _remuneracao_faixa,
    "fre_remuneracao_variavel": _remuneracao_variavel,
    "fre_remuneracao_acao": _remuneracao_acao,
    "fre_acao_entregue": _acao_entregue,
    "fre_relacao_familiar": _familiar,
    "fre_relacao_subordinacao": _subordinacao,
    "fre_participacao_sociedade": _participacao,
    "fre_posicao_acionaria_classe_acao": _posicao_classe,
    "fre_capital_social_classe_acao": _capital_classe,
    "fre_capital_social_titulo_conversivel": _conversivel,
    "fre_distribuicao_capital_classe_acao": _distribuicao_classe,
    "fre_titulo_exterior": _titulo_exterior,
    "fre_mercado_estrangeiro": _mercado_estrangeiro,
    "fre_titular_valor_mobiliario": _titular,
    "fre_documento": _documento,
    "fre_auditor": _auditor,
    "fre_responsavel": _responsavel,
}


def first_year(doc_type: str) -> int:
    """The first year whose FRE ZIP has this member."""
    return getattr(MEMBERS[doc_type], "FIRST_YEAR", FIRST_YEAR)


DOC_KEY = ("cnpj_companhia", "id_documento", "versao")

_NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?$")
_POSITIVE_INT_RE = re.compile(r"^[1-9]\d*$")
# A CPF cell may carry CPF punctuation and nothing else besides its digits
# ("/" is CNPJ punctuation: no valid CPF in 2012, 2020 or 2025 carries one).
_CPF_CHARS_RE = re.compile(r"^[\d.\-\s]+$")
_UPSERT_CHUNK = 5000


class WrongYearError(ValueError):
    """The file carries reference dates outside the slice's year."""


class MissingFreDocuments(PartialIngestError):
    """An otherwise valid, committed CSV is missing whole stored editions."""

    def __init__(self, message, *, rows, missing):
        super().__init__(message, rows=rows)
        self.missing = missing


class UnattributedRowError(ValueError):
    """A row of an ordinal member has a document key that does not parse."""


@dataclass
class Parsed:
    """One member file, parsed.

    ``valid_docs`` are the document keys with a valid key on at least one
    row, ``kept_docs`` those with at least one kept row, ``partial_docs``
    those with at least one dropped row, ``refs`` the reference date of each
    valid document, ``years`` the reference years of the valid document keys,
    and ``unattributed`` the rows whose document key did not parse.
    """

    records: List[Dict[str, Any]] = field(default_factory=list)
    drops: Counter = field(default_factory=Counter)
    valid_docs: Set[tuple] = field(default_factory=set)
    kept_docs: Set[tuple] = field(default_factory=set)
    partial_docs: Set[tuple] = field(default_factory=set)
    refs: Dict[tuple, date] = field(default_factory=dict)
    years: Set[int] = field(default_factory=set)
    unattributed: int = 0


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
    """(ok, Decimal): empty is (True, None); anything but a plain number fails."""
    if value is None:
        return True, None
    if not _NUMBER_RE.match(value):
        return False, None
    try:
        return True, Decimal(value)
    except InvalidOperation:  # pragma: no cover - the regex already rules it out
        return False, None


def _positive_int(value: Optional[str]) -> Tuple[bool, Optional[int]]:
    """(ok, int): empty is (True, None); anything but a positive integer fails."""
    if value is None:
        return True, None
    if not _POSITIVE_INT_RE.match(value):
        return False, None
    return True, int(value)


def document_columns(fm: ModuleType) -> Tuple[str, ...]:
    """The stored CNPJ and CPF columns that a field map's document cells feed."""
    return tuple(d for _src, _tipo, cnpj, cpf in fm.DOCUMENTS for d in (cnpj, cpf) if d)


def stored_columns(fm: ModuleType) -> Tuple[str, ...]:
    """The columns a parsed record carries."""
    doc_sources = {doc[0] for doc in fm.DOCUMENTS}
    cols = [c for c in fm.FIELD_MAP if c not in doc_sources]
    cols += document_columns(fm)
    if fm.ROW_KEY == "ordinal":
        cols.append("ordinal")
    return tuple(cols)


def _valid_cpf(value: str) -> Optional[str]:
    """The 11 digits of a CPF cell with valid check digits, else None.

    Only ``.``, ``-`` and spaces are stripped: a cell with any other
    character, or with other than 11 digits, is not a CPF. Never padded.
    """
    if not _CPF_CHARS_RE.match(value):
        return None
    digits = re.sub(r"\D", "", value)
    if len(digits) != 11 or not validate_cpf(digits):
        return None
    return digits


def _legal_entity_cnpj(tipo: Optional[str], value: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """(stored CNPJ, drop reason) for a ``PJ`` document cell.

    Kept only when the cell has exactly 14 digits with valid check digits.
    Never padded, so a CPF never becomes a CNPJ.
    """
    if value is None:
        return None, None
    digits = re.sub(r"\D", "", value)
    if (tipo or "").strip().upper() != "PJ" or len(digits) != 14:
        return None, "withheld_person_document"
    if not validate_cnpj(digits):
        return None, "invalid_cnpj"
    return digits, None


def split_document(
    tipo_col: Optional[str], tipo: Optional[str], value: Optional[str]
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """(CNPJ, CPF, drop reason) for one document cell; at most one is stored.

    ``tipo_col`` None means the column has no person type and always holds a
    CPF (the directors). Otherwise ``PF`` reads the cell as a CPF, and any
    other type goes through :func:`_legal_entity_cnpj`. The reason never
    carries the cell's value.
    """
    if value is None:
        return None, None, None
    if tipo_col is None or (tipo or "").strip().upper() == "PF":
        cpf = _valid_cpf(value)
        return (None, cpf, None) if cpf else (None, None, "invalid_cpf")
    cnpj, reason = _legal_entity_cnpj(tipo, value)
    return cnpj, None, reason


def _doc_key(typed: Dict[str, Any], drops: Counter) -> Optional[tuple]:
    """Validate the document key in place; count and refuse a bad one."""
    cnpj = typed.get("cnpj_companhia")
    if not cnpj or not validate_cnpj(cnpj):
        drops["invalid_cnpj_companhia"] += 1
        return None
    ok, ref = _iso_date(typed.get("data_referencia"))
    if not ok or ref is None:
        drops["invalid_data_referencia"] += 1
        return None
    ok, versao = parse_versao(typed.get("versao"))
    if not ok or versao is None:
        drops["invalid_versao"] += 1
        return None
    ok, id_doc = _positive_int(typed.get("id_documento"))
    if not ok or id_doc is None:
        drops["invalid_id_documento"] += 1
        return None
    typed["data_referencia"] = ref
    typed["versao"] = versao
    typed["id_documento"] = id_doc
    return (cnpj, id_doc, versao)


def _typed_cells_ok(fm: ModuleType, typed: Dict[str, Any], drops: Counter) -> bool:
    """Parse the integer, number and date cells in place; False drops the row."""
    for col in fm.INTEGERS:
        if col == "id_documento":
            continue
        ok, value = _positive_int(typed.get(col))
        if not ok or (col == fm.ROW_KEY and value is None):
            drops[f"invalid_{col}"] += 1
            return False
        typed[col] = value
    for col in fm.NUMBERS:
        ok, value = _number(typed.get(col))
        if not ok:
            drops[f"invalid_{col}"] += 1
            return False
        typed[col] = value
    for col in fm.DATES:
        ok, value = _iso_date(typed.get(col))
        if not ok:
            drops[f"invalid_{col}"] += 1
            return False
        typed[col] = value
    return True


def parse_fre_member(fm: ModuleType, raw_rows: List[Dict[str, Any]], dataset: str) -> Parsed:
    """Map, validate and key one member's rows; documents are split by person type."""
    # A renamed or missing column would read as NULL on every row and
    # overwrite stored values: every mapped column must be in the header.
    assert_map_matches(raw_rows, fm.FIELD_MAP, dataset=dataset, required=tuple(fm.FIELD_MAP))
    out = Parsed()
    ordinals: Counter = Counter()
    by_key: Dict[tuple, Dict[str, Any]] = {}
    for row, typed, _residual in map_rows(raw_rows, fm.FIELD_MAP):
        # The ordinal is counted before any check, so a dropped row keeps its
        # place. The document is the stored key when it parses (so "2" and
        # "02" are one document), its source text otherwise.
        ok_v, versao = parse_versao(typed.get("versao"))
        ok_d, id_doc = _positive_int(typed.get("id_documento"))
        ordinal_key = (
            typed.get("cnpj_companhia") or "",
            id_doc if ok_d and id_doc is not None else (row.get("ID_Documento") or ""),
            versao if ok_v and versao is not None else (row.get("Versao") or ""),
        )
        ordinals[ordinal_key] += 1
        ordinal = ordinals[ordinal_key]

        doc = _doc_key(typed, out.drops)
        if doc is None:
            out.unattributed += 1
            continue
        out.valid_docs.add(doc)
        out.refs[doc] = typed["data_referencia"]
        out.years.add(typed["data_referencia"].year)
        if row.get(RAGGED_ROW):
            out.drops["ragged_row"] += 1
            out.partial_docs.add(doc)
            continue
        if not _typed_cells_ok(fm, typed, out.drops):
            out.partial_docs.add(doc)
            continue

        for src, tipo_col, cnpj_col, cpf_col in fm.DOCUMENTS:
            value = typed.pop(src, None)
            if cpf_col is None:  # a column of CNPJs only, no person type
                cnpj, reason = _legal_entity_cnpj("PJ", value)
                cpf = None
            else:
                tipo = typed.get(tipo_col) if tipo_col else None
                cnpj, cpf, reason = split_document(tipo_col, tipo, value)
                typed[cpf_col] = cpf
            if cnpj_col:
                typed[cnpj_col] = cnpj
            if reason:
                out.drops[f"{cpf_col if reason == 'invalid_cpf' else cnpj_col}_{reason}"] += 1
        if fm.ROW_KEY == "ordinal":
            typed["ordinal"] = ordinal

        key = tuple(typed[c] for c in fm.CONFLICT)
        if key in by_key:
            out.drops["repeated_key_collapsed"] += 1
        by_key[key] = typed
        out.kept_docs.add(doc)
    out.records = list(by_key.values())
    return out


def _check_year(dataset: str, year: Optional[int], years: Set[int]) -> None:
    """Refuse, before any write, a file with reference dates outside ``year``.

    Every version of a document is in the ZIP of its reference year (2010 to
    2026: no other year in any member), so another year means the wrong
    archive. ``year`` None (direct calls in tests) skips the check.
    """
    if year is None:
        return
    other = sorted(y for y in years if y != year)
    if other:
        raise WrongYearError(
            f"{dataset} {year}: the file holds reference dates of {other}, "
            f"not only {year}; nothing was written"
        )


def _diagnose_documents(stored, parsed: Parsed, *, index=None, as_of=None):
    """Report distinct stored tuples offline. Index hints overlap failures.

    Supply typed filing records and an inclusive receipt-date cutoff. Only
    a unique latest filing for the company and reference date is a hint.
    """
    if index is not None and type(as_of) is not date:
        raise ValueError("filing index requires an as_of date")
    filings = {}
    for row in index or ():
        company, ident, version = (row.get(k) for k in DOC_KEY)
        ref, received = row.get("data_referencia"), row.get("data_recebimento")
        if (type(ref) is date and type(received) is date and ref <= received <= as_of
                and isinstance(company, str) and validate_cnpj(company)
                and type(ident) is int and ident > 0 and type(version) is int and version > 0):
            filings.setdefault((company, ref), set()).add((version, ident, received))

    report = {"invalid": [], "absent": [], "superseded": [], "index_only": []}
    newest = {}
    for key in parsed.kept_docs:
        group = (key[0], parsed.refs[key])
        newest[group] = max(newest.get(group, 0), key[2])
    for doc in sorted(set(stored)):
        company, ident, version, ref = doc
        key = doc[:3]
        if key in parsed.kept_docs:
            continue
        group = (company, ref)
        if newest.get(group, 0) > version:
            report["superseded"].append(doc)
            continue
        report["invalid" if key in parsed.valid_docs else "absent"].append(doc)
        candidates = filings.get(group, set())
        if candidates:
            latest, other, received = max(candidates)
            if (latest > version and other != ident
                    and (company, other, latest) not in parsed.valid_docs
                    and all(v < latest and d != other and r <= received
                            for v, d, r in candidates - {(latest, other, received)})):
                report["index_only"].append(doc)
    return report


def stale_documents(stored: List[tuple], kept: Set[tuple], refs: Dict[tuple, date]) -> List[tuple]:
    """The stored documents this read neither carries nor supersedes.

    ``stored`` holds ``(cnpj, id_documento, versao, data_referencia)``. One
    is fine when the read kept that document, or kept a higher ``versao`` of
    the same company and reference date: each version has its own
    ``id_documento``, the archive holds only the newest, and older versions
    stay as history. Returns ``(cnpj, id_documento, versao)`` keys.
    """
    newest: Dict[tuple, int] = {}
    for doc in kept:
        cnpj, _id_doc, versao = doc
        ref = refs[doc]
        newest[(cnpj, ref)] = max(versao, newest.get((cnpj, ref), 0))
    return sorted(
        (cnpj, id_doc, versao)
        for cnpj, id_doc, versao, ref in stored
        if (cnpj, id_doc, versao) not in kept and newest.get((cnpj, ref), 0) <= versao
    )


_STORED_DOCS_SQL = """
SELECT DISTINCT t.cnpj_companhia, t.id_documento, t.versao, t.data_referencia
  FROM {table} AS t
 WHERE t.data_referencia >= make_date(%s, 1, 1)
   AND t.data_referencia <  make_date(%s + 1, 1, 1)
"""


def stored_fre_documents(conn: Any, table: str, years: Set[int]) -> List[tuple]:
    """``(cnpj, id_documento, versao, data_referencia)`` stored for these years (read only)."""
    if not years:
        return []
    out: set = set()
    with conn.cursor() as cur:
        for year in sorted(years):
            cur.execute(_STORED_DOCS_SQL.format(table=table), (year, year))
            out.update(tuple(r) for r in cur.fetchall())
    return sorted(out)


# Within the documents passed (each fully valid in this read), delete the
# stored rows whose row key the read no longer has. Rows of any other
# document are never touched.
_DELETE_REPLACED_SQL = """
DELETE FROM {table} AS t
 USING (SELECT DISTINCT c, d, v
          FROM unnest(%s::text[], %s::bigint[], %s::int[]) AS s(c, d, v)) AS s
 WHERE t.cnpj_companhia = s.c AND t.id_documento = s.d AND t.versao = s.v
   AND NOT EXISTS (
         SELECT 1
           FROM unnest(%s::text[], %s::bigint[], %s::int[], %s::bigint[]) AS k(c, d, v, r)
          WHERE k.c = t.cnpj_companhia AND k.d = t.id_documento
            AND k.v = t.versao AND k.r = t.{row_key})
"""


def delete_replaced_rows(cur: Any, table: str, row_key: str, records: List[Dict[str, Any]]) -> int:
    """Delete the stored rows of these documents that ``records`` no longer has.

    Runs on ``cur``, inside the caller's transaction. ``records`` must hold
    every row of each of its documents (only fully valid documents are passed).
    """
    if not records:
        return 0
    cols = list(zip(*[(r["cnpj_companhia"], r["id_documento"], r["versao"], r[row_key]) for r in records]))
    cur.execute(
        _DELETE_REPLACED_SQL.format(table=table, row_key=row_key),
        (list(cols[0]), list(cols[1]), list(cols[2]),
         list(cols[0]), list(cols[1]), list(cols[2]), list(cols[3])),
    )
    return cur.rowcount if isinstance(cur.rowcount, int) and cur.rowcount > 0 else 0


def ingest_fre_member(
    conn: Any,
    doc_type: str,
    raw_rows: List[Dict[str, Any]],
    year: Optional[int] = None,
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Load one year of one FRE governance member; returns the rows written.

    ``stats["rows_deleted"]`` counts the stored rows that fully valid
    documents no longer hold; the slice's audit row reports it.
    """
    fm = MEMBERS[doc_type]
    dataset = f"cia/{doc_type}"
    parsed = parse_fre_member(fm, raw_rows, dataset)
    _check_year(dataset, year, parsed.years)
    if parsed.unattributed and fm.ROW_KEY == "ordinal":
        raise UnattributedRowError(
            f"{dataset} {year}: {parsed.unattributed} row(s) with a document key that does not "
            f"parse ({dict(parsed.drops)}); their documents' ordinals cannot be trusted, so "
            f"nothing was written"
        )
    if parsed.drops:
        logger.warning("%s: %d of %d source rows kept; %s",
                       dataset, len(parsed.records), len(raw_rows), dict(parsed.drops))
    if raw_rows and not parsed.records:
        raise PartialIngestError(
            f"{dataset}: {len(raw_rows)} published rows, none valid "
            f"({dict(parsed.drops)}); nothing was written", rows=0,
        )

    check_years = {year} if year is not None else parsed.years
    stored = stored_fre_documents(conn, fm.TABLE, check_years)
    stale = stale_documents(stored, parsed.kept_docs, parsed.refs)

    records = parsed.records
    if fm.ROW_KEY == "ordinal":
        # An ordinal is a position. Upserting the kept rows of a document that
        # lost a row over its stored version would put a row on another row's
        # key if any row moved. So a partial document that is already stored
        # keeps its stored rows whole; it is written only when nothing of it is.
        stored_keys = {s[:3] for s in stored}
        held = {d for d in parsed.partial_docs if d in stored_keys}
        if held:
            records = [r for r in records if tuple(r[c] for c in DOC_KEY) not in held]
            logger.warning(
                "%s: %d stored document(s) with a dropped row in this read kept as stored, "
                "not rewritten: %s", dataset, len(held),
                ", ".join(f"{c} doc {d} v{v}" for c, d, v in sorted(held)[:5]),
            )

    n = 0
    if records:
        # A row that belongs to no known document may be any document's: then
        # no document of this read is pruned, only upserted.
        clean = set() if parsed.unattributed else parsed.kept_docs - parsed.partial_docs
        replaced = [r for r in records if tuple(r[c] for c in DOC_KEY) in clean]
        conflict = ",".join(fm.CONFLICT)
        with transaction(conn) as cur:
            deleted = delete_replaced_rows(cur, fm.TABLE, fm.ROW_KEY, replaced)
            for i in range(0, len(records), _UPSERT_CHUNK):
                n += execute_upsert(cur, fm.TABLE, records[i:i + _UPSERT_CHUNK], conflict)
        if stats is not None:
            stats["rows_deleted"] = stats.get("rows_deleted", 0) + deleted

    if stale:
        emptied = sum(1 for d in stale if d in parsed.valid_docs)
        shown = ", ".join(f"{c} doc {d} v{v}" for c, d, v in stale[:5])
        message = (
            f"{dataset}: {len(stale)} stored document(s) have no valid row in this read and "
            f"no newer version ({emptied} with every row invalid, {len(stale) - emptied} "
            f"absent: {shown}{', ...' if len(stale) > 5 else ''}); their stored rows were "
            f"kept, not deleted, and may be stale. Check the dropped-row counts."
        )
        if records and not parsed.drops and not emptied:
            absent = set(stale)
            raise MissingFreDocuments(
                message, rows=n, missing=[row for row in stored if row[:3] in absent],
            )
        raise PartialIngestError(message, rows=n)
    return n

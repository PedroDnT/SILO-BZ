"""Parse BCB IF.data Olinda pages into ``bcb_ifdata_institution`` / ``bcb_ifdata_value`` rows.

Rows are kept as published: codes stay text, ``ano_mes`` stays the source's
YYYYMM string, a NULL ``Saldo`` stays NULL (never 0), and the lead
institution's CNPJ stays the 8-digit root IF.data gives (never padded to 14,
never completed with a branch and check digits).

Two kinds of failure, treated differently:

* A row that fails validation (no institution code, no ``Conta``, a ``Saldo``
  that is not a number) is dropped and counted; the caller logs the count.
* A page that contradicts the request (a row for another quarter, type or
  report) or repeats a natural key raises ``IfDataContractError``: that is a
  change on the source's side, and ``upsert_rows`` would otherwise keep one of
  the duplicates silently.

The value grain was measured on the live service on 2026-12-17 (UTC-3), every
type and report of 2024Q2 plus types 1-2 of 2014Q1: ``(CodInst, Conta)`` is
unique within a slice except in report 2 (Ativo), where account 78196 appears
twice per institution, once with ``Grupo`` NULL and once under
"Arrendamento Mercantil", as two columns of the report. ``Grupo`` is therefore
part of the natural key (NULLS NOT DISTINCT in the constraint).
"""

from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.parsers.validation import DataValidator

_validator = DataValidator()

# Institution codes: 8 digits for an institution, "C" + 7 digits for a
# conglomerate (types 1 and 2). Anything else is not a code IF.data publishes.
_COD_INST = re.compile(r"^[A-Z0-9]{8}$")
_DIGITS = re.compile(r"^[0-9]+$")

VALUE_KEY = ("cod_inst", "ano_mes", "tipo_instituicao", "relatorio", "conta", "grupo")
INSTITUTION_KEY = ("cod_inst", "ano_mes")


class IfDataContractError(ValueError):
    """An IF.data page contradicts its request or repeats a natural key."""


def _text(value: Any) -> Optional[str]:
    """Stripped text, or None for None / blank. Never invents a value."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _saldo(value: Any) -> Tuple[bool, Optional[Decimal]]:
    """(ok, Decimal | None). None stays None; a non-number is not ok."""
    if value is None:
        return True, None
    if isinstance(value, bool):
        return False, None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return False, None
        # str() of a float is its shortest repr, so 585686400.36 stays exact.
        return True, Decimal(str(value))
    ok, _ = _validator.validate_field("saldo", value, "numeric")
    if not ok:
        return False, None
    try:
        return True, Decimal(str(value).strip())
    except InvalidOperation:
        return False, None


def _int_or_none(value: Any) -> Tuple[bool, Optional[int]]:
    if value is None:
        return True, None
    if isinstance(value, bool):
        return False, None
    if isinstance(value, int):
        return True, value
    text = str(value).strip()
    if re.fullmatch(r"-?[0-9]+", text):
        return True, int(text)
    return False, None


_VALUE_FIELDS = ("TipoInstituicao", "CodInst", "AnoMes", "NumeroRelatorio", "Conta", "Grupo", "Saldo")
_CADASTRO_FIELDS = ("CodInst", "Data", "CnpjInstituicaoLider", "DataInicioAtividade", "Tc")


def _check_fields(rec: Dict[str, Any], fields: Tuple[str, ...], where: str) -> None:
    """A field the page does not carry is a contract change, never a NULL.

    ``rec.get("Saldo")`` is None both for a published null and for a renamed or
    dropped field; only the first may be stored, or a refresh would overwrite
    every stored balance with NULL.
    """
    missing = [f for f in fields if f not in rec]
    if missing:
        raise IfDataContractError(f"{where}: field(s) {missing} missing from the page")


def _yyyymm(value: Optional[int]) -> bool:
    """None, or a YYYYMM integer with a month 01-12."""
    return value is None or (value > 0 and 1 <= value % 100 <= 12 and 1000 <= value // 100 <= 9999)


def _check_unique(rows: Iterable[Dict[str, Any]], key: Tuple[str, ...], where: str) -> None:
    seen = set()
    for row in rows:
        k = tuple(row[c] for c in key)
        if k in seen:
            raise IfDataContractError(f"{where}: natural key {dict(zip(key, k))} repeats")
        seen.add(k)


def parse_valores(
    records: List[Dict[str, Any]],
    *,
    ano_mes: str,
    tipo: int,
    relatorio: str,
) -> Tuple[List[Dict[str, Any]], int]:
    """Map one ``IfDataValores`` page to long rows. Returns ``(rows, dropped)``."""
    where = f"IF.data {ano_mes} tipo={tipo} relatorio={relatorio}"
    rows: List[Dict[str, Any]] = []
    dropped = 0
    for rec in records:
        _check_fields(rec, _VALUE_FIELDS, where)
        if (
            _text(rec.get("AnoMes")) != ano_mes
            or rec.get("TipoInstituicao") != tipo
            or _text(rec.get("NumeroRelatorio")) != relatorio
        ):
            raise IfDataContractError(
                f"{where}: row for AnoMes={rec.get('AnoMes')!r} "
                f"TipoInstituicao={rec.get('TipoInstituicao')!r} "
                f"NumeroRelatorio={rec.get('NumeroRelatorio')!r}"
            )
        cod_inst = _text(rec.get("CodInst"))
        conta = _text(rec.get("Conta"))
        ok, saldo = _saldo(rec.get("Saldo"))
        if not ok or cod_inst is None or not _COD_INST.match(cod_inst) or conta is None:
            dropped += 1
            continue
        rows.append({
            "cod_inst": cod_inst,
            "ano_mes": ano_mes,
            "tipo_instituicao": tipo,
            "relatorio": relatorio,
            "conta": conta,
            "grupo": _text(rec.get("Grupo")),
            "nome_relatorio": _text(rec.get("NomeRelatorio")),
            "nome_coluna": _text(rec.get("NomeColuna")),
            "descricao_coluna": _text(rec.get("DescricaoColuna")),
            "saldo": saldo,
        })
    _check_unique(rows, VALUE_KEY, where)
    return rows, dropped


def parse_cadastro(
    records: List[Dict[str, Any]],
    *,
    ano_mes: str,
) -> Tuple[List[Dict[str, Any]], int]:
    """Map one ``IfDataCadastro`` page to institution rows. Returns ``(rows, dropped)``."""
    where = f"IF.data cadastro {ano_mes}"
    rows: List[Dict[str, Any]] = []
    dropped = 0
    for rec in records:
        _check_fields(rec, _CADASTRO_FIELDS, where)
        if _text(rec.get("Data")) != ano_mes:
            raise IfDataContractError(f"{where}: row for Data={rec.get('Data')!r}")
        cod_inst = _text(rec.get("CodInst"))
        cnpj_lider = _text(rec.get("CnpjInstituicaoLider"))
        ok_inicio, inicio = _int_or_none(rec.get("DataInicioAtividade"))
        ok_tc, tc = _int_or_none(rec.get("Tc"))
        if (
            cod_inst is None
            or not _COD_INST.match(cod_inst)
            or (cnpj_lider is not None and not (_DIGITS.match(cnpj_lider) and len(cnpj_lider) == 8))
            or not ok_inicio
            or not _yyyymm(inicio)
            or not ok_tc
        ):
            dropped += 1
            continue
        rows.append({
            "cod_inst": cod_inst,
            "ano_mes": ano_mes,
            "nome_instituicao": _text(rec.get("NomeInstituicao")),
            "data_inicio_atividade": inicio,
            "tcb": _text(rec.get("Tcb")),
            "td": _text(rec.get("Td")),
            "tc": tc,
            "segmento_tb": _text(rec.get("SegmentoTb")),
            "atividade": _text(rec.get("Atividade")),
            "uf": _text(rec.get("Uf")),
            "municipio": _text(rec.get("Municipio")),
            "sr": _text(rec.get("Sr")),
            "cod_conglomerado_financeiro": _text(rec.get("CodConglomeradoFinanceiro")),
            "cod_conglomerado_prudencial": _text(rec.get("CodConglomeradoPrudencial")),
            "cnpj_instituicao_lider": cnpj_lider,
            "situacao": _text(rec.get("Situacao")),
        })
    _check_unique(rows, INSTITUTION_KEY, where)
    return rows, dropped

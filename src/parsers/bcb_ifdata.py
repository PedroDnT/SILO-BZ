"""Parse BCB IF.data Olinda pages into ``bcb_ifdata_institution`` / ``bcb_ifdata_value`` rows.

Rows are kept as published: codes stay text, ``ano_mes`` stays the source's
YYYYMM string, a NULL ``Saldo`` stays NULL (never 0), and the lead
institution's CNPJ stays the 8-digit root IF.data gives (never padded to 14,
never completed with a branch and check digits).

Two kinds of failure, treated differently:

* A row that fails validation (no institution code, no ``Conta``, a ``Saldo``
  that is not a number) is dropped and counted; the caller logs the count.
* A page that lacks a published field, contradicts the request (a row for
  another quarter, type or report), gives one account two labels, repeats a
  value key or has an unknown register conflict raises ``IfDataContractError``.
  Exact register repeats and documented dual conglomerate entries are kept
  together on a single join key. See ``_register_entry``.

The value grain was measured on the live service on 2026-12-17 (UTC-3), every
type and report of 2024Q2 plus types 1-2 of 2014Q1: ``(CodInst, Conta)`` is
unique within a slice except in report 2 (Ativo), where account 78196 appears
twice per institution, once with ``Grupo`` NULL and once under
"Arrendamento Mercantil", as two columns of the report. ``Grupo`` is therefore
part of the natural key (NULLS NOT DISTINCT in the constraint).
"""

from __future__ import annotations

import math
from collections import defaultdict
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.parsers.validation import DataValidator

_validator = DataValidator()

# Institution codes: 8 digits for an institution, "C" + 7 digits for a
# conglomerate (types 1 and 2). Anything else is not a code IF.data publishes.
_COD_INST = re.compile(r"^[A-Z0-9]{8}$")
_DIGITS = re.compile(r"^[0-9]+$")

# Key order follows the constraint (migration 108): leading with the slice lets
# the one unique index also answer "which slices of a quarter are stored".
VALUE_KEY = ("ano_mes", "tipo_instituicao", "relatorio", "cod_inst", "conta", "grupo")
ACCOUNT_KEY = ("ano_mes", "tipo_instituicao", "relatorio", "conta", "grupo")
INSTITUTION_KEY = ("cod_inst", "ano_mes")
ACCOUNT_LABELS = ("nome_relatorio", "nome_coluna", "descricao_coluna")
#: Marks a dropped row whose institution code is unusable (see parse_valores).
UNATTRIBUTED = "*"


class IfDataContractError(ValueError):
    """An IF.data page contradicts its request or repeats a natural key."""


def _text(value: Any) -> Optional[str]:
    """Stripped text, or None for None / blank. Never invents a value."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _saldo(value: Any) -> Tuple[bool, Optional[Decimal]]:
    """(ok, Decimal | None). None stays None; a non-number is not ok.

    Every non-null value goes through ``DataValidator``'s numeric check
    (AGENTS.md rule 4). A JSON number is first written in plain decimal
    notation (``format(Decimal, "f")``), because the validator rejects the
    exponent form ``str()`` gives a very small or very large float.
    """
    if value is None:
        # A published NULL saldo is accepted on purpose: IF.data publishes it
        # (about 22k of 29k rows in one 2024Q2 slice) and "null stays null".
        # It skips DataValidator because _validate_numeric rejects None, which
        # would drop every unpublished balance. Owner decision on #1464.
        return True, None
    if isinstance(value, bool):
        return False, None
    if isinstance(value, float) and not math.isfinite(value):
        return False, None
    try:
        # str() of a float is its shortest repr, so 585686400.36 stays exact.
        dec = Decimal(str(value).strip())
    except InvalidOperation:
        return False, None
    if not dec.is_finite():
        return False, None
    text = value.strip() if isinstance(value, str) else format(dec, "f")
    ok, _ = _validator.validate_field("saldo", text, "numeric")
    return (True, dec) if ok else (False, None)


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


# Every field the pages carry (the $metadata of 2026-12-17). All are required:
# a renamed or dropped field must raise, never read as a published NULL that a
# refresh would write over a stored value. A field present with null is NULL.
_VALUE_FIELDS = (
    "TipoInstituicao", "CodInst", "AnoMes", "NomeRelatorio", "NumeroRelatorio",
    "Grupo", "Conta", "NomeColuna", "DescricaoColuna", "Saldo",
)
_CADASTRO_FIELDS = (
    "CodInst", "Data", "NomeInstituicao", "DataInicioAtividade", "Tcb", "Td", "Tc",
    "SegmentoTb", "Atividade", "Uf", "Municipio", "Sr", "CodConglomeradoFinanceiro",
    "CodConglomeradoPrudencial", "CnpjInstituicaoLider", "Situacao",
)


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
    rejected: Optional[set] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    """Map one ``IfDataValores`` page. Returns ``(values, accounts, dropped)``.

    ``rejected``, when given, collects the ``cod_inst`` of every dropped row,
    or ``UNATTRIBUTED`` for a dropped row whose code is itself invalid, so the
    caller never replaces a scope whose new rows were not all accepted.

    ``values`` are the long-fact rows: keys and ``saldo`` only. ``accounts``
    holds the report column's labels once per (conta, grupo) of the slice;
    they are the same on every institution's row (measured on every slice of
    2024Q2), and a slice where one account carries two labels raises.
    """
    where = f"IF.data {ano_mes} tipo={tipo} relatorio={relatorio}"
    rows: List[Dict[str, Any]] = []
    accounts: Dict[Tuple[str, Optional[str]], Dict[str, Any]] = {}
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
            if rejected is not None:
                good_code = cod_inst is not None and _COD_INST.match(cod_inst)
                rejected.add(cod_inst if good_code else UNATTRIBUTED)
            continue
        grupo = _text(rec.get("Grupo"))
        account = {
            "ano_mes": ano_mes,
            "tipo_instituicao": tipo,
            "relatorio": relatorio,
            "conta": conta,
            "grupo": grupo,
            "nome_relatorio": _text(rec.get("NomeRelatorio")),
            "nome_coluna": _text(rec.get("NomeColuna")),
            "descricao_coluna": _text(rec.get("DescricaoColuna")),
        }
        seen = accounts.setdefault((conta, grupo), account)
        if seen != account:
            raise IfDataContractError(
                f"{where}: conta={conta!r} grupo={grupo!r} carries two labels: "
                f"{[seen[k] for k in ACCOUNT_LABELS]} and {[account[k] for k in ACCOUNT_LABELS]}"
            )
        rows.append({
            "ano_mes": ano_mes,
            "tipo_instituicao": tipo,
            "relatorio": relatorio,
            "cod_inst": cod_inst,
            "conta": conta,
            "grupo": grupo,
            "saldo": saldo,
        })
    _check_unique(rows, VALUE_KEY, where)
    return rows, list(accounts.values()), dropped


def _register_entry(
    code: str, source: List[Dict[str, Any]], rows: List[Dict[str, Any]], where: str,
) -> Dict[str, Any]:
    """Keep one join target per code and quarter, including every repeated source row.

    The same code can explicitly identify *both* conglomerates. Only the
    financial/prudential pair with the same base name and otherwise identical
    identity fields can disagree on the three descriptive fields. Never infer
    a report's group by choosing the first register entry.
    """
    row = dict(rows[0])
    if len(source) == 1:
        return dict(row, source_variants=None)
    error = IfDataContractError(f"{where}: conflicting register entries for {code}")
    if len(rows) != len(source):
        raise error
    if any(item != source[0] for item in source[1:]):
        if not (re.fullmatch(r"C[0-9]{7}", code)
                and code == row["cod_conglomerado_financeiro"] == row["cod_conglomerado_prudencial"]):
            raise error
        variants = {}
        for item in source:
            name = _text(item["NomeInstituicao"]) or ""
            if variants.setdefault(name, item) != item:
                raise error
        base = next(iter(variants)).rpartition(" - ")[0]
        if not base or set(variants) != {base + " - FINANCEIRO", base + " - PRUDENCIAL"}:
            raise error
        left, right = variants.values()
        differing = {key for key in set(left) | set(right)
                     if key not in left or key not in right or left[key] != right[key]}
        if differing - {"NomeInstituicao", "DataInicioAtividade", "Atividade"}:
            raise error
        for field in ("nome_instituicao", "data_inicio_atividade", "atividade"):
            if any(other[field] != row[field] for other in rows):
                row[field] = None
    row["source_variants"] = sorted(source, key=lambda r: r["NomeInstituicao"] or "")
    return row


def parse_cadastro(
    records: List[Dict[str, Any]],
    *,
    ano_mes: str,
) -> Tuple[List[Dict[str, Any]], int]:
    """Map one ``IfDataCadastro`` page to institution rows. Returns ``(rows, dropped)``."""
    where = f"IF.data cadastro {ano_mes}"
    sources: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    accepted: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    dropped = 0
    for rec in records:
        _check_fields(rec, _CADASTRO_FIELDS, where)
        if _text(rec.get("Data")) != ano_mes:
            raise IfDataContractError(f"{where}: row for Data={rec.get('Data')!r}")
        cod_inst = _text(rec.get("CodInst"))
        if cod_inst is not None:
            sources[cod_inst].append(rec)
        cnpj_lider = _text(rec.get("CnpjInstituicaoLider"))
        ok_inicio, inicio = _int_or_none(rec.get("DataInicioAtividade"))
        ok_tc, tc = _int_or_none(rec.get("Tc"))
        # DataValidator (AGENTS.md rule 4): the code is required, the integer
        # fields numeric. The lead CNPJ is an 8-digit root, not a 14-digit CNPJ,
        # so the validator's CNPJ check does not apply; it is checked below.
        valid_fields = (
            _validator.validate_field("cod_inst", cod_inst)[0]
            and (inicio is None or _validator.validate_field("data_inicio_atividade", str(inicio), "numeric")[0])
            and (tc is None or _validator.validate_field("tc", str(tc), "numeric")[0])
        )
        if (
            not valid_fields
            or cod_inst is None
            or not _COD_INST.match(cod_inst)
            or (cnpj_lider is not None and not (_DIGITS.match(cnpj_lider) and len(cnpj_lider) == 8))
            or not ok_inicio
            or not _yyyymm(inicio)
            or not ok_tc
        ):
            dropped += 1
            continue
        accepted[cod_inst].append({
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
    rows = [_register_entry(code, sources[code], group, where) for code, group in accepted.items()]
    _check_unique(rows, INSTITUTION_KEY, where)
    return rows, dropped

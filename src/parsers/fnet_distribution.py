"""FNET distribution notices: parse the structured body into distribution events.

The notice is FNET's "Aviso aos Cotistas - Estruturado", tipo_documento
``Rendimentos e Amortizações`` (#1420 design note, #1433). Pure; no I/O. The
fetch is ``FnetFetcher.download``; the queue and storage are
``src/pipeline/fnet_distribution.py``; the tables are migration 107.

The body, as published::

    DadosEconomicoFinanceiros
      DadosGerais: NomeFundo, CNPJFundo, ..., DataInformacao (ISO), Ano
      InformeRendimentos
        Provento (one or more): CodISIN, CodNegociacao
          Rendimento | Amortizacao tipo="Parcial"|"Total" (one or more)
            AtoSocietarioAprovacao, DataBase, ValorProvento, DataPagamento,
            PeriodoReferencia, RendimentoIsentoIR (Rendimento only)

What a row claims, and how it can be wrong:

* **Nothing is invented.** A nullable field that is absent or unreadable is
  NULL (``payment_date``, ``ir_exempt``, ``period_raw``). An event missing a
  required field (ISIN, DataBase, ValorProvento) is dropped and counted, never
  guessed. The CNPJ is ``CNPJFundo`` as printed, exactly 14 digits with valid
  check digits, never padded; otherwise the whole notice stores no event.
* **One document, one row per (isin, event_kind, base_date).** Blocks that
  repeat that key with the same values collapse into one row (a notice can
  list one ISIN under several tickers); their ``ticker`` is NULL when the
  tickers differ. Blocks that repeat the key with different values refuse the
  whole document (``conflicting_events``): they are never merged.
* **The effective version is not chosen here at parse time.** Every version
  keeps its rows; ``effective_events`` applies the chain key.

A body with a DTD is refused (``parse_error``), as in ``fnet_xml``.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from src import cnpj as cnpj_text
from src.parsers.validation import DataValidator

# Bump when a rule below changes what a stored value means. Bodies parsed at an
# older version are re-parsed from the stored raw XML, without a new download.
PARSER_VERSION = 1

ROOT = "DadosEconomicoFinanceiros"
SECTION = "InformeRendimentos"
EVENT_KINDS = {"Rendimento": "rendimento", "Amortizacao": "amortizacao"}

PARSE_OK = "ok"
NOT_XML = "not_xml"
PARSE_ERROR = "parse_error"
UNSUPPORTED_ROOT = "unsupported_root"
NO_EVENTS = "no_events"
INVALID_CNPJ = "invalid_cnpj"
DECLARED_MISMATCH = "declared_mismatch"
CONFLICTING_EVENTS = "conflicting_events"

_ISIN_RE = re.compile(r"^BR[A-Z0-9]{9}[0-9]$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# R$ per quota, as every sampled notice prints it: digits and a dot decimal.
# No sign, comma or thousands separator: anything else is dropped and counted,
# never reinterpreted (the stored body lets a later parser version re-read it).
_VALUE_RE = re.compile(r"^\d+(?:\.\d+)?$")
_IR_EXEMPT = {"sim": True, "não": False, "nao": False}

_validator = DataValidator()

# Columns that must agree for two blocks to be the same event.
_EVENT_VALUE_COLUMNS = ("amortization_type", "payment_date", "value_per_quota",
                        "ir_exempt", "period_raw")


@dataclass(frozen=True)
class ParsedNotice:
    """One notice body: its status, its header and its events (fnet_distribution rows)."""

    parse_status: str
    root_element: Optional[str] = None
    declared_cnpj_raw: Optional[str] = None
    declared_cnpj: Optional[str] = None
    informed_on: Optional[date] = None
    events: List[Dict[str, Any]] = field(default_factory=list)
    dropped: List[str] = field(default_factory=list)
    detail: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.parse_status == PARSE_OK


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text(elem: Optional[ET.Element]) -> Optional[str]:
    """A leaf as printed, stripped; None when absent or empty."""
    if elem is None:
        return None
    return (elem.text or "").strip() or None


def _child(elem: ET.Element, name: str) -> Optional[ET.Element]:
    for c in elem:
        if _local(c.tag) == name:
            return c
    return None


def _iso_date(raw: Optional[str]) -> Optional[date]:
    """An ISO ``YYYY-MM-DD`` that is a real day, else None. No other format is read."""
    if raw is None or not _ISO_DATE_RE.match(raw):
        return None
    ok, _ = _validator.validate_field("date", raw, "date")
    if not ok:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _value(raw: Optional[str]) -> Optional[Decimal]:
    if raw is None or not _VALUE_RE.match(raw):
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:  # unreachable after the regex; never guess a value
        return None


def _event(provento_no: int, isin: Optional[str], ticker: Optional[str], el: ET.Element,
           cnpj: str, informed_on: Optional[date]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """One event block as a row, or why it was dropped."""
    kind = EVENT_KINDS[_local(el.tag)]
    where = f"Provento #{provento_no} {_local(el.tag)}"
    if isin is None or not _ISIN_RE.match(isin):
        return None, f"{where}: CodISIN {isin!r} is not an ISIN"
    base_raw = _text(_child(el, "DataBase"))
    base = _iso_date(base_raw)
    if base is None:
        return None, f"{where} {isin}: DataBase {base_raw!r} is not an ISO date"
    value_raw = _text(_child(el, "ValorProvento"))
    value = _value(value_raw)
    if value is None:
        return None, f"{where} {isin}: ValorProvento {value_raw!r} is not a non-negative number"
    ir_raw = _text(_child(el, "RendimentoIsentoIR"))
    return {
        "cnpj": cnpj,
        "isin": isin,
        "ticker": ticker,
        "event_kind": kind,
        "amortization_type": ((el.get("tipo") or "").strip() or None) if kind == "amortizacao" else None,
        "base_date": base,
        "payment_date": _iso_date(_text(_child(el, "DataPagamento"))),
        "value_per_quota": value,
        "ir_exempt": _IR_EXEMPT.get(ir_raw.lower()) if ir_raw else None,
        "period_raw": _text(_child(el, "PeriodoReferencia")),
        "informed_on": informed_on,
        "parser_version": PARSER_VERSION,
    }, None


def _collapse(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """One row per (isin, event_kind, base_date), or why the document is refused."""
    by_key: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    for r in rows:
        k = (r["isin"], r["event_kind"], r["base_date"])
        seen = by_key.get(k)
        if seen is None:
            by_key[k] = dict(r)
            continue
        differs = [c for c in _EVENT_VALUE_COLUMNS if seen[c] != r[c]]
        if differs:
            return [], (f"{k[0]} {k[1]} {k[2].isoformat()} is declared more than once "
                        f"with different {', '.join(differs)}")
        if seen["ticker"] != r["ticker"]:
            seen["ticker"] = None
    return list(by_key.values()), None


def parse_notice(content: bytes, content_type: Optional[str] = None,
                 linked_cnpjs: Iterable[str] = ()) -> ParsedNotice:
    """Classify and parse one notice body. Never raises on bad content; says why instead.

    ``linked_cnpjs`` are the document's ``cnpjFundo`` links in the register:
    a body that declares another CNPJ is ``declared_mismatch`` and stores no event.
    """
    head = content[:1024].lstrip(b"\xef\xbb\xbf \t\r\n")
    ctype = (content_type or "").lower()
    if "pdf" in ctype or head.startswith(b"%PDF") or not head.startswith(b"<"):
        return ParsedNotice(NOT_XML, detail=f"content-type {content_type!r}, starts {content[:8]!r}")
    if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        return ParsedNotice(PARSE_ERROR, detail="a DTD is not accepted")
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, LookupError, ValueError) as exc:  # LookupError: an unknown declared encoding
        return ParsedNotice(PARSE_ERROR, detail=f"{type(exc).__name__}: {exc}")
    tag = _local(root.tag)
    section = _child(root, SECTION)
    if tag != ROOT or section is None:
        return ParsedNotice(UNSUPPORTED_ROOT, root_element=tag,
                            detail=None if tag != ROOT else f"no {SECTION} element")

    general = _child(root, "DadosGerais")
    cnpj_raw = _text(_child(general, "CNPJFundo")) if general is not None else None
    informed_on = _iso_date(_text(_child(general, "DataInformacao"))) if general is not None else None
    cnpj = cnpj_text.exact(cnpj_raw)
    header = {"root_element": tag, "declared_cnpj_raw": cnpj_raw, "declared_cnpj": cnpj,
              "informed_on": informed_on}
    valid, why = _validator.validate_field("cnpj", cnpj_raw, "cnpj") if cnpj else (False, "not 14 digits")
    if not cnpj or not valid:
        return ParsedNotice(INVALID_CNPJ, detail=f"CNPJFundo {cnpj_raw!r}: {why}", **header)
    links = sorted(set(linked_cnpjs))
    if links and cnpj not in links:
        return ParsedNotice(DECLARED_MISMATCH,
                            detail=f"declares CNPJ {cnpj}, linked to {', '.join(links)}", **header)

    rows: List[Dict[str, Any]] = []
    dropped: List[str] = []
    n_blocks = 0
    for n, provento in enumerate((c for c in section if _local(c.tag) == "Provento"), start=1):
        isin = _text(_child(provento, "CodISIN"))
        ticker = _text(_child(provento, "CodNegociacao"))
        blocks = [c for c in provento if _local(c.tag) in EVENT_KINDS]
        unknown = sorted({_local(c.tag) for c in provento}
                         - set(EVENT_KINDS) - {"CodISIN", "CodNegociacao"})
        if unknown:
            dropped.append(f"Provento #{n}: unknown element(s) {', '.join(unknown)}")
        if not blocks:
            dropped.append(f"Provento #{n} {isin}: no Rendimento or Amortizacao")
        for el in blocks:
            n_blocks += 1
            row, reason = _event(n, isin, ticker, el, cnpj, informed_on)
            if row is None:
                dropped.append(reason)
            else:
                rows.append(row)
    if n_blocks == 0:
        return ParsedNotice(NO_EVENTS, dropped=dropped, **header)
    events, conflict = _collapse(rows)
    if conflict:
        return ParsedNotice(CONFLICTING_EVENTS, dropped=dropped, detail=conflict, **header)
    return ParsedNotice(PARSE_OK, events=events, dropped=dropped, **header)


# ── the effective version ────────────────────────────────────────────────


def effective_events(events: Iterable[Mapping[str, Any]],
                     register: Mapping[int, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """The rows of the effective version of each notice. Pure.

    ``events`` are ``fnet_distribution`` rows (with ``fnet_id``); ``register``
    maps each fnet_id to its ``fnet_document`` row (``tipo_documento``,
    ``reference_raw``, ``versao``, ``status``). Owner decision (2026-12-12,
    #1420): versions form one chain by ``(cnpj, isin, tipo_documento,
    reference_raw)``; a cancelled document (status ``CC``) never counts; the
    chain keeps its highest ``versao``, the greatest fnet_id on a tie. The rank
    is by version, never by ``status = 'AC'``, which is as of the register's
    last fetch. A document with no ``reference_raw`` cannot be chained and is
    its own chain. A document missing from ``register`` is left out: its
    version is unknown, and nothing is assumed.
    """
    chains: Dict[Tuple[Any, ...], Tuple[int, int]] = {}
    keyed: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []
    for e in events:
        doc = register.get(e["fnet_id"])
        if doc is None or (doc.get("status") or "").strip().upper() == "CC":
            continue
        ref = (doc.get("reference_raw") or "").strip() or None
        key = (e["cnpj"], e["isin"], doc.get("tipo_documento"),
               ref if ref is not None else ("#unchained", e["fnet_id"]))
        rank = (int(doc["versao"]), int(e["fnet_id"]))
        if key not in chains or rank > chains[key]:
            chains[key] = rank
        keyed.append((key, dict(e)))
    return [e for key, e in keyed if chains[key][1] == e["fnet_id"]]

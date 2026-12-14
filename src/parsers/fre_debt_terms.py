"""Rate and indexer of a debenture, read from the FRE free text (#1212). Pure; no I/O.

The source is ``cvm_fre_outro_valor_mobiliario.caracteristicas_divida``: what the
company wrote about the issue, in its own words. A language model (LangExtract,
``src/pipeline/fre_debt_terms_pipeline.py``) proposes spans; this module decides
which ones are stored. The model never decides alone:

* **Grounded.** A proposal must carry a character interval in the source. The
  stored ``span_text`` is the source slice at that interval, never the model's
  copy of it.
* **No number is created.** A rate's value must be one of the numbers printed in
  its span (``3,9182%`` holds 3.9182). Otherwise it is dropped.
* **An indexer is named in its span.** ``IPCA`` must be written in the span that
  says IPCA; a rate's indexer is never stored from the model's label alone.
* **Not a cap, a swap or a penalty.** A span whose nearby text says it is a limit
  ("limitados ao que for maior"), a swap leg, or a late-payment charge is dropped.
* **Conflicts stay visible.** Two different indexers for one series mark every row
  of that series ``conflict = true``; nothing picks one.

Every dropped proposal is counted by reason, so the run's ``cvm_ingest_log`` note
reconciles proposals with stored rows. Null stays null: a text that states no rate
gives no rate row.

Measured on 2026-11-28 (gpt-6-luna, 30 held-out rows, labels read by hand, after the gates): rate
precision 1.00, recall 1.00 (51 tuning rows: 1.00 and 0.97). The model's ``rate_kind`` label (spread, percent of
index, fixed) is kept only when the text names an indexer for the same series
(prompt version 2): "Remuneração: 6,8770% a.a." alone (ELET16, an IPCA bond whose
FRE row never names IPCA) stores the value with ``rate_kind`` null. Even then the
label is the model's reading, not checked against the text. A rate whose base is a
bond yield (NTN-B, "taxa interna de retorno") also stores ``rate_kind`` null (added
2026-11-30 under version 2; the affected companies were read again with ``--force``).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional

#: Bump when the prompt, the examples or a gate changes what a stored row means.
#: Rows of an older version stay; a rerun under a new version writes new rows.
PROMPT_VERSION = "2"

DEFAULT_MODEL = "gpt-6-luna"

PROMPT = (
    "Extraia a remuneração de cada série de debênture descrita no texto: o indexador e a taxa. "
    "Use o texto exato do documento, sem parafrasear e sem inferir. Se o texto não diz a taxa ou o "
    "indexador, não extraia nada. Não extraia tetos, limites ou taxas máximas de bookbuilding: só a "
    "taxa final definida. Não extraia índices usados só para corrigir valores de covenants ou multas. "
    "Classe 'indexador': o trecho que nomeia o índice (ex.: 'IPCA', 'Taxa DI', 'IGP-M'), ou o trecho "
    "que diz que a taxa é prefixada. "
    "Classe 'taxa': o trecho com o número da taxa (ex.: '3,9182% ao ano', '110,00% da Taxa DI'). "
    "Atributos: serie (ex.: '1', '2', 'unica', ou 'nao_informada'), indexador_norm (IPCA, DI, IGP-M, "
    "SELIC, PRE, USD, OUTRO, NAO_INFORMADO), também na classe 'taxa', "
    "tipo (spread_sobre_indice, percentual_do_indice, taxa_fixa) e valor (número com ponto decimal, "
    "ex.: 3.9182)."
)

#: (text, [(class, span, attributes)]) — turned into LangExtract examples by the pipeline.
EXAMPLES: list[tuple[str, list[tuple[str, str, dict]]]] = [
    (
        "Série única. Remuneração: 100% da variação acumulada das taxas médias diárias do DI, acrescida "
        "de sobretaxa de 1,85% ao ano. A 2ª série é atualizada pelo IPCA e paga juros de 6,1500% ao ano.",
        [
            ("indexador", "DI", {"serie": "1", "indexador_norm": "DI"}),
            ("taxa", "100%", {"serie": "1", "tipo": "percentual_do_indice", "valor": "100"}),
            ("taxa", "1,85% ao ano", {"serie": "1", "tipo": "spread_sobre_indice", "valor": "1.85"}),
            ("indexador", "IPCA", {"serie": "2", "indexador_norm": "IPCA"}),
            ("taxa", "6,1500% ao ano", {"serie": "2", "tipo": "spread_sobre_indice", "valor": "6.15"}),
        ],
    ),
    (
        "Vencimento: 15/08/2030Juros: CDI +2,5% a.a.Garantia: Não há. ii. Juros: 9,25% a.a. iii. Garantia: fiança.",
        [
            ("indexador", "CDI", {"serie": "nao_informada", "indexador_norm": "DI"}),
            ("taxa", "2,5% a.a.", {"serie": "nao_informada", "indexador_norm": "DI",
                                   "tipo": "spread_sobre_indice", "valor": "2.5"}),
            ("taxa", "9,25% a.a.", {"serie": "nao_informada", "indexador_norm": "NAO_INFORMADO",
                                    "tipo": "taxa_fixa", "valor": "9.25"}),
        ],
    ),
]

#: Folded (accent-free, lowercase) words that must appear in an indexer's span.
INDEXER_WORDS: dict[str, tuple[str, ...]] = {
    "IPCA": ("ipca", "precos ao consumidor amplo"),
    "DI": ("di", "cdi", "depositos interfinanceiros", "deposito interfinanceiro"),
    "IGP-M": ("igp-m", "igpm", "igp m", "precos - mercado", "precos-mercado"),
    "SELIC": ("selic",),
    "PRE": ("prefixad", "pre-fixad", "pre fixad"),
    "USD": ("ptax", "dolar", "usd"),
}

KINDS = {"spread_sobre_indice": "spread", "percentual_do_indice": "percent_of_index", "taxa_fixa": "fixed"}

#: Text before a rate span that makes it a limit, a swap leg or a penalty, not the rate.
_CAP_WINDOW = 600
_CAP_WORDS = ("limitad", "teto", "taxa maxima", "que for maior", "swap")
_PENALTY_WINDOW = 80
_PENALTY_WORDS = ("mora", "multa", "moratori")
#: Text before a rate span that makes its base a bond yield, not the index itself:
#: "taxa interna de retorno do Tesouro IPCA+ (NTN-B) ... acrescida de spread de 6,1385%"
#: is NTN-B yield + spread, not IPCA + spread. The value stays; the type is not stored.
_BASE_WINDOW = 300
_BASE_WORDS = ("ntn-b", "ntnb", "ntn b", "tesouro ipca", "taxa interna de retorno")

_NUM = re.compile(r"-?\d+(?:[.,]\d+)*")


def fold(text: str) -> str:
    """Accents dropped and case folded, one character per character (offsets stay valid)."""
    out = []
    for ch in text:
        base = unicodedata.normalize("NFKD", ch)
        base = "".join(c for c in base if not unicodedata.combining(c)) or ch
        out.append(base[0].lower())
    return "".join(out)


def _to_decimal(tok: str) -> Optional[Decimal]:
    """A Brazilian number token as a Decimal: '1.000,50' -> 1000.50, '3,9182' -> 3.9182, '7.95' -> 7.95."""
    t = tok
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def numbers_in(text: str) -> set[Decimal]:
    return {d for d in (_to_decimal(m.group()) for m in _NUM.finditer(text or "")) if d is not None}


def parse_value(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    s = str(value).strip().replace("%", "")
    if not s:
        return None
    return _to_decimal(s)


def _has_word(folded_span: str, words: Iterable[str]) -> bool:
    for w in words:
        if len(w) <= 3:
            if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", folded_span):
                return True
        elif w in folded_span:
            return True
    return False


def unit_of(span: str) -> Optional[str]:
    f = fold(span)
    if re.search(r"a\.?\s?m\.?(?![a-z])|ao mes", f):
        return "a.m."
    if re.search(r"a\.?\s?a\.?(?![a-z])|ao ano", f):
        return "a.a."
    return None


def norm_serie(serie: Any) -> Optional[str]:
    if serie is None:
        return None
    s = fold(str(serie)).strip()
    if s in ("", "nao_informada", "nao informada", "none"):
        return None
    if s in ("unica", "serie unica", "u"):
        return "unica"
    m = re.search(r"\d+", s)
    return m.group() if m else s[:20]


@dataclass(frozen=True)
class Proposal:
    """One extraction the model proposed (LangExtract's Extraction, flattened).

    ``window_start`` groups unnamed series by their window's offset in the full
    text. Proposals from unwindowed input leave it unset and share one group.
    """

    cls: str
    start: Optional[int]
    end: Optional[int]
    attributes: dict = field(default_factory=dict)
    window_start: Optional[int] = None


@dataclass
class Gated:
    rows: list[dict]
    dropped: dict[str, int]


def gate(text: str, proposals: Iterable[Proposal]) -> Gated:
    """Keep the proposals that pass every check; count the rest by reason.

    Rows carry: extraction_class, serie, span_text, char_start, char_end, indexer,
    rate_kind, rate_value, rate_unit, conflict. The caller adds the source keys.
    """
    text = text or ""
    folded = fold(text)
    keyed_rows: list[tuple[dict, str | int | None]] = []
    dropped: dict[str, int] = {}

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    seen: set[tuple] = set()
    for p in proposals:
        a = p.attributes or {}
        if p.cls not in ("indexador", "taxa"):
            drop("unknown_class")
            continue
        if p.start is None or p.end is None or not (0 <= p.start < p.end <= len(text)):
            drop("ungrounded")
            continue
        span = text[p.start:p.end]
        fspan = folded[p.start:p.end]
        key = (p.cls, p.start, p.end)
        if key in seen:
            drop("duplicate")
            continue
        row = {
            "extraction_class": p.cls,
            "serie": norm_serie(a.get("serie")),
            "span_text": span,
            "char_start": p.start,
            "char_end": p.end,
            "indexer": None,
            "rate_kind": None,
            "rate_value": None,
            "rate_unit": None,
            "conflict": False,
        }
        if p.cls == "indexador":
            norm = str(a.get("indexador_norm") or "").upper()
            words = INDEXER_WORDS.get(norm)
            if not words:
                drop("indexer_unknown")
                continue
            if not _has_word(fspan, words):
                drop("indexer_not_in_span")
                continue
            row["indexer"] = norm
        else:
            value = parse_value(a.get("valor"))
            if value is None:
                drop("value_missing")
                continue
            if value not in numbers_in(span):
                drop("number_not_in_span")
                continue
            before = folded[max(0, p.start - _CAP_WINDOW):p.start]
            if any(w in before for w in _CAP_WORDS) or "swap" in fspan:
                drop("cap_or_swap")
                continue
            near = folded[max(0, p.start - _PENALTY_WINDOW):p.start]
            if any(w in near for w in _PENALTY_WORDS):
                drop("penalty")
                continue
            row["rate_value"] = value
            row["rate_kind"] = KINDS.get(str(a.get("tipo") or ""))
            # Only the text after the last "serie" counts: a bond-yield clause of
            # another series does not clear this one's type.
            base = folded[max(0, p.start - _BASE_WINDOW):p.start].rsplit("serie", 1)[-1]
            if any(w in base for w in _BASE_WORDS):
                row["rate_kind"] = None
            row["rate_unit"] = None if row["rate_kind"] == "percent_of_index" else unit_of(span)
        seen.add(key)
        # Unnamed series can only use evidence from the same extraction window.
        series_key = row["serie"] if row["serie"] is not None else p.window_start
        keyed_rows.append((row, series_key))

    by_serie: dict[str | int | None, set[str]] = {}
    for r, series_key in keyed_rows:
        if r["indexer"]:
            by_serie.setdefault(series_key, set()).add(r["indexer"])
    bad = {s for s, idx in by_serie.items() if len(idx) > 1}
    for r, series_key in keyed_rows:
        if series_key in bad:
            r["conflict"] = True
        # A rate type is only as good as the index the text names for its series:
        # "6,8770% a.a." with no index named may be IPCA + spread or prefixed.
        if r["rate_kind"] and series_key not in by_serie:
            r["rate_kind"] = None
    return Gated([row for row, _ in keyed_rows], dropped)

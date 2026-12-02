"""Text of a debenture escritura PDF, the clauses a model reads, and the issue number (#1228). No I/O.

The rate and indexer of an issue are often missing from the FRE text (#1212: 11 of
20 dry-run rows named a rate but no index), while the escritura filed on IPE
(``cia_event``, category "Escrituras e aditamentos de debêntures") always states
them in its remuneração / atualização monetária clauses. This module:

* reads the PDF's own text layer with pypdf (no OCR). A PDF with less than
  ``MIN_TEXT_CHARS`` non-blank characters is "no text": the caller logs and
  skips it, never guesses. A cut download (no ``%%EOF`` at the end) raises;
* picks the clause windows the model reads: text around "atualização monetária",
  "juros remuneratórios" or "remuneração" that also holds a ``%`` or an index
  name, merged, in document order, at most ``MAX_CLAUSE_CHARS``. The model sees
  only these windows; the gates of ``src/parsers/fre_debt_terms.py`` then run on
  the whole text, so every stored offset indexes the whole extracted text;
* reads the issue number from ``cia_event.assunto`` ("6ª Emissão"). Absent or
  ambiguous (two different numbers) gives null; nothing links a filing to a series.
"""

from __future__ import annotations

import io
import re
from typing import Optional

from src.parsers.fre_debt_terms import fold

CATEGORY = "Escrituras e aditamentos de debêntures"

MIN_TEXT_CHARS = 500
WINDOW_BEFORE = 300
WINDOW_AFTER = 2500
MAX_CLAUSE_CHARS = 24000

_CLAUSE_PHRASES = ("atualizacao monetaria", "juros remuneratorios", "remuneracao")


def _phrase(phrase: str) -> str:
    r"""Words joined by any run of whitespace; a word may be hyphenated across a line ("remune-\nracao")."""
    word = lambda w: r"(?:-\s+)?".join(re.escape(c) for c in w)  # noqa: E731
    return r"\s+".join(word(w) for w in phrase.split())


_CLAUSE_WORDS = re.compile("|".join(_phrase(p) for p in _CLAUSE_PHRASES))
_RATE_HINT = re.compile(r"%|(?<![a-z])(ipca|di|cdi|igp-?m|selic|prefixad)(?![a-z])")
_EMISSAO = re.compile(r"(?<!\d)(\d{1,3})\s*(?:a|o)?\s*\.?\s*emiss")


class NotPdf(ValueError):
    """The body is not a PDF (no ``%PDF`` header)."""


class TruncatedPdf(ValueError):
    """The body starts as a PDF but has no ``%%EOF`` near its end: a cut download."""


def pdf_text(data: bytes) -> tuple[str, int]:
    """(text, pages) of a PDF's text layer, pages joined by a newline. Raises on a bad body."""
    if not data[:1024].lstrip().startswith(b"%PDF"):
        raise NotPdf("body is not a PDF")
    if b"%%EOF" not in data[-4096:]:
        raise TruncatedPdf(f"no %%EOF in the last 4 KiB of {len(data)} bytes")
    from pypdf import PdfReader  # requirements-extract.txt

    reader = PdfReader(io.BytesIO(data))
    pages = [(p.extract_text() or "") for p in reader.pages]
    return "\n".join(pages), len(pages)


def has_text(text: str) -> bool:
    return len(re.sub(r"\s", "", text or "")) >= MIN_TEXT_CHARS


def clause_windows(text: str) -> tuple[list[tuple[int, int]], bool]:
    """Merged ``[start, end)`` windows around the rate clauses, and whether the cap cut some off."""
    folded = fold(text or "")
    spans: list[tuple[int, int]] = []
    for m in _CLAUSE_WORDS.finditer(folded):
        a = max(0, m.start() - WINDOW_BEFORE)
        b = min(len(folded), m.start() + WINDOW_AFTER)
        if not _RATE_HINT.search(folded, a, b):
            continue
        if spans and a <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], b))
        else:
            spans.append((a, b))
    out: list[tuple[int, int]] = []
    used = 0
    for a, b in spans:
        room = MAX_CLAUSE_CHARS - used
        if room <= 0:
            return out, True
        if b - a > room:
            out.append((a, a + room))
            return out, True
        out.append((a, b))
        used += b - a
    return out, False


def emissao_from_assunto(assunto: Optional[str]) -> Optional[int]:
    """The issue number printed in ``assunto`` ("Escritura da 6ª Emissão"), else None.

    "1º Aditamento à Escritura da 6ª Emissão" gives 6: only a number written right
    before "emissão" counts. Two different such numbers, or "emissões" (plural: "3ª e
    4ª Emissões"), give None.
    """
    f = fold(assunto or "")
    if "emissoes" in f:
        return None
    found = {int(m.group(1)) for m in _EMISSAO.finditer(f)}
    found.discard(0)
    return found.pop() if len(found) == 1 else None

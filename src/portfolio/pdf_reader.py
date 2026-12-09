"""In-memory PDF extraction, layout dispatch and parsing primitives for portfolio statements."""

from __future__ import annotations

import datetime as dt
import io
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Literal

from src.portfolio.mask import _strip_accents
from src.portfolio.statement import StatementFormatError

if TYPE_CHECKING:
    from src.portfolio import statement_ocr as ocr
    from src.portfolio.statement import Statement
    from src.portfolio.statement_pdf import Diagnostics as PerformanceDiagnostics
    from src.portfolio.statement_pdf_extrato import Diagnostics as ExtratoDiagnostics


EXTRATO_KEY = "extratodacontainvestimento"


@dataclass
class Diagnostics:
    """Parse counters and reconciliation checks shared by both PDF layouts."""

    extractor: str = ""
    pages: int = 0
    wrapped_prefix: int = 0
    wrapped_tail: int = 0
    wrap_ambiguous: int = 0
    checks: list[tuple[str, bool, Decimal | None]] = field(default_factory=list)  # name, ok, gap


def key(s: str) -> str:
    """Accent-stripped, lowercase, with no space, hyphen, colon or asterisk: 'Fundo de Invest iment o' -> 'fundodeinvestimento'."""
    return re.sub(r"[\s\-_:*]+", "", _strip_accents(s).lower())


def parse_br_number(tok: str) -> Decimal:
    t = tok.strip().rstrip("%")
    return Decimal(t.replace(".", "").replace(",", "."))


def format_br_money(d: Decimal) -> str:
    return f"{d:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def join_fragments(parts: list[str]) -> str:
    """Join the pieces of a wrapped name; a piece ending in a hyphen continues with no space ('...CRA-' + 'CRA0250001*')."""
    out = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        out += part if (not out or out.endswith("-")) else " " + part
    return out


# Brazilian date, currency, percentage and dash tokens used in tabular text.
_DATE = re.compile(r"^\d{2}/\d{2}/(\d{2}|\d{4})$")
_CNPJ = re.compile(r"^\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}$")
_NUM = re.compile(r"^-?(\d{1,3}(\.\d{3})+|\d+)(,\d+)?$")
_PCT = re.compile(r"^-?(\d{1,3}(\.\d{3})+|\d+)(,\d+)?%$")
DASHES = {"-", "–", "—"}


def tok_kind(t: str) -> str:
    """'D' date, 'C' CNPJ, 'P' percent, 'N' number, '-' missing, 'L' text."""
    if _DATE.match(t):
        return "D"
    if _CNPJ.match(t):
        return "C"
    if _PCT.match(t):
        return "P"
    if _NUM.match(t):
        return "N"
    if t in DASHES:
        return "-"
    return "L"


@dataclass
class Tok:
    x: int
    t: str
    k: str

    @property
    def end(self) -> int:
        return self.x + len(self.t)


def tokens(line: str) -> list[Tok]:
    return [Tok(m.start(), m.group(), tok_kind(m.group())) for m in re.finditer(r"\S+", line)]


def shape_of(toks: list[Tok]) -> str:
    """The structure of a line, never its text: L text run, D date, N number, P percent, C CNPJ, - missing."""
    out: list[str] = []
    for t in toks:
        if t.k == "L" and out and out[-1] == "L":
            continue
        out.append(t.k)
    return "".join(out) or "empty"


def opt_num(t: Tok) -> Decimal | None:
    return None if t.k == "-" else parse_br_number(t.t)


def parse_br_date(t: str) -> dt.date:
    d, m, y = t.split("/")
    yy = int(y) + (2000 if len(y) == 2 else 0)
    return dt.date(yy, int(m), int(d))


def _gap_join(toks: list[Tok]) -> str:
    return " ".join(t.t for t in toks)


# PDF bytes stay in memory throughout extraction.


def extract_pages(data: bytes) -> tuple[list[str], str]:
    """The PDF's text, one string per page, and the extractor used. ``data`` never touches the disk."""
    if shutil.which("pdftotext"):
        proc = subprocess.run(["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, timeout=180, check=False)
        if proc.returncode != 0:
            raise StatementFormatError(f"pdftotext failed (exit {proc.returncode}): the file may be encrypted or damaged")
        pages = proc.stdout.decode("utf-8", errors="replace").split("\f")
        if pages and not pages[-1].strip():
            pages.pop()
        if any(p.strip() for p in pages):
            return pages, "poppler"
    try:
        from pypdf import PdfReader
    except ImportError:
        raise StatementFormatError(
            "no PDF text extractor: install poppler-utils (pdftotext) or the Python package pypdf, or the file has no text layer"
        ) from None
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(p.extract_text(extraction_mode="layout") or "") for p in reader.pages]
    except Exception as exc:  # noqa: BLE001 - pypdf raises many types; the message names the type only
        raise StatementFormatError(f"pypdf could not read the file ({type(exc).__name__})") from None
    if not any(p.strip() for p in pages):
        raise StatementFormatError("the PDF has no text layer (a scanned image): nothing to read")
    return pages, "pypdf"


def raw_words(data: bytes) -> frozenset[str]:
    """The words of ``pdftotext -raw`` (STDIN, never disk), which prints them whole where the
    layout mode splits them next to t, f and r ('Marf rig'). Empty without poppler or on failure:
    names then stay as the layout text printed them (#756)."""
    if not shutil.which("pdftotext"):
        return frozenset()
    proc = subprocess.run(["pdftotext", "-raw", "-", "-"], input=data, capture_output=True, timeout=180, check=False)
    if proc.returncode != 0:
        return frozenset()
    return frozenset(proc.stdout.decode("utf-8", errors="replace").split())


def respace_name(name: str, words: frozenset[str]) -> str:
    """Join a run of 2 to 4 tokens when the joined word is in ``words`` and one piece is not a word there.

    'Marf rig' -> 'Marfrig' and 'Invest iment o' -> 'Investimento'; 'Valor aplicado' stays, because
    'Valoraplicado' is not a word of the raw text. Nothing outside the raw text is ever produced.
    """
    if not words:
        return name
    toks = name.split()
    out: list[str] = []
    i = 0
    while i < len(toks):
        for j in range(min(len(toks), i + 4), i + 1, -1):
            run = toks[i:j]
            joined = "".join(run)
            if joined in words and any(t not in words for t in run):
                out.append(joined)
                i = j
                break
        else:
            out.append(toks[i])
            i += 1
    return " ".join(out)


# Format detection and dispatch.


def approximate_substring(needle: str, hay: str, allowed: int = 2) -> bool:
    """``needle`` occurs in ``hay`` with at most ``allowed`` edits (Sellers' approximate substring match)."""
    if needle in hay:
        return True
    prev = [0] * (len(hay) + 1)
    for i, c in enumerate(needle, 1):
        cur = [i] + [0] * len(hay)
        for j, h in enumerate(hay, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (c != h))
        prev = cur
    return min(prev) <= allowed


def is_extrato(pages: list[str], tolerant: bool = False) -> bool:
    """True when the first page is headed 'Extrato da Conta Investimento' (the performance report never is).

    ``tolerant`` (OCR text only) accepts the heading with two OCR errors.
    """
    if not pages:
        return False
    k = key(pages[0])
    return EXTRATO_KEY in k or (tolerant and approximate_substring(EXTRATO_KEY, k))


def extract_layout_pages(data: bytes) -> tuple[list[str], str, ocr.OcrResult | None]:
    """The pages as layout text: the text layer, or, for the extrato whose labels are outlines, text layer + OCR."""
    from src.portfolio import statement_ocr as ocr

    pages, extractor = extract_pages(data)
    if is_extrato(pages) or not ocr.may_need_ocr(pages):
        return pages, extractor, None
    # The SAC footer and no extrato heading in the text layer. Only page 1 is read by OCR first: if it
    # is not the extrato either, the file goes to the performance reader exactly as before.
    certain = ocr.needs_ocr(pages)  # nothing but numbers beside the footer
    if not certain and not ocr.available():
        return pages, extractor, None
    res = ocr.ocr_pages(data, first_page_ok=lambda text: is_extrato([text], tolerant=True))
    if res is None:
        if certain:
            raise StatementFormatError(
                "the PDF's text layer holds only numbers and the SAC footer, and OCR found no 'Extrato da Conta "
                "Investimento' heading on the first page: nothing was read"
            )
        return pages, extractor, None
    return res.pages, ocr.EXTRACTOR, res


def read_any_pdf_bytes(
    data: bytes,
) -> (
    tuple[Statement, ExtratoDiagnostics, Literal["extrato"]]
    | tuple[Statement, PerformanceDiagnostics, Literal["performance"]]
):
    """(statement, diagnostics, layout) for either BTG PDF layout, picked by content.

    ``layout`` is ``"extrato"`` or ``"performance"``; anything that is not an extrato goes to the
    performance reader, exactly as before this reader existed. An extrato whose labels are drawn as
    outlines (a text layer of numbers and the SAC footer only) is read through OCR (``statement_ocr``).
    """
    pages, extractor, res = extract_layout_pages(data)
    if res is not None or is_extrato(pages):
        from src.portfolio.statement_pdf_extrato import parse_extrato_pages

        statement, extrato_diag = parse_extrato_pages(
            pages,
            extractor,
            ocr_mode=res is not None,
            ocr_stats=res.stats if res else None,
            line_ys=res.ys if res else None,
        )
        return statement, extrato_diag, "extrato"

    from src.portfolio.statement_pdf import parse_pdf_pages

    statement, performance_diag = parse_pdf_pages(
        pages, extractor, raw_words(data) if extractor == "poppler" else frozenset()
    )
    return statement, performance_diag, "performance"

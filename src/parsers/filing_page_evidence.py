"""Page-level evidence from the native text of a public filing. No network or DB I/O."""

from __future__ import annotations

import hashlib
import os
import re
import selectors
import subprocess
import tempfile
import time
from functools import lru_cache

from src.parsers.rio_bravo_holdings import position_evidence

PARSER_VERSION = "filing-page-v3"
MAX_PDF_BYTES = 32 * 1024 * 1024
MAX_TEXT_BYTES = 4 * 1024 * 1024
MAX_PAGES = 200
TIMEOUT_SECONDS = 30
MAX_CODE_MENTIONS_PER_PAGE = 500

# The month letter is uppercase in the original. Never repair an OCR substitution.
_CODE = re.compile(r"(?<!\w)[0-9]{2}[A-L][0-9]{7}(?!\w)")
_HEADER = re.compile(
    r"\s*Ativo\s+Perfil\s+Cód\. CETIP\s+Setor\s+Rtg\s+Idx\s+Dur\.\s+% PL\s+LTV\s*"
)
_TITLE = re.compile(
    r"Carteira de CRIs e Ativos [—–-] (?:Janeiro|Fevereiro|Março|Abril|Maio|Junho|Julho|"
    r"Agosto|Setembro|Outubro|Novembro|Dezembro)/[0-9]{4}",
    re.IGNORECASE,
)
# Look for every required tail column in order and verify the horizontal position of
# % PL independently. Yields and LTV can be much larger than the portfolio weight.
_TAIL = re.compile(
    r"\s+[0-9]+,[0-9]+%\s+[0-9]+,[0-9]+%\s+[0-9]+,[0-9]+\s+"
    r"(?P<nav>[0-9]+,[0-9]+)%\s+(?:-|[0-9]+(?:,[0-9]+)?%)\s*$"
)
_TERMS = re.compile(
    r"\b(?:assembleias?|AGTs?|deliberaç(?:ão|ões)|waivers?|vencimento antecipado|"
    r"cross-default|inadimplemento|inadimplência|homologação|recomposição|prorrogaç(?:ão|ões)|"
    r"até\s+[0-9]{1,2}/[0-9]{1,2}(?:/[0-9]{2,4})?)\b",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def extractor_version() -> str:
    info = subprocess.run(
        ["pdftotext", "-v"], capture_output=True, check=True, timeout=5
    )
    match = re.search(rb"pdftotext version ([\w.+-]+)", info.stderr + info.stdout)
    if not match:
        raise ValueError("unable to identify installed pdftotext version")
    return f"{PARSER_VERSION}/poppler-{match[1].decode('ascii')}"


def _native_text(pdf: bytes, *, first_page: int = 1, last_page: int | None = None) -> str:
    # Stop on excess output while the child runs. An input-size limit alone does
    # not bound decompressed text. Capture diagnostics separately from source text.
    last_page = MAX_PAGES + 1 if last_page is None else last_page
    if first_page < 1 or not first_page <= last_page <= first_page + MAX_PAGES:
        raise ValueError("invalid physical page window")
    cmd = ["pdftotext", "-layout", "-enc", "UTF-8", "-f", str(first_page), "-l", str(last_page), "-", "-"]
    with tempfile.TemporaryFile() as source:
        source.write(pdf)
        source.seek(0)
        with subprocess.Popen(
            cmd, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ) as proc:
            output, diagnostics = bytearray(), bytearray()
            deadline = time.monotonic() + TIMEOUT_SECONDS
            try:
                with selectors.DefaultSelector() as streams:
                    streams.register(proc.stdout, selectors.EVENT_READ, output)
                    streams.register(proc.stderr, selectors.EVENT_READ, diagnostics)
                    while streams.get_map():
                        ready = streams.select(max(0, deadline - time.monotonic()))
                        if not ready or time.monotonic() >= deadline:
                            raise TimeoutError("filing PDF text extraction timed out")
                        for stream, _ in ready:
                            part = os.read(stream.fd, 65536)
                            if not part:
                                streams.unregister(stream.fileobj)
                                continue
                            stream.data.extend(part)
                            if len(output) + len(diagnostics) > MAX_TEXT_BYTES:
                                raise ValueError(
                                    "filing PDF exceeds the extracted text limit"
                                )
                proc.wait(timeout=max(0, deadline - time.monotonic()))
            finally:
                if proc.poll() is None:
                    proc.kill()
            if proc.returncode or b"Syntax Error:" in diagnostics:
                detail = bytes(diagnostics[:400]).decode("utf-8", errors="replace")
                raise ValueError(
                    f"filing PDF reader failed (exit {proc.returncode}): {detail}"
                )
    return output.decode("utf-8")


def _holdings_header(lines: list[str]) -> int | None:
    if (
        len(lines) < 4
        or lines[0].strip() != "CARTEIRA DE ATIVOS"
        or not _TITLE.fullmatch(lines[1].strip())
    ):
        return None
    for i in range(2, min(8, len(lines) - 1)):
        if (
            _HEADER.fullmatch(lines[i])
            and lines[i - 1].split() == ["Yield", "Yield"]
            and lines[i + 1].split() == ["MTM", "HTM"]
        ):
            return i
    return None


def _review_passages(lines: list[str]) -> list[dict]:
    """Overlapping neighbouring literal lines for review. No party, outcome or event inferred."""
    hits = []
    for i, line in enumerate(lines):
        terms = [match.group() for match in _TERMS.finditer(line)]
        if terms:
            start, end = max(0, i - 1), min(len(lines), i + 2)
            if (
                hits
                and start < hits[-1]["line_end"]
                and end - hits[-1]["line_start"] < 6
            ):
                hits[-1]["line_end"] = max(hits[-1]["line_end"], end)
                hits[-1]["terms"].extend(terms)
            else:
                hits.append({"line_start": start + 1, "line_end": end, "terms": terms})
    for hit in hits:
        hit["terms"] = list(dict.fromkeys(hit["terms"]))
        hit["quote"] = "\n".join(lines[hit["line_start"] - 1 : hit["line_end"]])
    return hits


def _wrapped_position(line: str, code_column: int) -> bool:
    label = line[:code_column].strip()
    return label in {"Contr.", "Pulv.", "Corp."} and _CODE.search(line) is not None


def _page_evidence(text: str, page: int) -> dict:
    lines = text.split("\n")
    header = _holdings_header(lines)
    jppa_positions = position_evidence(lines)
    mentions = []
    for index, line in enumerate(lines):
        if len(line) > 4096:
            raise ValueError(f"filing page {page} exceeds the supported line length")
        codes = list(_CODE.finditer(line))
        in_table = header is not None and index > header + 1
        if in_table:
            code_col = lines[header].index("Cód. CETIP")
            # Wrapped asset names occupy the leftmost column. A new heading or
            # prose in the data columns closes the recognized table on this page.
            if not codes and line.strip():
                # This layout wraps some names around a row with a blank asset
                # cell. All other standalone text closes the recognized table.
                starts_name = (line.strip().startswith("CRI ") and index + 1 < len(lines)
                               and _wrapped_position(lines[index + 1], code_col))
                ends_name = (index >= 2 and lines[index - 2].strip().startswith("CRI ")
                             and _wrapped_position(lines[index - 1], code_col))
                if line[code_col:].strip() or not (starts_name or ends_name):
                    header = None
                    in_table = False
        for code in codes:
            row = {
                "code": code.group(),
                "line": index + 1,
                "column": code.start() + 1,
                "quote": line,
                "kind": "cetip_mention",
            }
            if in_table and len(codes) == 1 and abs(code.start() - code_col) <= 2:
                prefix = line[: code.start()].strip()
                labels = prefix.split()
                profile_at_end = labels and labels[-1] in {"Pulv.", "Corp.", "Contr."}
                has_cri_label = prefix.startswith("CRI ") or (
                    len(labels) == 1 and lines[index - 1].strip().startswith("CRI ")
                )
                tail = (
                    _TAIL.search(line, code.end())
                    if profile_at_end and has_cri_label
                    else None
                )
                if tail and abs(tail.start("nav") - lines[header].index("% PL")) <= 2:
                    row.update(
                        kind="reported_holding",
                        nav_pct=tail["nav"].replace(",", "."),
                        header_line=header + 1,
                        header_quote=lines[header],
                        period_line=2,
                        period_quote=lines[1],
                    )
            if index in jppa_positions and len(codes) == 1:
                row.update(jppa_positions[index])
            mentions.append(row)
            if len(mentions) > MAX_CODE_MENTIONS_PER_PAGE:
                raise ValueError(f"filing page {page} exceeds the code mention limit")
    return {
        "page": page,
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "status": "has_text" if text.strip() else "no_text",
        "mentions": mentions,
        "review_candidates": _review_passages(lines),
    }


def has_pdf_envelope(pdf: bytes) -> bool:
    return pdf[:1024].lstrip().startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")


def extract_filing_pages(pdf: bytes) -> dict:
    """Extract evidence with 1-based page, line and character column coordinates.

    A zero-mention text page or an image-only page gives no evidence of absence.
    Candidate codes must still be resolved against an official registry snapshot.
    """
    if len(pdf) > MAX_PDF_BYTES:
        raise ValueError("filing exceeds the PDF byte limit")
    if not has_pdf_envelope(pdf):
        raise ValueError("expected a complete filing PDF")
    version = extractor_version()
    pages = _native_text(pdf).split("\f")
    if pages.pop() != "" or not pages:
        raise ValueError("filing PDF reader returned incomplete pages")
    if len(pages) > MAX_PAGES:
        raise ValueError(f"filing PDF exceeds the {MAX_PAGES}-page limit")
    return {
        "parser_version": version,
        "page_count": len(pages),
        "pages": [_page_evidence(text, page) for page, text in enumerate(pages, 1)],
    }

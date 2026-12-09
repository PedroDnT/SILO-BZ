"""Bounded PDF pages and structured quarterly filing evidence."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

import httpx

TOOL_NAME = "read_pdf_page"
MAX_PDF_BYTES = 12 * 1024 * 1024
MAX_PAGE_CHARS = 12_000
OCR_DPI = 225
MAX_OCR_PIXELS = 12_000_000
PUBLIC_DOCUMENT_HOSTS = {
    "fnet.bmfbovespa.com.br",
    "www.rad.cvm.gov.br",
    "www.bcb.gov.br",
    "www.hedgeinvest.com.br",
}
PROPERTY_SECTION = "1.1.2.1.1"
PROPERTY_PATH = (
    "./InformeTrimestral/InfoTipoAtivo/DireitosReaisImoveis/Imoveis/"
    "ImoveisRendaAcabados/LstImovRendaAcabados"
)


class PDFError(ValueError):
    """A safe, actionable document read failure."""


def validate_url(url: str) -> None:
    if len(url) > 512 or not url.isascii() or any(char.isspace() for char in url):
        raise PDFError("Invalid source URL")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise PDFError("Invalid source URL") from None
    if (parts.scheme != "https" or parts.netloc.lower() not in PUBLIC_DOCUMENT_HOSTS
            or parts.fragment or not parts.path.startswith("/")):
        raise PDFError("Use the HTTPS document URL from a supported public source without a page fragment")


async def download_pdf(url: str) -> bytes:
    """Read public bytes without credentials, redirects or an unbounded response."""
    validate_url(url)
    content = bytearray()
    try:
        async with asyncio.timeout(20), httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                    content.extend(chunk)
                    if len(content) > MAX_PDF_BYTES:
                        raise PDFError("PDF exceeds the document size limit")
    except (httpx.HTTPError, TimeoutError):
        raise PDFError("Public document download failed") from None
    return bytes(content)


def extract_document(content: bytes, page_number: int, url: str) -> dict:
    """Read a PDF page or the property section of a structured FII filing."""
    if b"%PDF-" in content[:1024]:
        return extract_page(content, page_number, url)
    if len(content) > MAX_PDF_BYTES or urlsplit(url).hostname != "fnet.bmfbovespa.com.br":
        raise PDFError("The source did not return a supported filing within the size limit")
    try:
        xml = content.decode("utf-8-sig")
        if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
            raise PDFError("Structured filings with a DTD or entity declaration are unsupported")
        root = ET.fromstring(xml)
    except (UnicodeError, ET.ParseError):
        raise PDFError("The source did not return a PDF or readable quarterly FII XML") from None
    header = root.find("./DadosGerais")
    properties = root.find(PROPERTY_PATH)
    if root.tag != "DadosEconomicoFinanceiros" or header is None or properties is None:
        raise PDFError("The source did not return a supported quarterly FII property section")
    fields = ("Nome", "Endereco", "Area", "NumUnidades", "PercentVacancia",
              "PercentInadimplencia", "PercentReceitasFII")
    data = [{field: row.findtext(field) for field in fields} for row in properties.findall("Imovel")]
    result = {
        "data": data,
        "meta": {
            "source": url, "method": "structured_xml", "section": PROPERTY_SECTION,
            "section_title": "Imóveis para renda acabados",
            "fund_name": header.findtext("NomeFundo"), "fund_cnpj": header.findtext("CNPJFundo"),
            "quarter_end": header.findtext("DataEncerTrimestre"),
            "units": {"Area": "m²", "PercentVacancia": "fraction",
                      "PercentInadimplencia": "fraction; at least 90 days overdue",
                      "PercentReceitasFII": "fraction of FII revenues"},
            "document_sha256": hashlib.sha256(content).hexdigest(),
        },
    }
    if len(json.dumps(result, ensure_ascii=False)) > MAX_PAGE_CHARS:
        raise PDFError("Structured property section exceeds the evidence limit")
    return result


def _ocr(page) -> str:
    executable = shutil.which("tesseract")
    if executable is None:
        raise PDFError("This page requires OCR. Install Tesseract with the English language data")
    scale = OCR_DPI / 72
    if page.rect.width * page.rect.height * scale**2 > MAX_OCR_PIXELS:
        raise PDFError("This page exceeds the OCR image size limit")
    image = page.get_pixmap(dpi=OCR_DPI, alpha=False).tobytes("png")
    try:
        process = subprocess.run(
            [executable, "stdin", "stdout", "-l", "eng", "--dpi", str(OCR_DPI),
             "-c", "preserve_interword_spaces=1"],
            input=image, capture_output=True, check=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        raise PDFError("OCR failed on the requested page") from None
    return process.stdout.decode("utf-8", errors="replace").strip()


def extract_page(content: bytes, page_number: int, url: str) -> dict:
    """Preserve native layout and table cells, with OCR for a scant text layer."""
    if len(content) > MAX_PDF_BYTES or b"%PDF-" not in content[:1024]:
        raise PDFError("The source did not return a PDF within the document size limit")
    if type(page_number) is not int or page_number < 1:
        raise PDFError("Page must be a positive integer")
    try:
        import pymupdf
    except ImportError:
        raise PDFError("Install the evaluation requirements to read PDFs") from None

    try:
        with pymupdf.open(stream=content, filetype="pdf") as document:
            if document.needs_pass:
                raise PDFError("The source PDF is encrypted")
            if page_number > document.page_count:
                raise PDFError(f"Requested page is outside the PDF's {document.page_count} pages")
            page = document[page_number - 1]
            text = page.get_text(sort=True).strip()
            native_chars = sum(char.isalnum() for char in text)
            image_only = native_chars < 40 and any(
                (pymupdf.Rect(info["bbox"]) & page.rect).get_area() >= page.rect.get_area() / 2
                for info in page.get_image_info()
            )
            method = "ocr" if not native_chars or image_only else "native"
            if method == "ocr":
                text = _ocr(page)
            if not any(char.isalnum() for char in text):
                raise PDFError("No readable text on the requested page")
            tables = []
            if method == "native" and len(text) <= MAX_PAGE_CHARS:
                tables = [table.extract() for table in page.find_tables().tables]
            page_count = document.page_count
    except (pymupdf.FileDataError, RuntimeError):
        raise PDFError("PDF decoding failed on the requested page") from None

    truncated = len(text) > MAX_PAGE_CHARS
    tables_omitted = method == "native" and (
        truncated or len(json.dumps(tables, ensure_ascii=False)) > MAX_PAGE_CHARS
    )
    return {
        "data": [{"text": text[:MAX_PAGE_CHARS], "tables": [] if tables_omitted else tables,
                  "truncated": truncated, "tables_omitted": tables_omitted}],
        "meta": {"source": url, "page": page_number, "page_count": page_count, "method": method,
                 "document_sha256": hashlib.sha256(content).hexdigest()},
    }

"""Page evidence remains independently verifiable across table cells and prose."""

import hashlib
import shutil
from pathlib import Path

import pytest

from src.parsers import filing_page_evidence as pages

# Two lines from the disclosed holdings layout, with the exact horizontal offsets.
HEADER = "           Ativo    Perfil   Cód. CETIP     Setor      Rtg   Idx                      Dur.   % PL         LTV"
ROW = "                    Pulv.    25L3104624    Incorp.     A3    CDI    6,00%    6,00%    0,20   5,89%        90%"
LAYOUT = [
    "CARTEIRA DE ATIVOS",
    "Carteira de CRIs e Ativos — Setembro/2026",
    "",
    "                         Yield    Yield",
    HEADER,
    "                         MTM      HTM",
    "",
    " CRI GAFISA",
    ROW,
    " SOROCABA (novo)",
]


def test_holding_cells_and_period_evidence():
    text = "\n".join(LAYOUT)
    page = pages._page_evidence(text, 11)
    assert page["text_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    (row,) = page["mentions"]
    assert row == {
        "code": "25L3104624",
        "line": 9,
        "column": 30,
        "quote": ROW,
        "kind": "reported_holding",
        "nav_pct": "5.89",
        "header_line": 5,
        "header_quote": HEADER,
        "period_quote": LAYOUT[1],
        "period_line": 2,
    }


@pytest.mark.parametrize(
    ("index", "replacement"),
    [
        (0, "POSIÇÕES HIPOTÉTICAS"),
        (4, HEADER.replace("% PL", "Taxa")),
        (8, ROW.replace("0,20   5,89%", "0,20   -")),
        (8, ROW.replace("5,89%", "         5,89%")),
        (7, " Hipótese para novo ativo"),
        (8, ROW.replace("6,00%", "-", 1)),
        (8, ROW + " + 22J2609555"),
    ],
)
def test_uncertain_context_retains_only_literal_code_mentions(index, replacement):
    lines = list(LAYOUT)
    lines[index] = replacement
    mentions = pages._page_evidence("\n".join(lines), 1)["mentions"]
    assert mentions
    assert all(
        row["kind"] == "cetip_mention" and "nav_pct" not in row for row in mentions
    )


def test_later_financing_section_is_independent():
    second_table = ["                              COMPROMISSADAS", " CRI GAFISA", ROW]
    hits = pages._page_evidence("\n".join(LAYOUT + second_table), 12)["mentions"]
    assert [row["kind"] for row in hits] == ["reported_holding", "cetip_mention"]


def test_strict_code_boundaries_and_unresolved_tokens():
    line = "25l3104624 X25L3104624 25L31046245 É25L3104624 _25L3104624 (25L3104624) 00A0000000"
    mentions = pages._page_evidence(line, 1)["mentions"]
    assert [row["code"] for row in mentions] == ["25L3104624", "00A0000000"]
    for row in mentions:
        assert line[row["column"] - 1 :][: len(row["code"])] == row["code"]
        assert row["kind"] == "cetip_mention"


def test_review_passage_preserves_denial_dates_and_has_no_attached_instrument():
    lines = [
        "25L3104624",
        "A AGT afastou o vencimento antecipado por cross-default de operação de",
        "terceiro e determinou recomposição até 21/12/2026.",
        "Sem confirmação de pagamento.",
    ]
    (candidate,) = pages._page_evidence("\n".join(lines), 5)["review_candidates"]
    assert candidate["quote"] == "\n".join(lines)
    assert (candidate["line_start"], candidate["line_end"]) == (1, 4)
    assert set(candidate) == {"terms", "quote", "line_start", "line_end"}


def test_scan_page_and_complete_page_boundary(monkeypatch):
    monkeypatch.setattr(pages, "extractor_version", lambda: "test")
    monkeypatch.setattr(pages, "_native_text", lambda data: "\f25L3104624\n\f")
    document = pages.extract_filing_pages(b"%PDF-1.4\n%%EOF")
    assert document["page_count"] == 2
    assert [page["status"] for page in document["pages"]] == ["no_text", "has_text"]
    assert document["pages"][0]["mentions"] == []
    monkeypatch.setattr(pages, "MAX_PAGES", 1)
    with pytest.raises(ValueError, match="page limit"):
        pages.extract_filing_pages(b"%PDF-1.4\n%%EOF")


def test_input_bounds_and_truncated_pdf(monkeypatch):
    with pytest.raises(ValueError, match="complete filing"):
        pages.extract_filing_pages(b"%PDF-1.4")
    monkeypatch.setattr(pages, "MAX_PDF_BYTES", 3)
    with pytest.raises(ValueError, match="byte limit"):
        pages.extract_filing_pages(b"xxxx")


@pytest.mark.skipif(
    shutil.which("pdftotext") is None, reason="Poppler is optional for offline tests"
)
def test_poppler_pdf_text_and_output_bound(monkeypatch):
    data = (
        Path(__file__).parents[1] / "docs/reference/portfolio/sample-report.pdf"
    ).read_bytes()
    result = pages.extract_filing_pages(data)
    assert result["parser_version"].startswith(pages.PARSER_VERSION + "/poppler-")
    assert result["page_count"] > 1
    assert result["pages"][0]["status"] == "has_text"
    monkeypatch.setattr(pages, "MAX_TEXT_BYTES", 5)
    with pytest.raises(ValueError, match="text limit"):
        pages.extract_filing_pages(data)


def test_left_column_heading_closes_the_prior_table():
    lines = LAYOUT + ["", "Financiamento", "", " CRI GAFISA", ROW]
    assert [r["kind"] for r in pages._page_evidence("\n".join(lines), 1)["mentions"]] == [
        "reported_holding", "cetip_mention",
    ]

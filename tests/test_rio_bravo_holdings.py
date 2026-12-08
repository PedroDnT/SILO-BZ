"""Exact JPPA11 table evidence and abstentions on ambiguous layouts."""

import pytest

from src.parsers.filing_page_evidence import _page_evidence

# One portfolio row and its printed column labels from FNET 1358294, p. 14.
LAYOUT = [
    " CARTEIRA DO FUNDO",
    " CLASSIFICAÇÃO – BTS/ALUGUEL",
    "                   Tipo de                                                      Valor do Ativo                            Data                                 Data                                  Taxa                          Part. da operação",
    "     Ativo                           Emissor                   Risco                                   % do PL                            Duration                               Index                               LTV¹",
    "                    Ativo                                                         (R$ MM)                                 Aquis.                               Vcto.                                Emissão                        na carteira de CRI",
    "22H1517101           CRI              VIRGO                    KOCH                    6,25              6,9%            ago-22               8,6              jul-43             IPCA          +     8,50%          52,6%                 7,7%",
    "    TOTAL                                                                             23,36",
    "JPPA11                                                                                                                                                                                                                                 SETEMBRO   2026",
]


def observations(lines):
    return _page_evidence("\n".join(lines), 14)["mentions"]


def test_distinguishes_nav_from_ltv_and_cri_portfolio_share():
    (row,) = observations(LAYOUT)
    assert row["code"] == "22H1517101" and row["kind"] == "reported_holding"
    assert row["nav_pct"] == "6.9" and row["nav_quote"] == "6,9%"
    assert LAYOUT[5][row["nav_column"] - 1 :].startswith(row["nav_quote"])
    assert row["nav_unit"] == "% do PL"
    assert row["header_quote"] == LAYOUT[3]
    assert row["period_quote"] == LAYOUT[-1]


def test_absent_footer_period_stays_absent():
    (row,) = observations(LAYOUT[:-1])
    assert row["kind"] == "reported_holding"
    assert "period_line" not in row and "period_quote" not in row


@pytest.mark.parametrize(
    ("index", "original", "replacement"),
    [
        (0, "CARTEIRA DO FUNDO", "DETALHAMENTO DOS CRIS"),
        (1, "BTS/ALUGUEL", "RENDA FIXA"),
        (2, "Part. da operação", "Posição projetada"),
        (3, "% do PL", "Peso"),
        (5, "6,9%", "  – "),
        (5, "6,9%", "        6,9%"),
        (5, "ago-22", "agosto"),
        (5, "CRI", "FII"),
        (6, "TOTAL", "SOMA"),
    ],
)
def test_ambiguous_layout_or_row_is_only_a_literal_mention(
    index, original, replacement
):
    lines = LAYOUT.copy()
    lines[index] = lines[index].replace(original, replacement)
    (row,) = observations(lines)
    assert row["kind"] == "cetip_mention"
    assert "nav_pct" not in row


def test_total_closes_table_and_appendix_mentions_are_separate():
    holdings, appendix = observations([*LAYOUT, LAYOUT[5]])
    assert holdings["kind"] == "reported_holding"
    assert appendix["kind"] == "cetip_mention"

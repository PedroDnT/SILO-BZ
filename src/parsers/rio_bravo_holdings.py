"""Recognize the printed CRI position tables of JPPA11 manager reports."""

import re

_TITLE = re.compile(r"\s*CARTEIRA DO FUNDO(?:\s{2,}.+)?\s*")
_SECTION = re.compile(r"CLASSIFICAÇÃO [–-] (BTS/ALUGUEL|CORPORATIVO|PULVERIZADO)")
_HEADER = re.compile(
    r"\s*Ativo\s+Emissor\s+Risco\s+% do PL\s+Duration\s+Index\s+LTV¹\s*"
)
_ROW = re.compile(r"\s*[0-9]{2}[A-L][0-9]{7}\s+CRI\s+")
_CELL = re.compile(
    r"\s[0-9]+(?:\.[0-9]{3})*,[0-9]+\s+(?P<nav>[0-9]+,[0-9]+%)\s+"
    r"(?:jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)-[0-9]{2}\b",
    re.IGNORECASE,
)
_FOOTER = re.compile(
    r"\s*JPPA11\s+(?:JANEIRO|FEVEREIRO|MARÇO|ABRIL|MAIO|JUNHO|JULHO|AGOSTO|"
    r"SETEMBRO|OUTUBRO|NOVEMBRO|DEZEMBRO)\s+[0-9]{4}\s*"
)


def position_evidence(lines: list[str]) -> dict[int, dict]:
    """Return exact cell proofs by zero-based line index, only inside an identified table."""
    if not lines or not _TITLE.fullmatch(lines[0]):
        return {}
    if not any(_SECTION.fullmatch(line.strip()) for line in lines[1:4]):
        return {}
    headers = [
        i for i in range(2, min(10, len(lines) - 1)) if _HEADER.fullmatch(lines[i])
    ]
    if len(headers) != 1:
        return {}
    header = headers[0]
    if (
        lines[header - 1].split()
        != ["Tipo", "de", "Valor", "do", "Ativo", "Data", "Data", "Taxa", "Part.", "da", "operação"]
        or lines[header + 1].split()
        != ["Ativo", "(R$", "MM)", "Aquis.", "Vcto.", "Emissão", "na", "carteira", "de", "CRI"]
    ):
        return {}
    footer = [(i + 1, text) for i, text in enumerate(lines) if _FOOTER.fullmatch(text)]
    tables_end = next(
        (
            i
            for i in range(header + 2, len(lines))
            if re.fullmatch(r"\s*TOTAL\s+[0-9.,]+\s*", lines[i])
        ),
        None,
    )
    if tables_end is None:
        return {}
    nav_column = lines[header].index("% do PL")
    result = {}
    for i in range(header + 2, tables_end):
        line = lines[i]
        if not _ROW.match(line):
            continue
        matches = list(_CELL.finditer(line))
        if len(matches) != 1:
            continue
        cell = matches[0]
        if abs(cell.start("nav") - nav_column) > 3 or "%" in line[: cell.start("nav")]:
            continue
        row = {
            "kind": "reported_holding",
            "nav_pct": cell["nav"][:-1].replace(",", "."),
            "nav_quote": cell["nav"],
            "nav_column": cell.start("nav") + 1,
            "nav_unit": "% do PL",
            "header_line": header + 1,
            "header_quote": lines[header],
        }
        if len(footer) == 1:
            row["period_line"], row["period_quote"] = footer[0]
        result[i] = row
    return result

"""Strict identifiers shared by judicial discovery and enrichment."""

import re

from src.parsers.validation import validate_cnpj

# CNJ Resolução 65/2008, Annexes II, III and VI.
COURTS_BY_ORIGIN = {
    "826": "TJSP",
    "819": "TJRJ",
    "813": "TJMG",
    "403": "TRF3",
    "502": "TRT2",
}
PRIORITY_COURTS = tuple(COURTS_BY_ORIGIN.values())

_CNJ = re.compile(r"(?:[0-9]{20}|[0-9]{7}-[0-9]{2}\.[0-9]{4}\.[0-9]\.[0-9]{2}\.[0-9]{4})")
_CNPJ = re.compile(r"(?:[0-9]{14}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2})")


def process_number(value: str) -> str:
    """Validate the full CNJ number, including the annex VIII check digits."""
    if not isinstance(value, str) or not _CNJ.fullmatch(value.strip()):
        raise ValueError("expected full CNJ process number")
    digits = value.strip().replace(".", "").replace("-", "")
    if int(digits[:7] + digits[9:] + digits[7:9]) % 97 != 1:
        raise ValueError("invalid CNJ process check digits")
    return digits


def process_court(number: str) -> str:
    origin = process_number(number)[13:16]
    if origin not in COURTS_BY_ORIGIN:
        raise ValueError("process origin is outside the five covered courts")
    return COURTS_BY_ORIGIN[origin]


def corporate_id(value: str) -> str:
    if not isinstance(value, str) or not _CNPJ.fullmatch(value.strip()) or not validate_cnpj(value):
        raise ValueError("expected a valid 14-digit CNPJ")
    return re.sub(r"[^0-9]", "", value)


def formatted_cnpj(cnpj: str) -> str:
    return f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}"

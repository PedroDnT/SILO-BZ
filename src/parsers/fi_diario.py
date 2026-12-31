"""Strict monthly FI daily editions. HIST chunks never authorize a replacement."""

import csv
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from zipfile import ZipFile

from src.fetchers.cvm_config import DatasetConfig, FetcherConfig
from src.parsers.field_maps.fi_diario import FIELD_MAP
from src.parsers.mapping import coerce
from src.parsers.validation import validate_cnpj

PARSER_VERSION = 11
_NUMBER = re.compile(r"-?[0-9]+(?:[.,][0-9]+)?")
_IDENTIFIER = re.compile(r"[0-9]{13,14}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2}")


@dataclass(frozen=True)
class DailyMember:
    period: date
    name: str
    archive_sha256: str
    member_sha256: str
    payload: bytes


def read_member(archive: bytes, period: date) -> DailyMember:
    if period.day != 1 or period.year < 2021:
        raise ValueError("FI daily requires a monthly period from 2021")
    pattern = DatasetConfig.FI_DATASETS["inf_diario"]["csv_name_pattern"]
    name = pattern.format(year=period.year, month=period.month)
    with ZipFile(io.BytesIO(archive)) as z:
        if z.namelist() != [name]:
            raise ValueError("FI daily requires exactly the requested monthly member")
        payload = z.read(name)  # Read through EOF and check CRC before trusting any row.
    return DailyMember(period, name, sha256(archive).hexdigest(), sha256(payload).hexdigest(), payload)


@lru_cache(maxsize=32768)
def _fund(value: str) -> str | None:
    cnpj = coerce(value, "cnpj")
    if _IDENTIFIER.fullmatch(value) and validate_cnpj(cnpj):
        return cnpj
    return None


def _amount(value: str, scale: int, line: int) -> Decimal | None:
    if not value:
        return None
    if not _NUMBER.fullmatch(value):
        raise ValueError(f"FI daily record {line}: invalid amount")
    # Match the deployed NUMERIC(28,s). Never round a signed filing or
    # manufacture a null by passing an invalid number through float().
    value = value.replace(",", ".")
    if len(value.partition(".")[2].rstrip("0")) > scale:
        raise ValueError(f"FI daily record {line}: excess decimal places")
    amount = Decimal(value)
    if amount.adjusted() >= 28 - scale:
        raise ValueError(f"FI daily record {line}: amount out of range")
    return amount


def daily_rows(member: DailyMember) -> Iterator[dict]:
    """Validate every field before reconciliation, including rows losing a dual label."""
    stream = io.TextIOWrapper(io.BytesIO(member.payload), FetcherConfig.ENCODING, newline="")
    reader = csv.reader(stream, delimiter=FetcherConfig.CSV_SEPARATOR, strict=True)
    header = next(reader, [])
    # The two published layouts. Losing ID_SUBCLASSE on a class file must
    # never turn every named subclass into the blank one.
    legacy = "CNPJ_FUNDO" in header
    columns = {
        col: names[-1 if legacy else 0] for col, (names, _) in FIELD_MAP.items()
        if not (legacy and col == "id_subclasse")
    }
    if len(header) != len(columns) or set(header) != set(columns.values()):
        raise ValueError("FI daily missing, ambiguous or unexpected header")
    if legacy and member.period >= date(2024, 1, 1):
        raise ValueError("FI daily missing class layout")
    order = {col: header.index(name) for col, name in columns.items()}
    count = 0
    for count, cells in enumerate(reader, 1):
        if len(cells) != len(header) or any(any(c in v for c in "\x00\r\n") for v in cells):
            raise ValueError(f"FI daily record {count}: malformed row")
        values = {col: cells[i].strip() for col, i in order.items()}
        cnpj = _fund(values["cnpj"])
        day = coerce(values["dt_comptc"], "iso_date")
        if not cnpj or not values["tp_fundo"] or not day or day.replace(day=1) != member.period:
            raise ValueError(f"FI daily record {count}: invalid identity or reporting month")
        holders = values["nr_cotst"]
        if holders and (not re.fullmatch(r"[0-9]{1,10}", holders) or int(holders) > 2147483647):
            raise ValueError(f"FI daily record {count}: invalid holder count")
        amounts = {col: _amount(values[col], 12 if col == "vl_quota" else 2, count)
                   for col, (_, kind) in FIELD_MAP.items() if kind == "numeric"}
        if all(value is None for value in amounts.values()) and not holders:
            raise ValueError(f"FI daily record {count}: missing all measurements")
        yield {
            "cnpj": cnpj, "tp_fundo": values["tp_fundo"],
            "id_subclasse": values.get("id_subclasse", ""), "dt_comptc": day,
            **amounts,
            "nr_cotst": int(holders) if holders else None,
            "raw": {},  # Both layouts consist entirely of mapped columns.
        }
    if not count:
        raise ValueError("FI daily empty member")

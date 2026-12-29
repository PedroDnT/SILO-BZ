"""Read a single block 5 member for offline reconciliation. No storage or I/O clients."""

import csv
import io
import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

from src import cnpj
from src.fetchers.cvm_config import FetcherConfig
from src.parsers.field_maps.fi_cda_bancos import DATES, FIELD_MAP, NUMBERS, REQUIRED
from src.parsers.mapping import assert_map_matches, coerce, map_rows, row_hash
from src.parsers.streaming import strict_decode
from src.parsers.validation import validate_cnpj, validator

PARSER_VERSION = 1
_CNPJ = re.compile(r"[0-9]{14}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2}")
_NUMBER = re.compile(r"-?[0-9]+(?:[.,][0-9]+)?")


def checked_cnpj(value: str | None) -> str | None:
    # Check the entire spelling before normalization (#1515).
    if (value and _CNPJ.fullmatch(value) and cnpj.exact(value) not in validator.accepted_demo_cnpjs
            and validate_cnpj(value)):
        return cnpj.exact(value)
    return None


def _rows(payload: bytes) -> Iterator[dict[str, str]]:
    stream = io.StringIO(strict_decode(payload, FetcherConfig.ENCODING), newline="")
    reader = csv.reader(stream, delimiter=FetcherConfig.CSV_SEPARATOR, strict=True)
    header = next(reader, [])
    names = {name.strip().upper() for name in header}
    if not header or "" in names or len(names) != len(header):
        raise ValueError("BLC_5 missing or duplicate header")
    if {"CNPJ_FUNDO", "CNPJ_FUNDO_CLASSE"} <= names:
        raise ValueError("BLC_5 ambiguous filing identifier")
    assert_map_matches([dict.fromkeys(header)], FIELD_MAP, dataset="fi/cda_bancos",
                       required=REQUIRED, strict_headers=True)
    count = 0
    for count, cells in enumerate(reader, 1):
        if len(cells) != len(header):
            raise ValueError(f"BLC_5 record {count}: wrong field count")
        yield dict(zip(header, cells, strict=True))
    if not count:
        raise ValueError("BLC_5 empty member")


def positions(payload: bytes, period: date) -> Iterator[dict]:
    """Keep every occurrence, including identical rows. Consume fully before use.

    A bad filing key, date or amount invalidates the audit. An unrecognised
    issuer leaves the exposure unresolved and never becomes a join key.
    """
    if period.day != 1 or period.year < 2023:
        raise ValueError("expected a monthly CDA period from 2023")
    for number, (source, row, residual) in enumerate(map_rows(_rows(payload), FIELD_MAP), 1):
        row["cnpj"] = checked_cnpj(row["fund_as_filed"])
        if not row["cnpj"]:
            raise ValueError(f"BLC_5 record {number}: invalid fund identifier")
        row["cnpj_emissor"] = checked_cnpj(row["issuer_as_filed"])
        for field in DATES:
            value = row[field]
            row[field] = coerce(value, "iso_date")
            if value and row[field] is None:
                raise ValueError(f"BLC_5 record {number}: invalid {field}")
        if not row["dt_comptc"] or row["dt_comptc"].replace(day=1) != period:
            raise ValueError(f"BLC_5 record {number}: wrong reporting month")
        for field in NUMBERS:
            if (value := row[field]) is not None:
                if not _NUMBER.fullmatch(value):
                    raise ValueError(f"BLC_5 record {number}: invalid {field}")
                row[field] = Decimal(value.replace(",", "."))
        yield dict(row, period=period, row_hash=row_hash(source), source_record=number,
                   raw=residual)


def select_member(archive, period: date) -> tuple[str, bytes]:
    from src.fetchers.cvm_config import DatasetConfig

    pattern = DatasetConfig.FI_DATASETS["cda_bancos"]["csv_name_pattern"]
    return unique_member(archive, pattern.format(year=period.year, month=period.month))


def unique_member(archive, member: str) -> tuple[str, bytes]:
    """Only a unique basename. Read to EOF so ZipFile also checks the CRC."""
    matches = [item for item in archive.infolist()
               if item.filename.rsplit("/", 1)[-1].casefold() == member.casefold()]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {member}")
    return matches[0].filename, archive.read(matches[0])

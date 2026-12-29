"""Read the two rental members of one yearly FII quarterly-report ZIP (#1525).

No storage or network here. A filing is one fund or class, one reference date
and one version. Every source row is either in an accepted filing or in the
reject list with a reason. A filing with any doubtful row is held back whole,
in both members, so it can never displace an earlier complete version.
"""

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from hashlib import sha256

from src.fetchers.cvm_config import DatasetConfig, FetcherConfig
from src.parsers.fi_cda_bancos import checked_cnpj, unique_member
from src.parsers.field_maps import fii_contrato, fii_inquilino
from src.parsers.mapping import assert_map_matches, coerce, map_rows, row_hash
from src.parsers.streaming import strict_decode
from src.parsers.validation import parse_versao

PARSER_VERSION = 1
FIRST_YEAR = 2019  # Owner decision in #1514.
MEMBERS = {
    "inquilino": ("trimestral_inquilino", fii_inquilino.FIELD_MAP),
    "contrato": ("trimestral_contrato", fii_contrato.FIELD_MAP),
}
PERCENTAGES = ("pr_receita_imovel", "pr_receitas_fii")
# The source writes a point decimal, and an exponent for very small shares.
_FRACTION = re.compile(r"-?[0-9]+(?:\.[0-9]+)?(?:E-?[0-9]{1,2})?")


@dataclass
class Member:
    name: str
    sha256: str
    bytes: int
    source_rows: int


@dataclass
class Filing:
    cnpj: str
    data_referencia: date
    versao: int
    rows: dict[str, list[dict]]

    @property
    def content_sha256(self) -> str:
        """Row order is not a published field, multiplicity is."""
        parts = [str(self.versao)]
        for kind in MEMBERS:
            parts += [kind, *sorted(row["row_hash"] for row in self.rows[kind])]
        return sha256("\n".join(parts).encode()).hexdigest()


@dataclass
class Reject:
    kind: str
    source_record: int
    row_hash: str
    reason: str
    cnpj: str | None = None
    data_referencia: date | None = None


@dataclass
class Archive:
    year: int
    members: dict[str, Member] = field(default_factory=dict)
    filings: dict[tuple[str, date], Filing] = field(default_factory=dict)
    rejects: list[Reject] = field(default_factory=list)

    @property
    def unattributed(self) -> int:
        """Rejects that name no filing. Any filing could be the incomplete one."""
        return sum(r.cnpj is None or r.data_referencia is None for r in self.rejects)


def member_name(kind: str, year: int) -> str:
    return DatasetConfig.FII_DATASETS[MEMBERS[kind][0]]["csv_name_pattern"].format(year=year)


def member_rows(payload: bytes, label: str, field_map: dict):
    """The records of one unquoted member. Any structural fault raises."""
    text = strict_decode(payload, FetcherConfig.ENCODING)
    if not text.endswith("\n"):
        raise ValueError(f"{label}: truncated member, the last record has no line end")
    # The source never quotes. A quotation mark is part of the text.
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=FetcherConfig.CSV_SEPARATOR,
                        quoting=csv.QUOTE_NONE)
    header = next(reader, [])
    if len(set(header)) != len(header) or len(header) != len(field_map):
        raise ValueError(f"{label}: unexpected or duplicate column in the header")
    assert_map_matches([dict.fromkeys(header)], field_map, dataset=label,
                       required=tuple(field_map), strict_headers=True)
    number = 0
    for number, cells in enumerate(reader, 1):
        if len(cells) != len(header):
            raise ValueError(f"{label} record {number}: wrong field count")
        yield dict(zip(header, cells, strict=True))
    if not number:
        raise ValueError(f"{label}: empty member")


def _typed(filed: dict, year: int) -> tuple[dict, str | None]:
    """The typed row and the first reason to hold it back. Never a guess."""
    row = {k: v for k, v in filed.items() if k not in ("fund_as_filed", "versao", *PERCENTAGES)}
    # Check the whole identifier before any digit is stripped (#1515).
    row["cnpj"] = checked_cnpj(filed["fund_as_filed"])
    row["data_referencia"] = coerce(filed["data_referencia"], "iso_date")
    reason = None
    if row["cnpj"] is None:
        reason = "invalid_fund_identifier"
    elif row["data_referencia"] is None:
        reason = "invalid_reference_date"
    elif row["data_referencia"].year != year:
        # The true filing is unknown and now incomplete. Attribute the row to none.
        reason = "reference_outside_archive_year"
        row["data_referencia"] = None
    ok, row["versao"] = parse_versao(filed["versao"])
    if reason is None and (not ok or row["versao"] is None):
        reason = "missing_or_malformed_version"
    for name in PERCENTAGES:
        if name in filed:
            value = filed[name]
            valid = value is None or _FRACTION.fullmatch(value)
            row[name] = Decimal(value) if value and valid else None
            if reason is None and not valid:
                reason = "malformed_percentage"
    return row, reason


def read(archive, year: int) -> Archive:
    """Parse exactly the two members. Any structural fault raises, nothing is partial."""
    if year < FIRST_YEAR:
        raise ValueError(f"FII rental members start with the {FIRST_YEAR} archive (#1514)")
    result = Archive(year)
    accepted: dict[tuple, dict[str, list[dict]]] = defaultdict(lambda: {k: [] for k in MEMBERS})
    faults: dict[tuple, str] = {}
    for kind, (doc_type, field_map) in MEMBERS.items():
        name, payload = unique_member(archive, member_name(kind, year))
        records = member_rows(payload, f"fii/{doc_type}", field_map)
        number = 0
        for number, (_, filed, _) in enumerate(map_rows(records, field_map), 1):
            row, reason = _typed(filed, year)
            # Hash the filed cells by column, so a renamed identifier header
            # (CNPJ_Fundo, CNPJ_Fundo_Classe) is not read as a revision.
            row.update(row_hash=row_hash(filed), source_record=number)
            key = (row["cnpj"], row["data_referencia"])
            if None in key:
                result.rejects.append(Reject(kind, number, row["row_hash"], reason, *key))
                continue
            row["reason"] = reason
            if reason:
                faults.setdefault(key, reason)
            accepted[key][kind].append(row)
        result.members[kind] = Member(name, sha256(payload).hexdigest(), len(payload), number)
    for key, rows in accepted.items():
        versions = {row["versao"] for kind in MEMBERS for row in rows[kind]}
        if key not in faults and len(versions) == 1:
            result.filings[key] = Filing(*key, versions.pop(), rows)
            continue
        held = "held_with_filing" if key in faults else "conflicting_versions"
        result.rejects += [
            Reject(kind, row["source_record"], row["row_hash"], row["reason"] or held, *key)
            for kind in MEMBERS for row in rows[kind]
        ]
    return result


def evidence(parsed: Archive, archive_sha256: str) -> dict:
    """Aggregates only. This is the receipt a reviewer pins before a load."""
    members = {}
    for kind, member in parsed.members.items():
        rejects = [r for r in parsed.rejects if r.kind == kind]
        by_quarter = Counter()
        for filing in parsed.filings.values():
            by_quarter[filing.data_referencia.isoformat()] += len(filing.rows[kind])
        members[kind] = {
            "name": member.name, "sha256": member.sha256, "bytes": member.bytes,
            "source_rows": member.source_rows,
            "accepted_rows": sum(by_quarter.values()),
            "rejected_rows": dict(sorted(Counter(r.reason for r in rejects).items())),
            "rows_by_reference_date": {k: v for k, v in sorted(by_quarter.items()) if v},
        }
    return {
        "archive_year": parsed.year, "parser_version": PARSER_VERSION,
        "archive_sha256": archive_sha256, "filings": len(parsed.filings),
        "unattributed_rows": parsed.unattributed, "members": members,
    }

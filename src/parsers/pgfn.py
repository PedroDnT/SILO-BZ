"""Parse complete PGFN archive members by exact corporate debtor root."""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from src.parsers.validation import validate_cnpj

ROOT = re.compile(r"[0-9]{8}\Z")
CNPJ_ROOT_PREFIX = re.compile(r"[0-9]{8}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}")
CNPJ = re.compile(r"(?:[0-9]{14}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2})\Z")
AMOUNT = re.compile(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)\Z")
MEMBER = re.compile(r"arquivo_lai_([A-Za-z]+)_(1|2|3|4|5|6|NA|-1)_([0-9]{6})\.csv\Z", re.IGNORECASE)
MEMBER_SYSTEMS = {"fgts": {"fgts"}, "sida": {"sida"}, "divida": {"prev", "divida"}}
REGION_SHARDS = {"1", "2", "3", "4", "5", "6"}
REGULAR = {"Benefício Fiscal", "Em negociação", "Garantia", "Suspenso por decisão judicial"}
REQUIRED = (
    "CPF_CNPJ", "TIPO_PESSOA", "TIPO_DEVEDOR", "NUMERO_INSCRICAO",
    "TIPO_SITUACAO_INSCRICAO", "DATA_INSCRICAO", "VALOR_CONSOLIDADO",
)


def exact_cnpj(value: str | None) -> str | None:
    if value is not None and CNPJ.fullmatch(value):
        digits = re.sub(r"[^0-9]", "", value)
        if validate_cnpj(digits):
            return digits
    return None


def watchlist_roots(values: list[str]) -> set[str]:
    roots = set()
    for value in values:
        value = value.strip()
        if ROOT.fullmatch(value):
            roots.add(value)
        elif cnpj := exact_cnpj(value):
            roots.add(cnpj[:8])
        else:
            raise ValueError(f"invalid CNPJ or CNPJ root in watchlist: {value!r}")
    if not roots:
        raise ValueError("watchlist needs at least one exact corporate root")
    return roots


def parse_archive(
    path: Path, roots: set[str], *, system: str, year: int, quarter: int, url: str, sha256: str,
) -> tuple[list[dict], Counter]:
    """Return snapshot rows for completed roots and counts for rejected records.

    Scope must be explicit. A completed root with no qualified inscriptions is
    recorded only once the full archive has been parsed and its ZIP CRCs checked.
    """
    roots = watchlist_roots(sorted(roots))
    inscriptions: dict[str, dict[str, dict]] = defaultdict(dict)
    incomplete: set[str] = set()
    observed_months: set[date] = set()
    counts: Counter = Counter()

    with ZipFile(path) as archive:
        members = sorted(archive.namelist())
        if not members or len(set(members)) != len(members):
            raise ValueError("PGFN archive has missing or repeated members")
        shards: set[str] = set()
        for name in members:
            match = MEMBER.fullmatch(name)
            if not match or match[1].lower() not in MEMBER_SYSTEMS[system]:
                raise ValueError(f"unexpected PGFN {system} member: {name!r}")
            shard = match[2].upper()
            if shard in shards:
                raise ValueError(f"PGFN archive repeats geography shard {shard}")
            shards.add(shard)
            observed_months.add(datetime.strptime(match[3], "%Y%m").date())
        if missing := REGION_SHARDS - shards:
            raise ValueError(f"PGFN archive missing geography shards: {sorted(missing)}")
        for name in members:
            with archive.open(name) as member, io.TextIOWrapper(member, encoding="latin-1", newline="") as stream:
                rows = csv.reader(stream, delimiter=";", strict=True)
                header = next(rows, [])
                if len(header) != len(set(header)) or not set(REQUIRED) <= set(header):
                    raise ValueError(f"PGFN {name}: required CSV columns missing or duplicated")
                column = {key: header.index(key) for key in REQUIRED}
                for row in rows:
                    counts["source_rows"] += 1
                    if len(row) != len(header):
                        raise ValueError(f"PGFN {name}: invalid CSV field count at line {rows.line_num}")
                    if row[column["TIPO_PESSOA"]] != "Pessoa jurídica":
                        continue
                    if row[column["TIPO_DEVEDOR"]].casefold() != "principal":
                        continue
                    status = row[column["TIPO_SITUACAO_INSCRICAO"]]
                    if status in REGULAR:
                        continue
                    identity = row[column["CPF_CNPJ"]]
                    prefix = CNPJ_ROOT_PREFIX.match(identity)
                    if prefix is None:
                        # An unidentified principal could belong to any watched root.
                        counts["invalid_scoped"] += 1
                        incomplete.update(roots)
                        continue
                    root = prefix[0].replace(".", "")
                    if root not in roots:
                        continue
                    raw_amount = row[column["VALOR_CONSOLIDADO"]]
                    number = row[column["NUMERO_INSCRICAO"]].strip()
                    try:
                        inscribed_at = datetime.strptime(row[column["DATA_INSCRICAO"]], "%d/%m/%Y").date()
                        cnpj = exact_cnpj(identity)
                        if status != "Em cobrança" or not cnpj or not number or not AMOUNT.fullmatch(raw_amount):
                            raise ValueError("invalid corporate inscription")
                        if any("\0" in value for value in row):
                            raise ValueError("NUL in corporate source row")
                    except ValueError:
                        counts["invalid_scoped"] += 1
                        incomplete.add(root)
                        continue
                    record = {
                        "cnpj": cnpj,
                        "inscription": number,
                        "inscribed_at": inscribed_at.isoformat(),
                        "amount_brl": raw_amount,
                        "member": name,
                        "raw": dict(zip(header, row, strict=True)),
                    }
                    prior = inscriptions[root].get(number)
                    if prior is None:
                        inscriptions[root][number] = record
                    elif prior["raw"] != record["raw"]:
                        counts["conflicting_scoped"] += 1
                        incomplete.add(root)
                    else:
                        counts["identical_duplicates"] += 1

    if len(observed_months) != 1 or counts["source_rows"] == 0:
        raise ValueError("PGFN archive has no source rows or inconsistent reference months")
    reference_month = observed_months.pop()
    if reference_month.year != year or (reference_month.month - 1) // 3 + 1 != quarter:
        raise ValueError(f"PGFN member date {reference_month:%Y-%m} is outside {year}Q{quarter}")
    output = []
    for root in sorted(roots - incomplete):
        records = [record for _, record in sorted(inscriptions[root].items())]
        output.append({
            "cnpj_root": root,
            "system": system,
            "release_year": year,
            "release_quarter": quarter,
            "reference_month": reference_month,
            "archive_sha256": sha256,
            "source_url": url,
            "amount_brl": sum((Decimal(record["amount_brl"]) for record in records), Decimal(0)),
            "inscription_count": len(records),
            "source_rows": counts["source_rows"],
            "raw": {"members": members, "inscriptions": records},
        })
    counts["incomplete_roots"] = len(incomplete)
    return output, counts

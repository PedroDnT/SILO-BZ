"""Resolve exact CETIP codes within one captured CRI class archive.

The result describes the supplied archive snapshot. A reference month and version
identify a filed row. Neither establishes when an analyst could first have seen it.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from zipfile import ZipFile

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.pgfn import exact_cnpj

_MEMBER = re.compile(r"inf_mensal_cri_classe_([0-9]{4})\.csv")
_REQUIRED = {
    "CNPJ_Emissora", "Codigo_Identificacao_Certificado", "Data_Referencia",
    "Versao", "Classe", "Numero_Serie", "Codigo_CETIP", "Codigo_ISIN",
}
_MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
_MAX_MEMBER_BYTES = 256 * 1024 * 1024


def _valid_isin(value: str) -> bool:
    if not re.fullmatch(r"[A-Z]{2}[0-9A-Z]{9}[0-9]", value):
        return False
    digits = "".join(str(int(char, 36)) for char in value)
    total = 0
    for place, char in enumerate(reversed(digits)):
        product = int(char) * (1 + place % 2)
        total += product // 10 + product % 10
    return total % 10 == 0


@dataclass
class RegistryIndex:
    archive_sha256: str
    source_member: str
    source_url: str
    records_scanned: int
    _codes: set[str]
    _proofs: dict
    _invalid: Counter
    _found: Counter

    def lookup(self, code: str) -> dict:
        if code not in self._codes:
            raise ValueError(f"code was outside the registry scan: {code!r}")
        proofs = self._proofs.get(code, {})
        if len(proofs) > 1:
            status = "ambiguous"
        elif self._invalid[code]:
            status = "incomplete"
        elif proofs:
            status = "matched"
        else:
            status = "unmatched"
        return {
            "status": status,
            "matched_records": self._found[code],
            "invalid_records": self._invalid[code],
            "evidence": [proofs[key] for key in sorted(proofs)],
        }


def _identity(row: dict, year: int) -> tuple | None:
    issuer = exact_cnpj(row["CNPJ_Emissora"].strip())
    certificate = row["Codigo_Identificacao_Certificado"].strip()
    series = row["Numero_Serie"].strip()
    tranche = row["Classe"].strip()
    isin = row["Codigo_ISIN"].strip()
    reference = row["Data_Referencia"].strip()
    version = row["Versao"].strip()
    try:
        period = date.fromisoformat(reference)
    except ValueError:
        return None
    if not (
        issuer and _valid_isin(isin) and certificate and series and tranche
        and period.year == year and period.isoformat() == reference
        and re.fullmatch("[1-9][0-9]{0,8}", version)
    ):
        return None
    return (issuer, certificate, isin, series, tranche), (reference, int(version))


def load_cri_registry(path: Path, codes: set[str]) -> RegistryIndex:
    """Scan the entire member, keeping the latest supporting row per distinct identity."""
    path = Path(path)
    if path.stat().st_size > _MAX_ARCHIVE_BYTES:
        raise ValueError("CRI archive exceeds size limit")
    with path.open("rb") as binary:
        archive_sha256 = hashlib.file_digest(binary, "sha256").hexdigest()
        binary.seek(0)
        with ZipFile(binary) as archive:
            members = [item for item in archive.infolist() if _MEMBER.fullmatch(item.filename)]
            if len(members) != 1:
                raise ValueError("expected exactly one yearly CRI class member")
            member = members[0]
            if member.file_size > _MAX_MEMBER_BYTES:
                raise ValueError("CRI class member exceeds size limit")
            year = int(_MEMBER.fullmatch(member.filename).group(1))
            dataset = DatasetConfig.get_dataset_config("securit", "cri_classe")
            source_url = dataset["url_pattern"].format(
                base_url="https://dados.cvm.gov.br/dados", year=year,
            )
            index = RegistryIndex(
                archive_sha256, member.filename, source_url, 0, set(codes),
                defaultdict(dict), Counter(), Counter(),
            )
            with archive.open(member) as stream, io.TextIOWrapper(
                stream, encoding="latin-1", newline="",
            ) as text:
                # This member uses one physical line per record. Literal open quotes
                # in filed payment month text would swallow later rows under QUOTE_MINIMAL.
                rows = csv.DictReader(text, delimiter=";", quoting=csv.QUOTE_NONE)
                header = rows.fieldnames or []
                if len(header) != len(set(header)) or not _REQUIRED.issubset(header):
                    raise ValueError("unexpected or duplicate CRI class columns")
                for number, row in enumerate(rows, 1):
                    if None in row or None in row.values():
                        raise ValueError(f"unexpected CRI row width at record {number}")
                    if any('"' in row[key] for key in _REQUIRED):
                        raise ValueError(f"unsupported quoted CRI identity field at record {number}")
                    index.records_scanned = number
                    code = row["Codigo_CETIP"].strip()
                    if code not in index._codes:
                        continue
                    index._found[code] += 1
                    parsed = _identity(row, year)
                    if parsed is None:
                        index._invalid[code] += 1
                        continue
                    identity, revision = parsed
                    previous = index._proofs[code].get(identity)
                    if previous and (previous["reference_date"], previous["version"]) >= revision:
                        continue
                    issuer, certificate, isin, series, tranche = identity
                    index._proofs[code][identity] = {
                        "issuer_cnpj": issuer, "certificate": certificate, "isin": isin,
                        "series": series, "class": tranche, "cetip": code,
                        "reference_date": revision[0], "version": revision[1],
                        "source_url": source_url, "archive_sha256": archive_sha256,
                        "source_member": member.filename, "record_number": number, "raw": row,
                    }
    if not index.records_scanned:
        raise ValueError("empty CRI class member")
    return index

"""Exact, dated CRI corporate-party observations in a captured CVM archive."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date
from pathlib import Path
from zipfile import ZipFile

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.credit_entities import party_edges
from src.parsers.pgfn import exact_cnpj

_MEMBER = re.compile(r"inf_mensal_cri_cedente_devedor_([0-9]{4})\.csv")
_COLUMNS = {
    "CNPJ_Emissora", "Codigo_Identificacao_Certificado", "Data_Referencia",
    "Versao", "Tipo", "CNPJ", "Percentual",
}
_MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
_MAX_MEMBER_BYTES = 64 * 1024 * 1024


def load_party_evidence(
    zip_path: Path, identities: set[tuple[str, str]], *, expected_archive: tuple[str, str] | None = None,
) -> tuple[list[dict], int]:
    """Read every reference/version for the exact issuer and certificate pairs.

    Returned rows retain the source filing period, which is not a publication
    timestamp. Rejections count only matched identities. Identical raw source
    rows collapse on the same hash as the warehouse ingestion.
    """
    zip_path = Path(zip_path)
    if any(exact_cnpj(issuer) != issuer or not cert.strip() for issuer, cert in identities):
        raise ValueError("expected normalized corporate issuer and exact certificate")
    if zip_path.stat().st_size > _MAX_ARCHIVE_BYTES:
        raise ValueError("CRI archive exceeds size limit")

    edges = {}
    rejected = 0
    records = 0
    with zip_path.open("rb") as binary:
        archive_sha = hashlib.file_digest(binary, "sha256").hexdigest()
        binary.seek(0)
        with ZipFile(binary) as archive:
            members = [m for m in archive.infolist() if _MEMBER.fullmatch(m.filename)]
            if len(members) != 1:
                raise ValueError("expected exactly one yearly CRI corporate party member")
            member, = members
            if member.file_size > _MAX_MEMBER_BYTES:
                raise ValueError("CRI corporate party member exceeds size limit")
            year = _MEMBER.fullmatch(member.filename).group(1)
            config = DatasetConfig.get_dataset_config("securit", "cri_cedente_devedor")
            url = config["url_pattern"].format(base_url="https://dados.cvm.gov.br/dados", year=year)

            if expected_archive is not None and (archive_sha, url) != expected_archive:
                raise ValueError("corporate party archive digest or reporting year differs from class archive")

            with archive.open(member) as stream, io.TextIOWrapper(
                stream, encoding="latin-1", newline="",
            ) as text:
                rows = csv.DictReader(text, delimiter=";", strict=True)
                header = rows.fieldnames or []
                if len(header) != len(_COLUMNS) or set(header) != _COLUMNS:
                    raise ValueError("unexpected CRI corporate party columns")
                for records, row in enumerate(rows, 1):
                    if None in row or None in row.values():
                        raise ValueError(f"unexpected CRI corporate party row width at record {records}")
                    certificate = row["Codigo_Identificacao_Certificado"].strip()
                    issuer = exact_cnpj(row["CNPJ_Emissora"])
                    if (issuer, certificate) not in identities:
                        continue
                    if not (
                        re.fullmatch(rf"{year}-[0-9]{{2}}-[0-9]{{2}}", row["Data_Referencia"])
                        and re.fullmatch(r"[1-9][0-9]{0,8}", row["Versao"])
                        and re.fullmatch(r"(?:-?[0-9]+(?:\.[0-9]+)?)?", row["Percentual"])
                    ):
                        rejected += 1
                        continue

                    # One row at a time preserves superseded revisions that the
                    # warehouse's latest-snapshot party_edges mode collapses.
                    parsed, invalid = party_edges(
                        [row], instrument_type="cri", source_url=url,
                        source_member=member.filename, as_of=date.max,
                    )
                    rejected += invalid
                    for edge in parsed:
                        edge["source_date"] = edge["source_date"].isoformat()
                        edge["archive_sha256"] = archive_sha
                        edge["record_number"] = records
                        edges.setdefault(edge["row_sha256"], edge)
    if not records:
        raise ValueError("empty CRI corporate party member")
    return list(edges.values()), rejected

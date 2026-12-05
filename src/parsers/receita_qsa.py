"""Read exact corporate shareholding edges from Receita Federal's QSA layout."""

import csv
import hashlib
import io
import json
from collections import Counter
from datetime import date
from pathlib import Path
from zipfile import ZipFile

from src.parsers.pgfn import ROOT, exact_cnpj


def parse_shareholders(
    path: Path, snapshot: date, source_url: str, roots: set[str]
) -> tuple[list[dict], Counter]:
    """Return direct legal-entity edges incident to a watched root."""
    matches: dict[str, dict] = {}
    counts: Counter = Counter()
    with ZipFile(path) as archive:
        members = archive.namelist()
        if len(members) != 1 or not members[0].endswith(".SOCIOCSV"):
            raise ValueError("QSA shard must have one SOCIOCSV member")
        member = members[0]
        with archive.open(member) as source, io.TextIOWrapper(source, encoding="latin-1", newline="") as stream:
            for row in csv.reader(stream, delimiter=";", strict=True):
                counts["source_rows"] += 1
                if len(row) != 11:
                    raise ValueError(f"QSA {member}: expected eleven fields at row {counts['source_rows']}")
                company, person_type, name, identity, qualification, started = row[:6]
                if person_type != "1":
                    continue
                if company not in roots and identity[:8] not in roots:
                    continue
                cnpj = None if ROOT.fullmatch(identity) else exact_cnpj(identity)
                shareholder = identity if ROOT.fullmatch(identity) else cnpj[:8] if cnpj else None
                if (
                    not ROOT.fullmatch(company)
                    or company == "00000000"
                    or not shareholder
                    or shareholder == "00000000"
                    or any("\0" in value for value in row)
                ):
                    counts["invalid_scoped"] += 1
                    continue
                # Hash the filed fields. The raw evidence retains corporate fields
                # and excludes the representative's personal identifiers.
                digest = hashlib.sha256(json.dumps(row, ensure_ascii=False).encode()).hexdigest()
                if digest in matches:
                    counts["duplicate_rows"] += 1
                    continue
                matches[digest] = {
                    "edge_type": "qsa_corporate_shareholder",
                    "cnpj_root": company,
                    "counterparty_cnpj": cnpj,
                    "counterparty_root": shareholder,
                    "source_date": snapshot,
                    "source_url": source_url,
                    "source_member": member,
                    "row_sha256": digest,
                    "raw": {
                        "cnpj_basico": company,
                        "identificador_socio": person_type,
                        "nome_socio_pj": name,
                        "cnpj_socio": identity,
                        "qualificacao_socio": qualification,
                        "data_entrada_sociedade": started,
                        "pais": row[6],
                    },
                }
    if not counts["source_rows"]:
        raise ValueError("QSA shard has no source rows")
    return list(matches.values()), counts

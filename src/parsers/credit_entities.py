"""Exact corporate party evidence from CVM's securitization filings."""

from __future__ import annotations

import hashlib
import json
from datetime import date

from src.parsers.pgfn import exact_cnpj

ROLES = {"Devedor": "underlying_debtor", "Cedente": "underlying_cedente"}


def party_edges(
    source: list[dict], *, instrument_type: str, source_url: str, source_member: str, as_of: date,
) -> tuple[list[dict], int]:
    issuer_field = "CNPJ_Securitizadora" if instrument_type == "ots" else "CNPJ_Emissora"
    if not source or not {
        issuer_field, "CNPJ", "Codigo_Identificacao_Certificado", "Data_Referencia", "Versao", "Tipo",
    } <= source[0].keys():
        raise ValueError(f"{source_member}: unexpected or empty CVM schema")
    latest: dict[tuple[str, str], tuple[date, int]] = {}
    filed: list[tuple[tuple[str, str], tuple[date, int], dict]] = []
    invalid = 0
    for row in source:
        issuer = exact_cnpj(row[issuer_field])
        certificate = (row["Codigo_Identificacao_Certificado"] or "").strip()
        try:
            filed_date = date.fromisoformat(row["Data_Referencia"] or "")
            version = int(row["Versao"] or "")
            if not issuer or not certificate or version < 1:
                raise ValueError("invalid filing identity")
        except ValueError:
            invalid += 1
            continue
        if filed_date > as_of:
            continue
        key = issuer, certificate
        filing = filed_date, version
        if key not in latest or filing > latest[key]:
            latest[key] = filing
        filed.append((key, filing, row))

    edges: dict[str, dict] = {}
    for (issuer, certificate), filing, row in filed:
        if filing != latest[(issuer, certificate)]:
            continue
        cnpj = exact_cnpj(row["CNPJ"])
        role = ROLES.get(row["Tipo"])
        if not cnpj or not role:
            invalid += 1
            continue
        encoded = json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        edges[digest] = {
            "edge_type": role,
            "cnpj": cnpj,
            "cnpj_root": cnpj[:8],
            "counterparty_cnpj": issuer,
            "counterparty_root": issuer[:8],
            "instrument_type": instrument_type,
            "instrument_code": certificate,
            "source_date": filing[0],
            "source_version": filing[1],
            "source_url": source_url,
            "source_member": source_member,
            "row_sha256": digest,
            "raw": {"source_row": row},
        }
    return list(edges.values()), invalid

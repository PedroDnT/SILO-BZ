import csv
import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from src.parsers.cri_party_evidence import load_party_evidence

MEMBER = "inf_mensal_cri_cedente_devedor_2026.csv"
ISSUER = "02773542000122"
CERT = "BRRBRACIR168"
SOURCE = {
    "CNPJ_Emissora": "02.773.542/0001-22", "Codigo_Identificacao_Certificado": CERT,
    "Data_Referencia": "2026-01-01", "Versao": "1", "Tipo": "Devedor",
    "CNPJ": "39.493.510/0001-83", "Percentual": "25.00",
}


def archive(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "cri.zip"
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=SOURCE, delimiter=";")
    writer.writeheader()
    writer.writerows(rows)
    with ZipFile(path, "w") as output:
        output.writestr(MEMBER, text.getvalue().encode("latin-1"))
    return path


def test_exact_roles_preserve_every_filed_revision_and_reject_private_rows(tmp_path):
    rows = [
        SOURCE, SOURCE, {**SOURCE, "Versao": "2", "Tipo": "Cedente"},
        {**SOURCE, "Data_Referencia": "2026-02-01"},
        {**SOURCE, "CNPJ": "123.456.789-01"}, {**SOURCE, "Tipo": "Avalista"},
        {**SOURCE, "Data_Referencia": "2026-02-30"}, {**SOURCE, "Versao": "-1"},
        {**SOURCE, "Percentual": "pessoa física"},
        {**SOURCE, "Data_Referencia": "2025-12-01"},
        {**SOURCE, "CNPJ_Emissora": "39.493.510/0001-83"},
        {**SOURCE, "Codigo_Identificacao_Certificado": "other", "CNPJ": ""},
    ]
    result, rejected = load_party_evidence(archive(tmp_path, rows), {(ISSUER, CERT)})
    assert rejected == 6
    assert [
        (r["record_number"], r["source_date"], r["source_version"], r["edge_type"])
        for r in result
    ] == [
        (1, "2026-01-01", 1, "underlying_debtor"), (3, "2026-01-01", 2, "underlying_cedente"),
        (4, "2026-02-01", 1, "underlying_debtor"),
    ]
    assert len({r["row_sha256"] for r in result}) == 3
    assert all(r["counterparty_cnpj"] == ISSUER and r["cnpj"] == "39493510000183" for r in result)
    assert result[0]["raw"] == {"source_row": SOURCE}
    assert result[0]["source_member"] == MEMBER
    assert result[0]["source_url"].endswith("/inf_mensal_cri_2026.zip")
    assert len(result[0]["archive_sha256"]) == 64
    assert "123.456.789-01" not in json.dumps(result)


def test_unknown_columns_fail_before_export(tmp_path):
    path = tmp_path / "cri.zip"
    with ZipFile(path, "w") as output:
        output.writestr(MEMBER, ";".join([*SOURCE, "Nome_Pessoa"]) + "\n")
    with pytest.raises(ValueError, match="columns"):
        load_party_evidence(path, {(ISSUER, CERT)})


def test_unrelated_corporates_do_not_count_as_rejections(tmp_path):
    assert load_party_evidence(archive(tmp_path, [SOURCE]), {(ISSUER, "another")}) == ([], 0)


def test_class_and_party_members_must_share_reporting_year(tmp_path):
    import hashlib

    path = archive(tmp_path, [SOURCE])
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    wrong_year = "https://dados.cvm.gov.br/dados/SECURIT/DOC/INF_MENSAL_CRI/DADOS/inf_mensal_cri_2025.zip"
    with pytest.raises(ValueError, match="reporting year"):
        load_party_evidence(path, set(), expected_archive=(sha, wrong_year))

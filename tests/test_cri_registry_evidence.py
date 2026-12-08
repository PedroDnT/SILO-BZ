import csv
import hashlib
import io
from zipfile import ZipFile

import pytest

from src.parsers.cri_registry_evidence import load_cri_registry

MEMBER = "inf_mensal_cri_classe_2026.csv"
CODE = "25L3104624"
FIELDS = (
    "CNPJ_Emissora", "Codigo_Identificacao_Certificado", "Data_Referencia",
    "Versao", "Classe", "Numero_Serie", "Codigo_CETIP", "Codigo_ISIN", "Observacao",
)


def original(**updates):
    return {
        **dict(zip(FIELDS, (
            "02.773.542/0001-22", "BRRBRACIR168", "2026-01-01", "1",
            "Sênior", "1", CODE, "BRRBRACIR168", '  "Janeiro/2026',
        ), strict=True)),
        **updates,
    }


def archive(tmp_path, rows):
    path = tmp_path / "filings.zip"
    content = io.StringIO(newline="")
    writer = csv.DictWriter(content, fieldnames=FIELDS, delimiter=";", quoting=csv.QUOTE_NONE,
                            quotechar=None)
    writer.writeheader()
    writer.writerows(rows)
    with ZipFile(path, "w") as output:
        output.writestr(MEMBER, content.getvalue().encode("latin-1"))
    return path


def test_exact_join_keeps_source_proof_and_latest_supporting_reference(tmp_path):
    first = original(Observacao='"Janeiro/2026')
    last = original(Data_Referencia="2026-09-01", Versao="3")
    path = archive(tmp_path, [first, last, original(Data_Referencia="2026-09-01")])
    index = load_cri_registry(path, {CODE, "22A1234567"})
    match = index.lookup(CODE)
    assert match["status"] == "matched"
    assert match["matched_records"] == 3
    proof, = match["evidence"]
    assert proof["raw"] == last
    assert proof["isin"] == last["Codigo_ISIN"]
    assert proof["record_number"] == 2
    assert proof["reference_date"] == "2026-09-01" and proof["version"] == 3
    assert proof["source_member"] == MEMBER
    assert proof["issuer_cnpj"] == "02773542000122"
    assert proof["archive_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert proof["source_url"].endswith("/inf_mensal_cri_2026.zip")
    assert index.lookup("22A1234567")["status"] == "unmatched"
    with pytest.raises(ValueError):
        index.lookup("22B7654321")  # not searched


def test_conflicting_identity_does_not_resolve_to_latest(tmp_path):
    path = archive(tmp_path, [original(), original(Numero_Serie="2", Versao="2")])
    match = load_cri_registry(path, {CODE}).lookup(CODE)
    assert match["status"] == "ambiguous"
    assert [row["series"] for row in match["evidence"]] == ["1", "2"]


@pytest.mark.parametrize("bad", [
    {"Codigo_ISIN": "BRRBRACIR167"}, {"Codigo_Identificacao_Certificado": ""},
    {"CNPJ_Emissora": "00000000000000"}, {"Versao": "0"},
    {"Data_Referencia": "2025-12-01"}, {"Data_Referencia": "2026-02-31"},
])
def test_incomplete_rows_block_acceptance(tmp_path, bad):
    index = load_cri_registry(archive(tmp_path, [original(), original(**bad)]), {CODE})
    assert index.lookup(CODE)["status"] == "incomplete"
    assert index.lookup(CODE)["invalid_records"] == 1


def test_rejects_ragged_file_instead_of_claiming_coverage(tmp_path):
    path = tmp_path / "incomplete.zip"
    with ZipFile(path, "w") as output:
        output.writestr(MEMBER, ";".join(FIELDS) + "\ninvalid;incomplete row\n")
    with pytest.raises(ValueError, match="width"):
        load_cri_registry(path, {CODE})


def test_empty_scope_still_certifies_archive_bytes(tmp_path):
    path = archive(tmp_path, [original()])
    index = load_cri_registry(path, set())
    assert index.archive_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert index.records_scanned == 1


def test_quoted_key_fails_closed(tmp_path):
    path = archive(tmp_path, [original(Codigo_CETIP='"25L3104624"')])
    with pytest.raises(ValueError, match="quoted CRI identity"):
        load_cri_registry(path, {CODE})


def test_ambiguous_registry_member_is_rejected(tmp_path):
    path = tmp_path / "two_years.zip"
    with ZipFile(path, "w") as output:
        for year in (2025, 2026):
            output.writestr(f"inf_mensal_cri_classe_{year}.csv", "")
    with pytest.raises(ValueError, match="exactly one"):
        load_cri_registry(path, {CODE})

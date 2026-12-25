"""Seven more FRE governance members (#1471): committees, pay detail, ties.

The behaviour every member shares (idempotent re-read, required columns,
wrong-year file, landing rows, birth date) is parametrized over
``gov.MEMBERS`` in test_cia_fre_governance and its _pii sibling. This file
holds what is specific to these seven.

Fixtures: the four pay members are GP Investments' rows of
fre_cia_aberta_2025.zip (document 151564 v2; Observacao cut to 100
characters). The committee, family and subordination files have the real
header and made-up rows only: fictitious companies, "PESSOA TESTE" names,
made-up CPFs and birth dates.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.fetchers.cvm_config import dataset_config
from src.pipeline import ingest_fre_governance as gov
from tests.test_cia_fre_governance import F4_MEMBERS, FIXTURES, GP, _ddl_columns, _ingest, _rows, store  # noqa: F401

NEW = tuple(gov.MEMBERS)[4:11]
COM, FAIXA, VAR, ACAO, ENT, FAM, SUB = NEW
UM = "22333444000181"
DOIS = "11444777000161"
MIGRATION = Path("src/store/migrations/112_cvm_fre_governance_more.sql")



def _parse(doc_type, rows=None):
    return gov.parse_fre_member(gov.MEMBERS[doc_type], rows or _rows(doc_type), doc_type)


# ---------------------------------------------------------------------------
# Typed values
# ---------------------------------------------------------------------------

def test_committee_members():
    parsed = _parse(COM)
    assert [(r["cnpj_companhia"], r["ordinal"]) for r in parsed.records] == [
        (UM, 1), (UM, 2), (UM, 3), (UM, 4), (DOIS, 1)]
    first = parsed.records[0]
    assert (first["id_documento"], first["versao"]) == (900001, 3)
    assert first["tipo_comite"] == "Comitê de Auditoria"
    assert first["cargo_ocupado"] == "Presidente do Comitê"
    assert first["data_eleicao"] == date(2025, 4, 30)
    assert first["numero_mandatos_consecutivos"] == Decimal("2")
    assert first["pct_participacao_reunioes"] == Decimal("100.00")
    # A valid CPF is stored; a passport number is NULL and counted; a blank is only NULL.
    assert [r["cpf"] for r in parsed.records] == [
        "12345678909", "12345678909", None, None, "98765432100"]
    assert parsed.drops == {"cpf_invalid_cpf": 1}
    assert not any("nascimento" in k for r in parsed.records for k in r)


@pytest.mark.parametrize("doc_type, row, expected", [
    (FAIXA, 0, {"numero_membros": "5.00", "valor_maior_remuneracao": "8173277.00",
                "valor_menor_remuneracao": "215147.00", "valor_medio_remuneracao": "4395257.00"}),
    (VAR, 1, {"qt_total_membros": "4.00", "bonus_valor_efetivo": "6964764.00",
              "participacao_valor_efetivo": "0.00"}),
    (ACAO, 0, {"qt_membros_remunerados": "1.00", "diluicao_potencial": "0.000000",
               "preco_medio_opcoes_em_aberto": "5.74", "preco_medio_opcoes_exercidas": "0.00"}),
    (ENT, 0, {"qt_acoes": "99058", "preco_medio_aquisicao": "1.21", "preco_medio_mercado": "1.21",
              "valor_diferenca_aquisicao_mercado": "0.00"}),
])
def test_pay_rows(doc_type, row, expected):
    parsed = _parse(doc_type)
    assert not parsed.drops and parsed.kept_docs == {(GP, 151564, 2)}
    assert [r["ordinal"] for r in parsed.records] == list(range(1, len(parsed.records) + 1))
    r = parsed.records[row]
    assert r["orgao_administracao"] in ("Diretoria Estatutária", "Conselho de Administração")
    assert isinstance(r["data_fim_exercicio_social"], date)
    assert {k: r[k] for k in expected} == {k: Decimal(v) for k, v in expected.items()}


def test_family_ties_split_cpfs_and_issuer_cnpjs():
    parsed = _parse(FAM)
    docs = [(r["cpf_administrador"], r["cnpj_emissor"], r["cpf_pessoa_relacionada"],
             r["cnpj_emissor_pessoa_relacionada"]) for r in parsed.records]
    assert docs == [
        ("12345678909", UM, "98765432100", DOIS),
        ("12345678909", UM, None, None),       # 14 digits in the CPF cell; CNPJ 00.000.000/0000-00
        (None, UM, "11144477735", None),       # blank cells
        ("22233344405", DOIS, None, DOIS),     # bad CPF check digits
    ]
    assert parsed.drops == {"cpf_pessoa_relacionada_invalid_cpf": 2,
                            "cnpj_emissor_pessoa_relacionada_invalid_cnpj": 1}
    assert parsed.records[0]["tipo_parentesco"] == "Irmão ou Irmã (1º grau por consangüinidade)"


def test_a_cpf_in_an_issuer_cnpj_cell_is_never_stored():
    rows = _rows(FAM)
    rows[0] = dict(rows[0], CNPJ_Emissor="123.456.789-09")  # test-only
    parsed = _parse(FAM, rows)
    assert parsed.records[0]["cnpj_emissor"] is None
    assert parsed.drops["cnpj_emissor_withheld_person_document"] == 1


def test_subordination_ties_split_the_document_by_person_type():
    parsed = _parse(SUB)
    docs = [(r["cpf_administrador"], r["tipo_pessoa_relacionada"], r["cnpj_pessoa_relacionada"],
             r["cpf_pessoa_relacionada"]) for r in parsed.records]
    assert docs == [
        ("12345678909", "PJ", DOIS, None),
        ("12345678909", "PJ", None, None),     # 00.000.000/0000-00
        (None, "PF", None, "11144477735"),
        (None, "PF", None, None),              # passport; 14 digits under PF
        ("22233344405", None, None, None),     # no related person filed
    ]
    assert parsed.drops == {"cnpj_pessoa_relacionada_invalid_cnpj": 1,
                            "cpf_administrador_invalid_cpf": 1,
                            "cpf_pessoa_relacionada_invalid_cpf": 1}
    assert parsed.records[0]["categoria_pessoa_relacionada"] == "Controlada Direta"
    assert parsed.records[0]["data_inicio_exercicio_social"] == date(2024, 1, 1)


@pytest.mark.parametrize("token", ["-", "N/A", "NÃO INFORMADO", "1.234,5", "2025-02-30"])
@pytest.mark.parametrize("doc_type", NEW)
def test_a_placeholder_in_any_number_or_date_is_dropped_and_counted(doc_type, token):
    fm = gov.MEMBERS[doc_type]
    whole = len(_parse(doc_type).records)
    for col in fm.NUMBERS + fm.DATES:
        rows = _rows(doc_type)
        rows[0] = dict(rows[0], **{fm.FIELD_MAP[col][0][0]: token})
        parsed = _parse(doc_type, rows)
        assert parsed.drops[f"invalid_{col}"] == 1
        assert len(parsed.records) == whole - 1


# ---------------------------------------------------------------------------
# Quotes: the source does not quote, so a lone quote is text
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type, column, text", [
    (COM, "experiencia_profissional", '"Atuou como diretora de empresa fictícia.'),
    (FAM, "observacao", '"Grupo controlador fictício'),
])
def test_a_lone_quote_does_not_swallow_the_rows_after_it(doc_type, column, text):
    ds = dataset_config.get_dataset_config("cia_aberta", doc_type)
    assert ds["quote_none"] is True
    lines = (FIXTURES / f"fre_cia_aberta_{doc_type[4:]}_2025.csv").read_text(encoding="utf-8").splitlines()
    parsed = _parse(doc_type)
    assert len(parsed.records) == len(lines) - 1
    assert text in [r[column] for r in parsed.records]


def test_every_new_member_reads_without_quoting():
    for doc_type in NEW:
        assert dataset_config.get_dataset_config("cia_aberta", doc_type)["quote_none"] is True


# ---------------------------------------------------------------------------
# A stored document is never overwritten by position
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type", NEW)
def test_a_stored_document_with_a_dropped_row_is_left_as_stored(store, doc_type):  # noqa: F811
    _ingest(doc_type)
    table = gov.MEMBERS[doc_type].TABLE
    before = dict(store.tables[table])
    rows = _rows(doc_type)
    rows[0], rows[1] = rows[1], rows[0]
    # Test-only: a reordered re-read in which one row is short.
    rows[2] = dict(rows[2], **{gov.RAGGED_ROW: True})
    stats = {"rows_deleted": 0}
    _ingest(doc_type, rows, stats=stats)
    assert store.tables[table] == before
    assert stats["rows_deleted"] == 0


# ---------------------------------------------------------------------------
# Schema and wiring
# ---------------------------------------------------------------------------

def test_migration_112_and_schema_agree_with_the_parsed_records():
    mig = MIGRATION.read_text(encoding="utf-8")
    schema = Path("src/store/schema.sql").read_text(encoding="utf-8")
    assert mig.split("BEGIN;\n", 1)[1].rsplit("COMMIT;", 1)[0].strip() in schema
    assert mig.startswith("--") and mig.rstrip().endswith("COMMIT;")
    assert "GRANT " not in mig
    revoke = mig.split("REVOKE ALL ON ", 1)[1].split(" FROM PUBLIC;", 1)[0]
    clients = mig.split("ARRAY[", 1)[1].split("]", 1)[0]
    for doc_type in NEW:
        fm = gov.MEMBERS[doc_type]
        assert _ddl_columns(mig, fm.TABLE) == set(gov.stored_columns(fm)) | {"fetched_at"}
        block = mig.split(f"CREATE TABLE IF NOT EXISTS {fm.TABLE} (", 1)[1].split("\n);", 1)[0]
        assert f"CONSTRAINT uq_{fm.TABLE} UNIQUE ({', '.join(fm.CONFLICT)})" in block
        for col in gov.document_columns(fm):
            n = 11 if col.startswith("cpf") else 14
            assert re.search(rf"^    {col} +TEXT +CHECK \({col} ~ '\^\[0-9\]\{{{n}\}}\$'\)", block, re.M)
        assert f"ALTER TABLE {fm.TABLE} ENABLE ROW LEVEL SECURITY" in mig
        assert f"idx_{fm.TABLE}_ref" in mig
        assert fm.TABLE in revoke and f"'{fm.TABLE}'" in clients


def test_the_2023_members_get_no_task_before_2023():
    from src.pipeline.cvm_pipeline import CVMIngestor

    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor.ingest_cia_fre_governance = lambda doc_type, year: None
    late = {VAR, ACAO, ENT}

    def slices(year):
        found = [t.description.split("/")[1].split()[0]
                 for t in ingestor._cia_fre_governance_tasks([year])]
        return [m for m in found if m in F4_MEMBERS + NEW]

    assert slices(2009) == []
    assert slices(2010) == slices(2022) == [m for m in F4_MEMBERS + NEW if m not in late]
    assert slices(2023) == list(F4_MEMBERS + NEW)
    assert {m for m in gov.MEMBERS if gov.first_year(m) == 2023} == late
    assert all(gov.first_year(m) == 2010 for m in F4_MEMBERS)

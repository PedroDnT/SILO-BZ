"""No CPF and no birth date in the FRE governance tables (#1458, F4 AC2).

The fixtures (tests/fixtures/cia_fre_governance, trimmed from the 2025 FRE
archive) carry the source's CPF and Data_Nascimento columns, with made-up
values: 123.456.789-09, 987.654.321-00, 111.444.777-35, 222.333.444-05,
555.666.777-80, 333.222.111-00, 444.555.666-77, 666.777.888-99 and the birth
date 1950-01-01. The test-only
cells below (a CPF inside free text, an 11-digit quantity, a PF with 14
digits) are labelled where they are built. Every stored value of every
table is scanned.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from src.pipeline import ingest_fre_governance as gov
from tests.test_cia_fre_governance import ADM, FILES, FIXTURES, POS, REM, TPR, _rows, store  # noqa: F401

_CPF = re.compile(r"(?<!\d)(\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)")
_ANY_CPF = gov._CPF_RE
_BIRTH = date(1950, 1, 1)


def _fixture_cpfs() -> set[str]:
    found: set[str] = set()
    for name in FILES.values():
        found.update(_CPF.findall((FIXTURES / name).read_text(encoding="utf-8")))
    return found


def _stored_values(s):
    for table in s.tables.values():
        for row in table.values():
            for column, value in row.items():
                yield column, value


def _ingest_all(s, overrides=None):
    for doc_type in gov.MEMBERS:
        rows = (overrides or {}).get(doc_type) or _rows(doc_type)
        gov.ingest_fre_member(object(), doc_type, rows, 2025)


def test_the_fixtures_do_carry_cpfs_and_birth_dates():
    # Otherwise the scan below would prove nothing.
    assert len(_fixture_cpfs()) >= 6
    adm = _rows(ADM)
    assert all(r["CPF"] for r in adm) and all(r["Data_Nascimento"] == "1950-01-01" for r in adm)
    assert any(r["Tipo_Pessoa_Acionista"] == "PF" and r["CPF_CNPJ_Acionista"] for r in _rows(POS))


def test_no_stored_value_is_a_cpf_or_a_birth_date(store):
    _ingest_all(store)
    cpfs = _fixture_cpfs()
    digits = {re.sub(r"\D", "", c) for c in cpfs}
    assert store.tables, "nothing was stored"
    for column, value in _stored_values(store):
        assert value != _BIRTH, column
        text = str(value)
        assert not any(c in text for c in cpfs), column
        assert re.sub(r"\D", "", text) not in digits, column
        if isinstance(value, str):
            assert not _CPF.search(value) and not _ANY_CPF.search(value), (column, value)


@pytest.mark.parametrize("doc_type", list(gov.MEMBERS))
def test_no_column_holds_a_cpf_or_a_birth_date(doc_type):
    fm = gov.MEMBERS[doc_type]
    for column in gov.stored_columns(fm):
        assert "cpf" not in column and "nascimento" not in column, column
    mig = Path("src/store/migrations/110_cvm_fre_governance.sql").read_text(encoding="utf-8")
    block = mig.split(f"CREATE TABLE IF NOT EXISTS {fm.TABLE} (", 1)[1].split("\n);", 1)[0]
    assert "cpf" not in block.lower() and "nascimento" not in block.lower()


def test_the_directors_cpf_and_birth_date_are_not_mapped():
    fm = gov.MEMBERS[ADM]
    sources = {src for srcs, _t in fm.FIELD_MAP.values() for src in srcs}
    assert {"CPF", "Data_Nascimento"} == set(fm.EXCLUDED)
    assert not sources & set(fm.EXCLUDED)


def test_a_person_document_is_withheld_and_counted():
    parsed = gov.parse_fre_member(gov.MEMBERS[POS], _rows(POS), POS)
    by_id = {r["id_acionista"]: r for r in parsed.records}
    # PF shareholders: the CPF is gone, the name and the position stay.
    assert by_id[7781034]["cnpj_acionista"] is None
    assert by_id[7781034]["acionista"] == "ANTONIO CARLOS AUGUSTO RIBEIRO BONCHRISTIANO"
    assert parsed.drops["cnpj_acionista_withheld_person_document"] == 3
    # A legal entity's CNPJ with valid check digits is kept; "00.000.000/0000-00" is not.
    assert by_id[8010164]["cnpj_acionista"] == "10234348000105"
    assert by_id[7781033]["cnpj_acionista"] is None
    assert parsed.drops["cnpj_acionista_invalid_cnpj"] == 1
    for r in parsed.records:
        assert not any(k.endswith("_doc") for k in r)


@pytest.mark.parametrize("tipo, value, stored", [
    ("PJ", "52.248.898/0001-15", "52248898000115"),
    ("pj", "52248898000115", "52248898000115"),
    ("PJ", "123.456.789-09", None),        # test-only: a CPF filed under PJ
    ("PF", "52.248.898/0001-15", None),    # test-only: 14 digits filed under PF
    ("", "52.248.898/0001-15", None),      # no person type: not kept
    ("PJ", "248.898/0001-15", None),       # never padded into a CNPJ
    ("PJ", "00.000.000/0000-00", None),
])
def test_only_a_legal_entity_cnpj_is_kept(tipo, value, stored):
    assert gov._legal_entity_cnpj(tipo, value)[0] == stored


def test_a_cpf_in_free_text_is_withheld_and_the_row_kept():
    rows = _rows(ADM)
    # Test-only cells: a formatted and a bare CPF-shaped number in free text.
    rows[0] = dict(rows[0], Experiencia_Profissional="Conselheiro, CPF 123.456.789-09.")
    rows[1] = dict(rows[1], Outro_Cargo_Funcao="Inscrito sob 12345678909 no cadastro")
    parsed = gov.parse_fre_member(gov.MEMBERS[ADM], rows, ADM)
    assert len(parsed.records) == 5
    assert parsed.records[0]["experiencia_profissional"] is None
    assert parsed.records[0]["nome"] == "FERSEN LAMAS LAMBRANHO"
    assert parsed.records[1]["outro_cargo_funcao"] is None
    assert parsed.drops["experiencia_profissional_withheld_cpf"] == 1
    assert parsed.drops["outro_cargo_funcao_withheld_cpf"] == 1


@pytest.mark.parametrize("text", [
    "CPF 123.456.789-09.", "CPF. 123.456.789-09", "CPF/ 123.456.789-09", "Nº. 123456789-09", "2024 123.456.789-09", "ano 2024 12345678909", "123.456.789-09/987.654.321-00",
    "CPFs 123.456.789-09, 987.654.321-00", "123.456.789-09;98765432100", "12345678909,98765432100",
    "123.456.789-09,987.654.321-00", "CPF 123.456.789-09,1º titular", "CPF 12345678909,1º titular", "CPF 12345678909.1º titular", "CPF 123.456.78909,1º titular",
    "12345678909.45", "R$ 12345678909,00",
    "12754848812,45",
    "12345678909", "inscrito 123456789-09", "123.456.78909",
    "123 456 789 09", "(123.456.789-09)", "CPF:-123.456.789-09", "CPF 123456789-09, sócio",
])
def test_every_way_of_writing_a_cpf_is_caught(text):  # test-only strings
    assert gov._CPF_RE.search(text)


@pytest.mark.parametrize("text", [
    "52.248.898/0001-15", "52248898000115", "R$ 123.456.789,00", "1.234.567.890",
    "123.456.789.012,34", "9876543210", "123456789012", "Tel (11) 98765-4321",
    "2024-01-15", "processo 0001234-56.2020.8.26.0100", "185262177.23",
    "R$103.626.000.00",
])
def test_a_cnpj_amount_or_date_is_not_a_cpf(text):  # test-only strings
    assert not gov._CPF_RE.search(text)


def test_a_cpf_in_a_transaction_or_pay_note_is_withheld():
    tpr = _rows(TPR)
    tpr[2] = dict(tpr[2], Objeto_Contrato="Mútuo com 987.654.321-00")  # test-only
    rem = _rows(REM)
    rem[0] = dict(rem[0], Observacao="Diretor 98765432100")  # test-only
    p_tpr = gov.parse_fre_member(gov.MEMBERS[TPR], tpr, TPR)
    p_rem = gov.parse_fre_member(gov.MEMBERS[REM], rem, REM)
    assert p_tpr.drops["objeto_contrato_withheld_cpf"] == 1
    assert p_rem.records[0]["observacao"] is None
    assert len(p_rem.records) == 6


def test_numbers_are_never_scanned_as_cpf():
    rows = _rows(POS)
    # Test-only: an 11-digit share count is a number, not a CPF.
    rows[0] = dict(rows[0], Quantidade_Total_Acoes_Circulacao="12345678909")
    parsed = gov.parse_fre_member(gov.MEMBERS[POS], rows, POS)
    assert parsed.records[0]["qt_total_acoes"] == 12345678909
    assert "qt_total_acoes_withheld_cpf" not in parsed.drops


def test_cnpj_text_is_not_mistaken_for_a_cpf():
    rows = _rows(TPR)
    rows[2] = dict(rows[2], Parte_Relacionada="Fornecedor 52.248.898/0001-15 e 52248898000115")  # test-only
    parsed = gov.parse_fre_member(gov.MEMBERS[TPR], rows, TPR)
    assert "52.248.898/0001-15" in parsed.records[1]["parte_relacionada"]

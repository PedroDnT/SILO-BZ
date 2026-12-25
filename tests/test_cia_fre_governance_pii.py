"""CPF stored, birth date never, in the FRE governance tables (#1470).

Owner decision 2026-12-18: a natural person's CPF is stored, only as 11
digits with valid check digits (punctuation stripped, never padded); any
other value is NULL and counted. Data_Nascimento is never stored. Free text
is stored as published.

The fixtures (tests/fixtures/cia_fre_governance, trimmed from the 2025 FRE
archive) carry the source's CPF and Data_Nascimento columns, with made-up
values. Valid check digits: 123.456.789-09, 987.654.321-00, 111.444.777-35,
222.333.444-05. Invalid check digits: 333.222.111-00, 444.555.666-77,
666.777.888-99, 555.666.777-80. Birth date: 1950-01-01. The test-only cells
below are labelled where they are built.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from src.parsers.streaming import RAGGED_ROW
from src.pipeline import ingest_fre_governance as gov
from tests.test_cia_fre_governance import ADM, POS, REM, TPR, _rows, store  # noqa: F401

_BIRTH = date(1950, 1, 1)
_MIGRATIONS = ("110_cvm_fre_governance.sql", "111_fre_cpf.sql", "112_cvm_fre_governance_more.sql",
               "113_cvm_fre_capital_holdings.sql", "114_cvm_fre_auditors.sql")
_BIRTH_COL = re.compile(
    r"(^\s+|ADD COLUMN (IF NOT EXISTS )?)\w*(nascimento|birth)\w*\s+(TEXT|DATE)", re.I | re.M
)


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
    # Otherwise the checks below would prove nothing.
    adm = _rows(ADM)
    assert all(r["CPF"] for r in adm) and all(r["Data_Nascimento"] == "1950-01-01" for r in adm)
    assert any(r["Tipo_Pessoa_Acionista"] == "PF" and r["CPF_CNPJ_Acionista"] for r in _rows(POS))


# ---------------------------------------------------------------------------
# Birth date: never stored
# ---------------------------------------------------------------------------

def test_no_stored_value_is_a_birth_date(store):
    _ingest_all(store)
    assert store.tables, "nothing was stored"
    for column, value in _stored_values(store):
        assert value != _BIRTH and value != "1950-01-01", column


@pytest.mark.parametrize("doc_type", list(gov.MEMBERS))
def test_no_column_holds_a_birth_date(doc_type):
    fm = gov.MEMBERS[doc_type]
    for column in gov.stored_columns(fm):
        assert "nascimento" not in column and "birth" not in column, column
    sqls = [Path("src/store/migrations", n).read_text(encoding="utf-8") for n in _MIGRATIONS]
    sqls.append(Path("src/store/schema.sql").read_text(encoding="utf-8"))
    for sql in sqls:
        # No column definition, in CREATE TABLE or ADD COLUMN, names a birth date.
        assert not _BIRTH_COL.search(sql)


def test_the_directors_birth_date_is_not_mapped_and_cpf_is():
    fm = gov.MEMBERS[ADM]
    sources = {src for srcs, _t in fm.FIELD_MAP.values() for src in srcs}
    assert fm.EXCLUDED == ("Data_Nascimento",)
    assert not sources & set(fm.EXCLUDED)
    assert fm.FIELD_MAP["cpf_doc"] == (["CPF"], "verbatim_text")  # never "cnpj": no padding


# ---------------------------------------------------------------------------
# CPF: valid ones stored, invalid ones NULL and counted
# ---------------------------------------------------------------------------

def test_the_directors_valid_cpfs_are_stored_and_invalid_ones_counted():
    parsed = gov.parse_fre_member(gov.MEMBERS[ADM], _rows(ADM), ADM)
    assert [r["cpf"] for r in parsed.records] == ["98765432100", "12345678909", None, None, None]
    assert parsed.drops["cpf_invalid_cpf"] == 3
    assert len(parsed.records) == 5  # the row stays, only the cell is NULL


def test_a_shareholders_document_is_split_by_person_type():
    parsed = gov.parse_fre_member(gov.MEMBERS[POS], _rows(POS), POS)
    by_id = {r["id_acionista"]: r for r in parsed.records}
    # PF shareholders: CPF stored, no CNPJ; the name and the position stay.
    assert by_id[7781034]["cpf_acionista"] == "12345678909"
    assert by_id[7781034]["cnpj_acionista"] is None
    assert by_id[7781034]["acionista"] == "ANTONIO CARLOS AUGUSTO RIBEIRO BONCHRISTIANO"
    assert by_id[7781035]["cpf_acionista"] == "98765432100"
    assert by_id[8010163]["cpf_acionista"] == "22233344405"
    # PF representative: valid stored, invalid check digits NULL and counted.
    assert by_id[8010159]["cpf_representante_legal"] == "11144477735"
    assert by_id[8010164]["cpf_representante_legal"] is None
    assert parsed.drops["cpf_representante_legal_invalid_cpf"] == 1
    # A legal entity's CNPJ with valid check digits is kept; "00.000.000/0000-00" is not.
    assert by_id[8010164]["cnpj_acionista"] == "10234348000105"
    assert by_id[8010164]["cpf_acionista"] is None
    assert by_id[7781033]["cnpj_acionista"] is None
    assert parsed.drops["cnpj_acionista_invalid_cnpj"] == 1
    assert "cnpj_acionista_withheld_person_document" not in parsed.drops
    for r in parsed.records:
        assert not any(k.endswith("_doc") for k in r)


def test_a_related_partys_cpf_is_stored_only_when_valid():
    rows = _rows(TPR)
    # Test-only cells: a PF with a valid CPF, a PF with a bad one, a PJ with a CNPJ.
    whole = [i for i, r in enumerate(rows) if not r.get(RAGGED_ROW)][:3]
    for i, (name, tipo, doc) in zip(whole, [("PARTE A", "PF", "123.456.789-09"),
                                            ("PARTE B", "PF", "123.456.789-00"),
                                            ("PARTE C", "PJ", "52.248.898/0001-15")]):
        rows[i] = dict(rows[i], Parte_Relacionada=name, Tipo_Pessoa=tipo, Documento_Parte_Relacionada=doc)
    parsed = gov.parse_fre_member(gov.MEMBERS[TPR], rows, TPR)
    by_name = {r["parte_relacionada"]: (r["cpf_parte_relacionada"], r["cnpj_parte_relacionada"])
               for r in parsed.records}
    assert by_name["PARTE A"] == ("12345678909", None)
    assert by_name["PARTE B"] == (None, None)
    assert by_name["PARTE C"] == (None, "52248898000115")
    assert parsed.drops["cpf_parte_relacionada_invalid_cpf"] == 1


@pytest.mark.parametrize("tipo_col, tipo, value, expected", [
    # PF (or no person-type column): CPF only, 11 digits, valid check digits.
    ("t", "PF", "123.456.789-09", (None, "12345678909", None)),
    ("t", "pf", "12345678909", (None, "12345678909", None)),
    (None, None, "123 456 789 09", (None, "12345678909", None)),
    (None, None, "123456789-09", (None, "12345678909", None)),
    (None, None, "123.456.789-00", (None, None, "invalid_cpf")),       # bad check digits
    (None, None, "000.000.000-00", (None, None, "invalid_cpf")),       # placeholder
    (None, None, "11111111111", (None, None, "invalid_cpf")),          # repeated digit
    (None, None, "1234567890", (None, None, "invalid_cpf")),           # 10 digits: never padded
    (None, None, "23.456.789-09", (None, None, "invalid_cpf")),        # 10 digits, punctuated
    (None, None, "123456789090", (None, None, "invalid_cpf")),         # 12 digits
    (None, None, "123.456.789-09 (espólio)", (None, None, "invalid_cpf")),  # trailing text
    (None, None, "CPF 12345678909", (None, None, "invalid_cpf")),      # leading text
    (None, None, "123.456.789/09", (None, None, "invalid_cpf")),       # CNPJ punctuation
    ("t", "PF", "52.248.898/0001-15", (None, None, "invalid_cpf")),    # a CNPJ under PF
    # PJ: CNPJ only, as before.
    ("t", "PJ", "52.248.898/0001-15", ("52248898000115", None, None)),
    ("t", "pj", "52248898000115", ("52248898000115", None, None)),
    ("t", "PJ", "123.456.789-09", (None, None, "withheld_person_document")),  # a CPF under PJ
    ("t", "PJ", "248.898/0001-15", (None, None, "withheld_person_document")),  # never padded
    ("t", "PJ", "00.000.000/0000-00", (None, None, "invalid_cnpj")),
    # No person type: neither is stored.
    ("t", None, "123.456.789-09", (None, None, "withheld_person_document")),
    ("t", "", "52.248.898/0001-15", (None, None, "withheld_person_document")),
    # Empty cell: nothing stored, nothing counted.
    ("t", "PF", None, (None, None, None)),
    (None, None, None, (None, None, None)),
])
def test_split_document(tipo_col, tipo, value, expected):  # test-only strings
    assert gov.split_document(tipo_col, tipo, value) == expected


def test_a_drop_reason_never_carries_a_value():
    rows = _rows(ADM)
    rows[0] = dict(rows[0], CPF="123.456.789-00")  # test-only: bad check digits
    parsed = gov.parse_fre_member(gov.MEMBERS[ADM], rows, ADM)
    for reason in parsed.drops:
        assert not any(ch.isdigit() for ch in reason), reason


# ---------------------------------------------------------------------------
# Free text: stored as published
# ---------------------------------------------------------------------------

def test_free_text_is_stored_as_published():
    adm = _rows(ADM)
    # Test-only cells: a formatted and a bare CPF-shaped number in free text.
    adm[0] = dict(adm[0], Experiencia_Profissional="Conselheiro, CPF 123.456.789-09.")
    adm[1] = dict(adm[1], Outro_Cargo_Funcao="Inscrito sob 12345678909 no cadastro")
    p_adm = gov.parse_fre_member(gov.MEMBERS[ADM], adm, ADM)
    assert p_adm.records[0]["experiencia_profissional"] == "Conselheiro, CPF 123.456.789-09."
    assert p_adm.records[1]["outro_cargo_funcao"] == "Inscrito sob 12345678909 no cadastro"
    assert not any("withheld" in k for k in p_adm.drops)

    tpr = _rows(TPR)
    tpr[2] = dict(tpr[2], Objeto_Contrato="Mútuo com 987.654.321-00")  # test-only
    rem = _rows(REM)
    rem[0] = dict(rem[0], Observacao="Diretor 98765432100")  # test-only
    p_tpr = gov.parse_fre_member(gov.MEMBERS[TPR], tpr, TPR)
    p_rem = gov.parse_fre_member(gov.MEMBERS[REM], rem, REM)
    assert any(r["objeto_contrato"] == "Mútuo com 987.654.321-00" for r in p_tpr.records)
    assert p_rem.records[0]["observacao"] == "Diretor 98765432100"
    assert not any("withheld" in k for k in p_tpr.drops)
    assert not p_rem.drops


def test_numbers_stay_numbers():
    rows = _rows(POS)
    # Test-only: an 11-digit share count is a number, not a CPF.
    rows[0] = dict(rows[0], Quantidade_Total_Acoes_Circulacao="12345678909")
    parsed = gov.parse_fre_member(gov.MEMBERS[POS], rows, POS)
    assert parsed.records[0]["qt_total_acoes"] == 12345678909


def test_the_withholding_pattern_is_gone():
    assert not hasattr(gov, "_CPF_RE")
    assert not hasattr(gov, "text_columns")


# ---------------------------------------------------------------------------
# Landing tables: no client grant
# ---------------------------------------------------------------------------

def test_migration_111_grants_nothing_and_types_cpf_as_text():
    sql = Path("src/store/migrations/111_fre_cpf.sql").read_text(encoding="utf-8")
    assert "GRANT" not in sql.upper().replace("NO CLIENT GRANT", "")
    for col in ("cpf", "cpf_acionista", "cpf_acionista_relacionado",
                "cpf_representante_legal", "cpf_parte_relacionada"):
        assert f"ADD COLUMN IF NOT EXISTS {col} TEXT CHECK ({col} ~ '^[0-9]{{11}}$')" in sql

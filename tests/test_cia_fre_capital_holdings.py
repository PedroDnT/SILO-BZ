"""Eight FRE capital and holdings members (#1472): stakes, share classes, foreign issues.

The behaviour every member shares (idempotent re-read, required columns,
wrong-year file, landing rows, birth date) is parametrized over
``gov.MEMBERS`` in test_cia_fre_governance and its _pii sibling. This file
holds what is specific to these eight.

Fixtures: rows of fre_cia_aberta_2025.zip, cells cut to 100 characters. They
name listed companies only. The participacao_sociedade file has the real
header and made-up rows only (fictitious companies and documents), because an
invested company can carry a person's name.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.fetchers.cvm_config import dataset_config
from src.pipeline import ingest_fre_governance as gov
from tests.test_cia_fre_governance import FIXTURES, _ddl_columns, _ingest, _rows, store  # noqa: F401

NEW = tuple(gov.MEMBERS)[11:19]
PART, POS_CL, CAP_CL, CONV, DIST_CL, EXT, MERC, TIT = NEW
ORDINAL = NEW[1:]
UM = "22333444000181"
DOIS = "11444777000161"
MIGRATION = Path("src/store/migrations/113_cvm_fre_capital_holdings.sql")


def _parse(doc_type, rows=None):
    return gov.parse_fre_member(gov.MEMBERS[doc_type], rows or _rows(doc_type), doc_type)


# ---------------------------------------------------------------------------
# Typed values
# ---------------------------------------------------------------------------

def test_stakes_key_on_id_sociedade_and_store_valid_cnpjs_only():
    parsed = _parse(PART)
    assert [(r["cnpj_companhia"], r["id_sociedade"], r["cnpj_sociedade"]) for r in parsed.records] == [
        (UM, 800001, DOIS),
        (UM, 800002, None),   # 00000000000000
        (UM, 800003, None),   # 11 digits, a valid CPF: never stored, never padded
        (UM, 800004, None),   # "NA"
        (DOIS, 800005, UM),
    ]
    assert parsed.drops == {"cnpj_sociedade_invalid_cnpj": 1,
                            "cnpj_sociedade_withheld_person_document": 2}
    first = parsed.records[0]
    assert first["cd_cvm"] == "1234"  # filed as 001234
    assert first["pct_participacao_emissor"] == Decimal("99.990000")
    assert first["valor_contabil"] == Decimal("-2500.50")
    assert first["data_valor_contabil"] == date(2025, 12, 31)
    assert parsed.records[2]["valor_mercado"] is None
    assert not any("ordinal" in r or "12345678909" in map(str, r.values()) for r in parsed.records)


@pytest.mark.parametrize("doc_type, row, expected", [
    (POS_CL, 1, {"id_acionista": 8180952, "tipo_classe_acao": "Preferencial Classe D",
                 "qt_acoes": Decimal("5962"), "pct_acoes": Decimal("25.589000")}),
    (CAP_CL, 2, {"id_capital_social": 345981, "tipo_classe_acao": "Ordinária Classe A",
                 "qt_acoes": Decimal("628487690")}),
    (CONV, 0, {"id_capital_social": 342289, "titulo_conversivel": "Bônus de Subscrição - Série 02"}),
    (DIST_CL, 1, {"sigla_classe_acao": "PNB", "classe_acao": "Preferencial Classe B",
                  "qt_acoes_circulacao": Decimal("266311915"),
                  "pct_acoes_circulacao": Decimal("95.131000")}),
    (EXT, 0, {"valor_mobiliario": "Debêntures", "data_emissao": date(2017, 9, 19),
              "data_vencimento": date(2027, 9, 19), "quantidade": Decimal("500000000"),
              "valor_nominal": Decimal("2420650000.00"), "saldo_devedor": Decimal("1395168314.91"),
              "restricao_circulacao": "S", "conversibilidade": None}),
    (MERC, 0, {"identificacao_valor_mobiliario": "KLBAY", "pais_negociacao": "Estados Unidos",
               "data_inicio_listagem": date(1994, 12, 1), "percentual": Decimal("0.080000"),
               "descricao_banco_depositario": "Bank Of New York Mellon"}),
    (TIT, 2, {"valor_mobiliario": "Debêntures", "qt_pessoa_fisica": Decimal("0"),
              "qt_pessoa_juridica": Decimal("0"), "qt_investidor": Decimal("2")}),
])
def test_ordinal_members(doc_type, row, expected):
    parsed = _parse(doc_type)
    assert not parsed.drops and len(parsed.records) == len(_rows(doc_type))
    r = parsed.records[row]
    assert r["ordinal"] == row + 1
    assert {k: r[k] for k in expected} == expected


def test_one_capital_row_keeps_all_its_classes_and_securities():
    for doc_type in (CAP_CL, CONV):
        ids = [r["id_capital_social"] for r in _parse(doc_type).records]
        assert len(set(ids)) < len(ids)


@pytest.mark.parametrize("token", ["-", "N/A", "NÃO INFORMADO", "1.234,5", "2025-02-30"])
@pytest.mark.parametrize("doc_type", NEW)
def test_a_placeholder_in_any_number_date_or_id_is_dropped_and_counted(doc_type, token):
    fm = gov.MEMBERS[doc_type]
    whole = len(_parse(doc_type).records)
    for col in fm.NUMBERS + fm.DATES + tuple(c for c in fm.INTEGERS if c != "id_documento"):
        rows = _rows(doc_type)
        rows[0] = dict(rows[0], **{fm.FIELD_MAP[col][0][0]: token})
        parsed = _parse(doc_type, rows)
        assert parsed.drops[f"invalid_{col}"] == 1
        assert len(parsed.records) == whole - 1


# ---------------------------------------------------------------------------
# Quotes: the source does not quote, so a lone quote is text
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type, column, start", [
    (PART, "descricao_atividades", '"Holding'),
    (EXT, "hipotese_calculo_resgate", '"Resgate Antecipado Facultativo'),
])
def test_a_lone_quote_does_not_swallow_the_rows_after_it(doc_type, column, start):
    lines = (FIXTURES / f"fre_cia_aberta_{doc_type[4:]}_2025.csv").read_text(encoding="utf-8").splitlines()
    parsed = _parse(doc_type)
    assert len(parsed.records) == len(lines) - 1
    assert any((r[column] or "").startswith(start) for r in parsed.records)


def test_every_new_member_reads_without_quoting():
    for doc_type in NEW:
        assert dataset_config.get_dataset_config("cia_aberta", doc_type)["quote_none"] is True


# ---------------------------------------------------------------------------
# A stored document is never overwritten by position
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("doc_type", ORDINAL)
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


def test_a_reordered_stake_keeps_its_id_and_a_dropped_one_is_not_deleted(store):  # noqa: F811
    _ingest(PART)
    table = gov.MEMBERS[PART].TABLE
    before = dict(store.tables[table])
    rows = _rows(PART)
    rows[0], rows[1] = rows[1], rows[0]
    rows[2] = dict(rows[2], Participacao_Emissor="N/A")  # test-only
    stats = {"rows_deleted": 0}
    _ingest(PART, rows, stats=stats)
    assert store.tables[table] == before
    assert stats["rows_deleted"] == 0


# ---------------------------------------------------------------------------
# Schema and wiring
# ---------------------------------------------------------------------------

def test_migration_113_and_schema_agree_with_the_parsed_records():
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
            assert re.search(rf"^    {col} +TEXT +CHECK \({col} ~ '\^\[0-9\]\{{14\}}\$'\)", block, re.M)
        assert f"ALTER TABLE {fm.TABLE} ENABLE ROW LEVEL SECURITY" in mig
        assert f"idx_{fm.TABLE}_ref" in mig
        assert re.search(rf"\b{fm.TABLE}\b", revoke) and f"'{fm.TABLE}'" in clients


def test_each_member_gets_its_tasks_from_its_first_year():
    from src.pipeline.cvm_pipeline import CVMIngestor

    ingestor = CVMIngestor.__new__(CVMIngestor)
    ingestor.ingest_cia_fre_governance = lambda doc_type, year: None

    def slices(year):
        found = [t.description.split("/")[1].split()[0]
                 for t in ingestor._cia_fre_governance_tasks([year])]
        return [m for m in found if m in NEW]

    since_2010 = [PART, POS_CL, CAP_CL, CONV, DIST_CL]
    assert slices(2009) == []
    assert slices(2010) == slices(2015) == since_2010
    assert slices(2016) == slices(2017) == since_2010 + [EXT]
    assert slices(2018) == since_2010 + [EXT, TIT]
    assert slices(2019) == list(NEW)

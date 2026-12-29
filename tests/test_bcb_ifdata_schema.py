"""F2.AC4: migration 108 (the spec's 104 was taken) and schema.sql define the same three IF.data tables."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "src/store/migrations/108_bcb_ifdata.sql"
SCHEMA = ROOT / "src/store/schema.sql"
TABLES = ("bcb_ifdata_institution", "bcb_ifdata_value", "bcb_ifdata_account")


def _strip_comments(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


def _create_table(sql: str, table: str) -> str:
    m = re.search(
        rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\);", _strip_comments(sql), re.S,
    )
    assert m, f"no CREATE TABLE IF NOT EXISTS {table}"
    return re.sub(r"\s+", " ", m.group(1)).strip()


def _statements_about(sql: str, table: str) -> set:
    body = re.sub(r"\s+", " ", _strip_comments(sql))
    return {
        s.strip() for s in body.split(";")
        if table in s and "CREATE TABLE" not in s
    }


@pytest.mark.parametrize("table", TABLES)
def test_the_table_is_defined_identically(table):
    assert _create_table(MIGRATION.read_text(), table) == _create_table(SCHEMA.read_text(), table)


@pytest.mark.parametrize("table", TABLES)
def test_indexes_rls_and_revokes_match(table):
    in_migration = _statements_about(MIGRATION.read_text(), table)
    in_schema = _statements_about(SCHEMA.read_text(), table)
    assert in_migration and in_migration <= in_schema


def test_register_variants_are_additive_on_existing_and_fresh_databases():
    migration = ROOT / "src/store/migrations/119_ifdata_register_variants.sql"
    statement = "ALTER TABLE public.bcb_ifdata_institution ADD COLUMN IF NOT EXISTS source_variants JSONB"
    assert _statements_about(migration.read_text(), TABLES[0]) == {statement}
    assert statement in _statements_about(SCHEMA.read_text(), TABLES[0])


def test_each_table_has_its_named_unique_constraint_and_rls():
    sql = MIGRATION.read_text()
    assert "CONSTRAINT uq_bcb_ifdata_institution UNIQUE (cod_inst, ano_mes)" in sql
    assert re.search(
        r"CONSTRAINT uq_bcb_ifdata_value UNIQUE NULLS NOT DISTINCT\s+"
        r"\(ano_mes, tipo_instituicao, relatorio, cod_inst, conta, grupo\)", sql,
    )
    assert re.search(
        r"CONSTRAINT uq_bcb_ifdata_account UNIQUE NULLS NOT DISTINCT\s+"
        r"\(ano_mes, tipo_instituicao, relatorio, conta, grupo\)", sql,
    )
    for table in TABLES:
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;" in sql


def test_no_plain_insert_and_no_data_in_the_migration():
    sql = _strip_comments(MIGRATION.read_text()).upper()
    assert "INSERT INTO" not in sql and "UPDATE " not in sql.replace("DO UPDATE", "")


def test_the_cnpj_column_holds_an_8_digit_root_never_a_padded_cnpj():
    table = _create_table(MIGRATION.read_text(), "bcb_ifdata_institution")
    assert "cnpj_instituicao_lider TEXT CHECK (cnpj_instituicao_lider ~ '^[0-9]{8}$')" in table


def test_the_migration_is_the_only_108_bcb_file_and_applies_in_lexical_order():
    names = sorted(p.name for p in (ROOT / "src/store/migrations").glob("*.sql"))
    assert names.count("108_bcb_ifdata.sql") == 1
    # apply_schema.py and the CI action both apply in lexical order; this file
    # only creates its own tables, so its position does not matter.
    assert "REFERENCES" not in _strip_comments(MIGRATION.read_text())


def test_the_fact_holds_keys_and_the_value_only():
    table = _create_table(MIGRATION.read_text(), "bcb_ifdata_value")
    for label in ("nome_relatorio", "nome_coluna", "descricao_coluna", "BIGSERIAL"):
        assert label not in table
    assert "saldo NUMERIC" in table

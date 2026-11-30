"""Migration 89 leaves cia_account.vl_conta as numeric with no precision or scale (#1223).

Dropping the typmod of a numeric column rewrites nothing; a change of scale,
such as numeric(28,5), rewrites every partition. The migration replays on every
schema apply, so it must do nothing once the column has no typmod. The
sql-compile job applies it to a real Postgres under ON_ERROR_STOP; these tests
pin its shape offline.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "src/store/migrations"
NAME = "89_cia_account_vl_conta_numeric.sql"
SQL = (MIGRATIONS / NAME).read_text(encoding="utf-8")
BODY = "\n".join(l for l in SQL.splitlines() if not l.lstrip().startswith("--"))


def test_it_is_the_only_migration_89():
    assert [p.name for p in MIGRATIONS.glob("89_*.sql")] == [NAME]


def test_the_column_becomes_numeric_with_no_precision_and_no_scale():
    alters = re.findall(r"ALTER\s+COLUMN\s+vl_conta\s+TYPE\s+([^;]+);", BODY, re.I)
    assert alters == ["numeric"], alters
    assert "ALTER TABLE public.cia_account ALTER COLUMN vl_conta TYPE numeric;" in BODY


def test_it_sets_no_typmod_and_touches_no_value():
    assert not re.search(r"numeric\s*\(", BODY, re.I), "a scale would rewrite the table"
    for word in ("USING", "UPDATE", "DELETE", "INSERT", "DROP"):
        assert not re.search(rf"\b{word}\b", BODY, re.I), word


def test_it_is_a_no_op_once_the_column_has_no_typmod():
    assert "information_schema.columns" in BODY
    for clause in ("table_schema = 'public'", "table_name   = 'cia_account'",
                   "column_name  = 'vl_conta'", "numeric_precision IS NOT NULL",
                   "numeric_scale IS NOT NULL"):
        assert clause in BODY, clause
    assert BODY.index("IF EXISTS") < BODY.index("ALTER TABLE")


def test_no_later_migration_retypes_vl_conta():
    later = [p for p in sorted(MIGRATIONS.glob("*.sql")) if p.name > NAME]
    for path in later:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"vl_conta\s+TYPE", text, re.I), path.name


def test_historical_04_cia_is_untouched():
    cia = (MIGRATIONS / "04_cia.sql").read_text(encoding="utf-8")
    assert re.search(r"vl_conta\s+NUMERIC\(28,2\),", cia)


def test_schema_sql_does_not_define_cia_account():
    # If schema.sql ever defines the table, it must say NUMERIC there too.
    schema = (ROOT / "src/store/schema.sql").read_text(encoding="utf-8")
    assert "cia_account" not in schema

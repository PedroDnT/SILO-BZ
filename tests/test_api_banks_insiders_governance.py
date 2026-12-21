"""api.bank_financials, api.insider_trades and api.company_governance (#1459, F5).

Spec: docs/waves/specs/F5.md. Offline: the checks read the SQL text of
56_api_banks_insiders_governance.sql, the manifest parsed from it, the catalog
and the v2 registry. The refusal itself (22023 above 1000 rows) was also run
against a throwaway Postgres with the analytical layer applied; CI's
sql-compile job applies the file and regenerates openapi.json from it.

AC1: each new function refuses above one 1,000-row page with SQLSTATE 22023.
AC4: no CPF or birth-date field appears in any new function's output, and the
free-text columns that can carry a CPF as published are not served.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from serve.catalog import CATALOG_VERSION, RESEARCH, catalog_payload
from serve.endpoint_manifest import granted_functions, manifest, strip_comments

ROOT = Path(__file__).resolve().parents[1]
SQL_PATH = ROOT / "src" / "store" / "analytical" / "56_api_banks_insiders_governance.sql"
SQL = SQL_PATH.read_text(encoding="utf-8")
CODE = strip_comments(SQL)
REGISTRY_TS = (ROOT / "supabase" / "functions" / "silo-api" / "registry.ts").read_text(encoding="utf-8")

FUNCTIONS = {
    "bank_financials": ("TEXT, TEXT, DATE, DATE", ["p_id", "p_report", "p_from", "p_to"]),
    "insider_trades": ("TEXT, DATE, DATE", ["p_id", "p_from", "p_to"]),
    "company_governance": ("TEXT, TEXT, DATE, DATE", ["p_id", "p_section", "p_from", "p_to"]),
}

# Stored but never served: CPF columns (migration 111) and the free text that
# can carry a CPF as published (#1470, #1474). Birth date is not stored at all.
EXCLUDED_COLUMNS = {
    # VLMO
    "motivo_reapresentacao", "descricao_movimentacao",
    # FRE CPF columns
    "cpf", "cpf_acionista", "cpf_acionista_relacionado", "cpf_representante_legal",
    "cpf_parte_relacionada",
    # FRE pay
    "descricao_outros_fixos", "descricao_outros_variaveis", "observacao",
    # FRE related parties
    "relacao_emissor", "objeto_contrato", "saldo_existente",
    "montante_interesse_parte_relacionada", "garantia_seguro", "duracao_transacao",
    "emprestimo_divida", "rescisao", "natureza_razao_operacao", "taxa_juros",
    "especificacao_posicao_contratual",
    # FRE board
    "outro_cargo_funcao", "experiencia_profissional",
    # FRE names and the board's open text (left out pending an owner decision)
    "acionista", "acionista_relacionado", "representante_legal", "parte_relacionada",
    "nome", "profissao", "complemento_cargo", "prazo_mandato",
}


def _function_body(name: str) -> str:
    start = CODE.index(f"CREATE OR REPLACE FUNCTION api.{name}(")
    end = CODE.index("$fn$;", start)
    return CODE[start:end]


def _output_columns(name: str) -> list:
    body = _function_body(name)
    table = body[body.index("RETURNS TABLE (") + len("RETURNS TABLE ("): body.index("\n)\nLANGUAGE")]
    return [line.split()[0] for line in table.strip().splitlines() if line.strip()]


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_function_is_declared_granted_and_refuses_above_one_page(name):
    """AC1: one page plus one row, then api.assert_row_cap raises 22023."""
    ep = manifest()[name]
    assert ep.refuses, f"{name} must call api.assert_row_cap"
    assert list(ep.params) == FUNCTIONS[name][1]
    assert name in granted_functions(), f"{name} must be granted to anon and authenticated"
    body = _function_body(name)
    # Every branch reads at most 1001 rows and caps at 1000 after the check.
    n_check = len(re.findall(rf"api\.assert_row_cap\(\(SELECT count\(\*\) FROM page\), FALSE, '{name}'\)", body))
    assert n_check >= 1
    assert body.count("LIMIT 1001") == n_check
    assert body.count("LIMIT 1000;") == n_check
    sig = FUNCTIONS[name][0]
    for grantee in ("anon, authenticated", "api_gateway", "silo_api"):
        assert f"GRANT EXECUTE ON FUNCTION api.{name}({sig}) TO {grantee};" in CODE
    assert f"REVOKE ALL ON FUNCTION api.{name}({sig}) FROM PUBLIC;" in CODE


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_bad_arguments_refuse_with_22023(name):
    body = _function_body(name)
    assert "p_id is required" in body
    assert "is after p_to" in body
    assert body.count("USING ERRCODE = '22023'") >= 2


@pytest.mark.parametrize("name", sorted(FUNCTIONS))
def test_no_cpf_or_birth_date_column_is_output(name):
    """AC4: no output column name holds cpf or nascimento (or birth)."""
    cols = _output_columns(name)
    assert cols, name
    for col in cols:
        assert "cpf" not in col and "nascimento" not in col and "birth" not in col, (name, col)


def test_no_cpf_or_excluded_free_text_column_is_read():
    """AC4: the SQL never names a CPF column or an excluded free-text column.

    String literals (the COMMENT ON text and error messages, which say what is
    left out) are removed first: only identifiers count.
    """
    lowered = re.sub(r"'(?:[^']|'')*'", "''", CODE).lower()
    assert "cpf" not in lowered
    assert "nascimento" not in lowered
    for col in sorted(EXCLUDED_COLUMNS):
        assert not re.search(rf"\b{col}\b", lowered), col


def test_no_whole_row_is_served():
    """Every output column is named: a landing column added later is never served by accident."""
    lowered = CODE.lower()
    assert not re.search(r"\b[a-z]\.\*", lowered), "no alias.* in any select"
    assert "select *" not in lowered
    for fn in ("to_jsonb", "row_to_json", "to_json(", "jsonb_agg"):
        assert fn not in lowered, fn


def test_governance_sections_return_the_same_shape():
    """Each section branch selects exactly as many values as the RETURNS TABLE declares."""
    body = _function_body("company_governance")
    n = len(_output_columns("company_governance"))
    branches = re.findall(r"SELECT v_cd_cvm, v_cnpj, v_company, (.*?)\n\s*FROM page g", body, re.S)
    assert len(branches) == 4
    for branch in branches:
        # Top-level commas only (no function call in these lists has a comma).
        assert len([x for x in branch.split(",") if x.strip()]) + 3 == n


def test_section_and_report_values_match_the_registry():
    start = REGISTRY_TS.index("// BEGIN REGISTRY")
    reg = REGISTRY_TS[REGISTRY_TS.index("{", start): REGISTRY_TS.index("// END REGISTRY")].rstrip().rstrip(";")
    registry = json.loads(reg)
    statements = next(r for r in registry["resources"] if r["name"] == "statements")
    params = {p["name"]: p for p in statements["parameters"]}
    assert params["section"]["values"] == ["shareholders", "pay", "related_party", "board"]
    assert params["report"]["values"] == [str(i) for i in range(1, 17)]
    assert "('shareholders', 'pay', 'related_party', 'board')" in _function_body("company_governance")
    assert "'^([1-9]|1[0-6])$'" in _function_body("bank_financials")
    assert statements["kinds"]["governance"]["endpoint"] == "company_governance"
    assert statements["kinds"]["bank"]["endpoint"] == "bank_financials"
    positioning = next(r for r in registry["resources"] if r["name"] == "positioning")
    assert positioning["kinds"]["insiders"]["endpoint"] == "insider_trades"


def test_catalog_lists_the_three_functions():
    assert CATALOG_VERSION >= 101
    payload = catalog_payload()
    capped = payload["limits"]["page"]["all"] if "all" in payload["limits"]["page"] else None
    for name in FUNCTIONS:
        assert name in RESEARCH, name
        if capped is not None:
            assert name in capped, name


def test_bank_window_drops_a_quarter_that_ends_after_p_to():
    # Codex P1 on #1477: p_to = March 15 must not return the March 31 quarter,
    # and two windows split inside March must not both return it.
    body = strip_comments(SQL.split("CREATE OR REPLACE FUNCTION api.bank_financials", 1)[1].split("$fn$;", 1)[0])
    assert re.search(
        r"WHERE\s*\(q\s*\+\s*interval '1 month'\s*-\s*interval '1 day'\)::date\s*<=\s*v_hi", body
    ), "bank_financials must keep only quarters whose last day is on or before p_to"

"""api.bank_financials, api.insider_trades and api.company_governance (#1459, F5).

Spec: docs/waves/specs/F5.md. Offline: the checks read the SQL text of
56_api_banks_insiders_governance.sql, the manifest parsed from it, the catalog
and the v2 registry. The refusal itself (22023 above 1000 rows) was also run
against a throwaway Postgres with the analytical layer applied; CI's
sql-compile job applies the file and regenerates openapi.json from it.

AC1: each new function refuses above one 1,000-row page with SQLSTATE 22023.
AC4: no CPF or birth-date field appears in any new function's output, and the
free-text columns that can carry a CPF as published are not served.

#1478 (v102): the five FRE name columns are served, each through one filter
that returns NULL for a cell holding 11 or more digits in total. The filter was also
run against a throwaway Postgres 16 (rows inserted in a rolled-back
transaction, called as anon).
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
    "profissao", "complemento_cargo", "prazo_mandato",
}

# Served since v102 (#1478), only through the CPF filter: landing column ->
# (section branch, output column).
NAME_COLUMNS = {
    "acionista": ("shareholders", "name"),
    "acionista_relacionado": ("shareholders", "related_name"),
    "representante_legal": ("shareholders", "legal_representative_name"),
    "parte_relacionada": ("related_party", "name"),
    "nome": ("board", "name"),
}


def _split_top_level(text: str) -> list:
    """Split a SELECT list on commas outside parentheses and string literals."""
    out, depth, quoted, cur = [], 0, False, []
    for ch in text:
        if ch == "'":
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
        elif not quoted and depth == 0 and ch == ",":
            out.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur).strip())
    return [x for x in out if x]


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
        assert len(_split_top_level(branch)) + 3 == n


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


# ---------------------------------------------------------------------------
# #1478: FRE names, with a CPF filter
# ---------------------------------------------------------------------------

# One rule, no separator logic (#1479 review): 11 or more digits in total.
_FILTER = re.compile(
    r"CASE WHEN length\(regexp_replace\(g\.(\w+), '\\D', '', 'g'\)\) >= 11 THEN NULL ELSE g\.(\w+) END"
)


def _branches() -> dict:
    body = _function_body("company_governance")
    found = re.findall(r"SELECT v_cd_cvm, v_cnpj, v_company, '(\w+)'::text,(.*?)\n\s*FROM page g", body, re.S)
    return {section: _split_top_level(values) for section, values in found}


def test_name_columns_are_output_and_cpf_free():
    cols = _output_columns("company_governance")
    for col in ("name", "related_name", "legal_representative_name"):
        assert col in cols, col
    # The AC4 check still holds with the names in.
    for col in cols:
        assert "cpf" not in col and "nascimento" not in col and "birth" not in col, col


def test_each_name_column_reaches_the_output_only_through_the_filter():
    cols = _output_columns("company_governance")
    branches = _branches()
    assert set(branches) == {"shareholders", "pay", "related_party", "board"}
    filtered = []
    for section, values in branches.items():
        # values start at reference_date: the first four output columns are
        # cd_cvm, cnpj, company and section.
        by_col = dict(zip(cols[4:], values))
        for value in values:
            m = _FILTER.fullmatch(value)
            if m:
                assert m.group(1) == m.group(2), value
                filtered.append((m.group(1), section, [c for c, v in by_col.items() if v == value][0]))
            else:
                for src in NAME_COLUMNS:
                    assert not re.search(rf"\bg\.{src}\b", value), (section, value)
    assert sorted((src, sec, col) for src, sec, col in filtered) == sorted(
        (src, sec, col) for src, (sec, col) in NAME_COLUMNS.items()
    )


def _served(cell):
    """Python twin of the SQL rule: NULL when the cell holds 11 or more digits."""
    if cell is None:
        return None
    return None if len(re.sub(r"\D", "", cell)) >= 11 else cell


@pytest.mark.parametrize(
    "cell, served",
    [
        ("JOAO DA SILVA", True),
        ("PETROLEO BRASILEIRO S.A. - PETROBRAS", True),
        ("EMPRESA 2 PARTICIPACOES", True),
        ("FUNDO 123 456 789 0", True),      # 10 digits
        ("12345678901", False),
        ("123.456.789-01", False),
        ("123.456.789.01", False),          # Codex #1479
        ("123 456 789 01", False),          # Codex #1479
        ("  123.456.789-01  ", False),
        ("FULANO (CPF 12345678901)", False),
        ("11.222.333/0001-81", False),      # a CNPJ has 14 digits: nulled too
        ("123456789012", False),
    ],
)
def test_name_filter_nulls_cells_with_11_or_more_digits(cell, served):
    assert len(_FILTER.findall(_function_body("company_governance"))) == 5
    assert (_served(cell) is not None) is served, cell

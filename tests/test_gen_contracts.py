"""The unified contract CLI and the helpers the generators share (#1309). Offline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import gen_contracts
from scripts.contract_util import BlockNotFound, extract_fenced_tiers, read_json_block

ROOT = Path(__file__).resolve().parents[1]


def test_check_passes_on_the_committed_artifacts(capsys):
    assert gen_contracts.main(["--check"]) == 0
    assert "5 contract targets current" in capsys.readouterr().out


def test_check_runs_one_target():
    assert gen_contracts.main(["--check", "--only", "sdk_contract"]) == 0


def test_check_and_write_are_exclusive_and_one_is_required():
    with pytest.raises(SystemExit):
        gen_contracts.main([])
    with pytest.raises(SystemExit):
        gen_contracts.main(["--check", "--write"])


def test_openapi_needs_with_db_and_a_dsn(monkeypatch):
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("SILO_API_DATABASE_URL", raising=False)
    with pytest.raises(SystemExit):
        gen_contracts.main(["--check", "--only", "openapi"])
    with pytest.raises(SystemExit):
        gen_contracts.main(["--check", "--with-db", "--dsn", ""])


def test_check_reports_a_stale_target(monkeypatch, capsys):
    monkeypatch.setitem(gen_contracts.OFFLINE, "sdk_contract", lambda check: 1)
    assert gen_contracts.main(["--check"]) == 1
    assert "stale: sdk_contract" in capsys.readouterr().err


def test_read_json_block_reads_the_registry_and_id_docs():
    registry = read_json_block(ROOT / "supabase/functions/silo-api/registry.ts", "REGISTRY")
    assert registry["resources"] and registry["shared_parameters"]
    assert read_json_block(ROOT / "supabase/functions/silo-mcp-v2/id_docs.ts", "ID_DOCS")


def test_read_json_block_refuses_a_missing_block(tmp_path):
    f = tmp_path / "registry.ts"
    f.write_text("export const REGISTRY: Registry = {};\n", encoding="utf-8")
    with pytest.raises(BlockNotFound, match="REGISTRY block"):
        read_json_block(f, "REGISTRY")


def test_openapi_info_description_is_the_committed_one():
    """Its counts come from the declarations, and today they give the committed text byte for byte."""
    from scripts.gen_openapi import info_description

    spec = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert info_description() == spec["info"]["description"]


def test_with_db_compares_openapi_json(monkeypatch):
    """--with-db runs gen_openapi first; here its live read is replaced by the committed file."""
    from scripts import gen_openapi

    committed = (ROOT / "openapi.json").read_text(encoding="utf-8")
    monkeypatch.setattr(gen_openapi, "main", lambda argv: print(committed, end="") or 0)
    assert gen_contracts.main(["--check", "--with-db", "--dsn", "postgresql://unused", "--only", "openapi"]) == 0
    monkeypatch.setattr(gen_openapi, "main", lambda argv: print("{}") or 0)
    assert gen_contracts.main(["--check", "--with-db", "--dsn", "postgresql://unused", "--only", "openapi"]) == 1


def test_list_shows_all_targets_in_order_without_a_dsn(capsys):
    assert gen_contracts.main(["--list", "--dsn", ""]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in lines] == [*gen_contracts.DB_TARGETS, *gen_contracts.OFFLINE]
    assert "--with-db" in lines[0]


def test_missing_tiers_block(tmp_path):
    path = tmp_path / "config.ts"
    path.write_text("", encoding="utf-8")
    with pytest.raises(BlockNotFound, match="TIERS"):
        extract_fenced_tiers(path)


def test_catalog_counts_beyond_two_digits():
    from serve.catalog import _number_word

    assert _number_word(99) == "ninety-nine"
    assert _number_word(100) == "100"


def test_gateway_grants_can_be_checked_and_regenerated(tmp_path, monkeypatch):
    from scripts import gen_gateway_grants

    target = tmp_path / gen_gateway_grants.TARGET.name
    original = gen_gateway_grants.TARGET.read_text(encoding="utf-8")
    target.write_text(original.replace("api.my_tier()", "api.obsolete()"), encoding="utf-8")
    monkeypatch.setattr(gen_gateway_grants, "TARGET", target)
    only = ["--only", "gateway_grants"]
    assert gen_contracts.main(["--check", *only]) == 1
    assert "api.obsolete()" in target.read_text()
    assert gen_contracts.main(["--write", *only]) == 0
    assert target.read_text() == original
    assert gen_contracts.main(["--check", *only]) == 0

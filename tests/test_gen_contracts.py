"""Tests for the unified read-contract compiler, dynamic counts, and fence parser."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from scripts import gen_contracts, gen_openapi, gen_openapi_v2, gen_v2_operation_docs
from serve.endpoint_manifest import (
    ROOT,
    extract_fenced_block,
    extract_fenced_json,
    extract_fenced_tiers,
)


# ---------------------------------------------------------------------------
# Unified compiler entrypoint (scripts/gen_contracts.py)
# ---------------------------------------------------------------------------


def test_gen_contracts_check_passes_on_committed_artifacts():
    assert gen_contracts.main(["--check"]) == 0


def test_select_targets_default_is_offline_in_dependency_order():
    names = [t.name for t in gen_contracts.select_targets()]
    assert names == [
        "catalog_sql",
        "mcp_contract",
        "sdk_contract",
        "openapi_v2",
        "v2_operation_docs",
    ]


def test_select_targets_with_db_runs_openapi_before_downstream_consumers():
    names = [t.name for t in gen_contracts.select_targets(with_db=True)]
    assert "openapi" in names
    assert names.index("catalog_sql") < names.index("openapi")
    assert names.index("openapi") < names.index("mcp_contract")
    assert names.index("openapi") < names.index("sdk_contract")


def test_select_targets_preserves_dependency_order_and_rejects_unknown():
    names = [t.name for t in gen_contracts.select_targets(["v2_operation_docs", "catalog_sql"])]
    assert names == ["catalog_sql", "v2_operation_docs"]
    with pytest.raises(ValueError, match="unknown target"):
        gen_contracts.select_targets(["nonexistent_target"])


def test_run_targets_check_runs_all_and_write_fails_fast():
    seen: list[str] = []

    def ok(name: str):
        def _fn(_check: bool, _dsn: str | None) -> int:
            seen.append(name)
            return 0
        return _fn

    def fail(name: str):
        def _fn(_check: bool, _dsn: str | None) -> int:
            seen.append(name)
            return 1
        return _fn

    targets = (
        gen_contracts.Target("first", "", False, fail("first")),
        gen_contracts.Target("second", "", False, ok("second")),
    )

    seen.clear()
    assert gen_contracts.run_targets(targets, check=True) == 1
    assert seen == ["first", "second"]

    seen.clear()
    assert gen_contracts.run_targets(targets, check=False) == 1
    assert seen == ["first"]


def test_gen_contracts_with_db_requires_dsn(monkeypatch, capsys):
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("SILO_API_DATABASE_URL", raising=False)
    assert gen_contracts.main(["--check", "--target", "openapi"]) == 1
    assert "POSTGRES_URL" in capsys.readouterr().err


def test_gen_contracts_list_prints_all_targets(capsys):
    assert gen_contracts.main(["--list"]) == 0
    out = capsys.readouterr().out
    for target in gen_contracts.TARGETS:
        assert target.name in out


# ---------------------------------------------------------------------------
# Dynamic counts in generators (no hardcoded numbers)
# ---------------------------------------------------------------------------


def test_gen_openapi_info_description_computes_counts_dynamically():
    text = gen_openapi.build_info_description(
        n_refusing=70,
        n_paged=6,
        n_clamp=2,
        paged_names=["a", "b", "c", "d", "e", "f"],
    )
    assert "Seventy set-returning functions" in text
    assert "Six of them (`a`, `b`, `c`, `d`, `e`, `f`)" in text
    assert "the other sixty-four ask you to narrow the window" in text
    assert "Two other functions silently lower `p_limit`" in text


def test_gen_openapi_info_description_matches_committed_openapi_without_hardcoding():
    committed = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    desc = gen_openapi._INFO_DESCRIPTION
    assert "Sixty-seven set-returning functions" in desc
    assert "Five of them (" in desc
    assert "the other sixty-two ask you to narrow the window" in desc
    assert "Zero other functions silently lower `p_limit`" in desc
    for name in ("panel", "quote_history", "fund_nav", "index_history", "trade_consolidated_history"):
        assert f"`{name}`" in desc
    assert committed["info"]["description"].startswith("Schema `api` over PostgREST.")
    src = (ROOT / "scripts" / "gen_openapi.py").read_text(encoding="utf-8")
    assert "Sixty-seven" not in src
    assert "sixty-two" not in src


def test_gen_openapi_v2_info_description_uses_registry_counts():
    registry = copy.deepcopy(gen_openapi_v2.load_registry())
    kept_shared = ("id", "limit", "cursor")
    registry["shared_parameters"] = {k: registry["shared_parameters"][k] for k in kept_shared}
    registry["resources"] = registry["resources"][:2]
    for res in registry["resources"]:
        res["shared"] = [s for s in res.get("shared", []) if s in kept_shared]
    spec = gen_openapi_v2.build(registry, gen_openapi_v2.load_error_codes())
    assert "2 resources, three shared parameters" in spec["info"]["description"]
    src = (ROOT / "scripts" / "gen_openapi_v2.py").read_text(encoding="utf-8")
    assert "14 resources, five shared parameters" not in src


def test_gen_v2_operation_docs_computes_counts_dynamically():
    files, _ = gen_v2_operation_docs.artifacts()
    definitions = json.loads((ROOT / "supabase/functions/silo-api/operations.json").read_text(encoding="utf-8"))
    registry = gen_openapi_v2.load_registry()
    expected = f"Browse {len(definitions)} operations across {len(registry['resources'])} REST resources."
    assert expected in files["api-docs/v2/endpoints.mdx"]
    src = (ROOT / "scripts" / "gen_v2_operation_docs.py").read_text(encoding="utf-8")
    assert "Browse 82 operations" not in src
    assert "Browse 81 operations" not in src


# ---------------------------------------------------------------------------
# Deduplicated strict-JSON / fenced TS extraction helpers
# ---------------------------------------------------------------------------


def test_fenced_extractors_parse_real_ts_files():
    registry = extract_fenced_json(gen_openapi_v2.REGISTRY_TS, "REGISTRY")
    assert "resources" in registry and "shared_parameters" in registry
    id_docs = extract_fenced_json(gen_openapi_v2.ID_DOCS_TS, "ID_DOCS")
    assert isinstance(id_docs, dict) and "quote_history.p_ticker" in id_docs
    tiers = extract_fenced_tiers(gen_v2_operation_docs.CONFIG_TS)
    assert set(tiers) == {"anonymous", "signed_in", "pro"}


def test_fenced_extractors_raise_on_missing_or_malformed_block(tmp_path: Path):
    missing = tmp_path / "missing.ts"
    missing.write_text("export const X = {};\n", encoding="utf-8")
    with pytest.raises(ValueError, match="DEMO block"):
        extract_fenced_block(missing, "DEMO")

    bad_decl = tmp_path / "bad.ts"
    bad_decl.write_text("// BEGIN DEMO\nlet x = 1;\n// END DEMO\n", encoding="utf-8")
    with pytest.raises(ValueError, match="export const"):
        extract_fenced_json(bad_decl, "DEMO")

    good = tmp_path / "good.ts"
    good.write_text(
        '// BEGIN DEMO\nexport const DEMO: Record<string, number> = {"a": 1, "b": 2};\n// END DEMO\n',
        encoding="utf-8",
    )
    assert extract_fenced_json(good, "DEMO") == {"a": 1, "b": 2}


def test_fence_regex_is_not_duplicated_in_v2_generators_or_registry_test():
    for rel in (
        "scripts/gen_openapi_v2.py",
        "scripts/gen_v2_operation_docs.py",
        "tests/test_api_v2_registry.py",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "// BEGIN REGISTRY" not in src, rel
        assert "// BEGIN ID_DOCS" not in src, rel
        assert "// BEGIN TIERS" not in src, rel

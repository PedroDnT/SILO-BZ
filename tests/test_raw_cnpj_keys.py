"""_strip_raw_duplicates drops only the typed CNPJ column's source candidates (#1122).

Before the fix every raw key containing "cnpj" was dropped once a typed `cnpj`
column existed, so cvm_fi_perfil lost CPF_CNPJ_EMISSOR_1..3 (who the fund's
three largest issuers are) while keeping their shares. The owner chose to keep
every such identifier in `raw` exactly as the source gives it.
"""
from src.parsers.field_maps import fi_perfil
from src.parsers.mapping import apply_map
from src.store.pg_client import _strip_raw_duplicates


def _perfil_row():
    return {
        "CNPJ_FUNDO_CLASSE": "00.017.024/0001-53",
        "CNPJ_FUNDO": "00.017.024/0001-53",  # legacy sibling candidate
        "DT_COMPTC": "2026-10-31",
        "TP_FUNDO_CLASSE": "FI",
        "CPF_CNPJ_EMISSOR_1": "60.746.948/0001-12",
        "PF_PJ_EMISSOR_1": "PJ",
        "PR_EMISSOR_1": "12.5",
        "CPF_CNPJ_EMISSOR_2": "123.456.789-09",  # flagged PF: kept as given
        "PF_PJ_EMISSOR_2": "PF",
        "CPF_CNPJ_COMITENTE_1": "33000167000101",
        "PF_PJ_COMITENTE_1": "PJ",
    }


def test_perfil_keeps_every_issuer_and_counterparty_identifier():
    typed, raw = apply_map(_perfil_row(), fi_perfil.FIELD_MAP)
    typed["raw"] = raw
    rows = [typed]
    _strip_raw_duplicates(rows)
    kept = rows[0]["raw"]

    # The typed key and its legacy sibling candidate are not duplicated in raw.
    assert "CNPJ_FUNDO_CLASSE" not in kept
    assert "CNPJ_FUNDO" not in kept
    assert rows[0]["cnpj"] == "00017024000153"

    # Every identifier stays, byte for byte, including the PF-flagged one.
    assert kept["CPF_CNPJ_EMISSOR_1"] == "60.746.948/0001-12"
    assert kept["CPF_CNPJ_EMISSOR_2"] == "123.456.789-09"
    assert kept["CPF_CNPJ_COMITENTE_1"] == "33000167000101"
    assert kept["PF_PJ_EMISSOR_2"] == "PF"
    assert kept["PR_EMISSOR_1"] == "12.5"


def test_securit_candidates_are_dropped_beside_cnpj_securit():
    rows = [{
        "cnpj_securit": "10753164000143",
        "raw": {
            "CNPJ_Emissora": "10.753.164/0001-43",
            "CNPJ_Securitizadora": "10.753.164/0001-43",
            "CNPJ_Devedor": "60.746.948/0001-12",
        },
    }]
    _strip_raw_duplicates(rows)
    assert rows[0]["raw"] == {"CNPJ_Devedor": "60.746.948/0001-12"}


def test_no_typed_cnpj_column_drops_no_cnpj_key():
    rows = [{"cd_cvm": 1, "raw": {"CNPJ_FUNDO": "x", "CPF_CNPJ_EMISSOR_1": "y"}}]
    _strip_raw_duplicates(rows)
    assert rows[0]["raw"] == {"CNPJ_FUNDO": "x", "CPF_CNPJ_EMISSOR_1": "y"}


def test_pg_client_has_no_upward_parsers_import():
    """store must not import src.parsers or walk field_maps at runtime."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path("src/store/pg_client.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not any(m == "pkgutil" or m.startswith("src.parsers") for m in imported), (
        f"src/store/pg_client.py must not import parsers or pkgutil; found {sorted(imported)}"
    )


def test_default_registry_covers_every_field_map_cnpj_candidate():
    """Pin pg_client's explicit defaults to every field_maps CNPJ candidate."""
    import importlib
    import pkgutil

    from src.parsers import field_maps
    from src.store.pg_client import _TYPED_CNPJ_COLUMNS, _norm_key, _typed_cnpj_source_keys

    expected = {c: set() for c in _TYPED_CNPJ_COLUMNS}
    for info in pkgutil.iter_modules(field_maps.__path__):
        module = importlib.import_module(f"{field_maps.__name__}.{info.name}")
        for value in vars(module).values():
            if not isinstance(value, dict):
                continue
            for col in _TYPED_CNPJ_COLUMNS:
                spec = value.get(col)
                if isinstance(spec, tuple) and spec and isinstance(spec[0], (list, tuple)):
                    expected[col].update(_norm_key(str(c)) for c in spec[0])

    registered = _typed_cnpj_source_keys()
    for col, keys in expected.items():
        assert keys <= registered[col], (
            f"field_maps added CNPJ source keys for {col!r} missing from pg_client: "
            f"{sorted(keys - registered[col])}"
        )


def test_register_and_reset_typed_cnpj_source_keys():
    from src.store.pg_client import (
        register_typed_cnpj_source_keys,
        reset_typed_cnpj_source_keys,
    )

    try:
        register_typed_cnpj_source_keys("cnpj", ["CNPJ_CUSTOM_ALIAS"])
        rows = [{
            "cnpj": "00017024000153",
            "raw": {"CNPJ_CUSTOM_ALIAS": "00.017.024/0001-53", "KEEP_ME": "ok"},
        }]
        _strip_raw_duplicates(rows)
        assert rows[0]["raw"] == {"KEEP_ME": "ok"}
    finally:
        reset_typed_cnpj_source_keys()

    rows_after = [{
        "cnpj": "00017024000153",
        "raw": {"CNPJ_CUSTOM_ALIAS": "00.017.024/0001-53", "KEEP_ME": "ok"},
    }]
    _strip_raw_duplicates(rows_after)
    assert "CNPJ_CUSTOM_ALIAS" in rows_after[0]["raw"]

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

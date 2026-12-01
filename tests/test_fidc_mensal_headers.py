"""Per-tab header validation of the FIDC monthly snapshot (#1197).

ingest_fidc_mensal reads PL from tab_IV and merges two totals from tab_VI and
tab_II. Checking tab_IV against the whole mensal map warned "matched only 3/7"
on every month, real drift or not. Each tab is now checked against its own
columns. The headers below are copied from the published files: the HIST
archive for 2013-01 (key CNPJ_FUNDO, no TP_FUNDO_CLASSE) and the monthly ZIP
for 2026-10 (TP_FUNDO_CLASSE + CNPJ_FUNDO_CLASSE).
"""
from __future__ import annotations

import csv
import io
import logging

import pytest

from src.parsers.mapping import FieldMapMismatch
from src.pipeline.ingest_fidc import MENSAL_TAB_CONTRACTS, ingest_fidc_mensal

_TAB_VI_VALUES = (
    "TAB_VI_A_VL_DIRCRED_PRAZO;TAB_VI_A1_VL_PRAZO_VENC_30;TAB_VI_A2_VL_PRAZO_VENC_60;"
    "TAB_VI_A3_VL_PRAZO_VENC_90;TAB_VI_A4_VL_PRAZO_VENC_120;TAB_VI_A5_VL_PRAZO_VENC_150;"
    "TAB_VI_A6_VL_PRAZO_VENC_180;TAB_VI_A7_VL_PRAZO_VENC_360;TAB_VI_A8_VL_PRAZO_VENC_720;"
    "TAB_VI_A9_VL_PRAZO_VENC_1080;TAB_VI_A10_VL_PRAZO_VENC_MAIOR_1080;"
    "TAB_VI_B_VL_DIRCRED_INAD;TAB_VI_B1_VL_INAD_30;TAB_VI_B2_VL_INAD_60;"
    "TAB_VI_B3_VL_INAD_90;TAB_VI_B4_VL_INAD_120;TAB_VI_B5_VL_INAD_150;"
    "TAB_VI_B6_VL_INAD_180;TAB_VI_B7_VL_INAD_360;TAB_VI_B8_VL_INAD_720;"
    "TAB_VI_B9_VL_INAD_1080;TAB_VI_B10_VL_INAD_MAIOR_1080;"
    "TAB_VI_C_VL_DIRCRED_ANTECIPADO;TAB_VI_C1_VL_ANTECIPADO_30;TAB_VI_C2_VL_ANTECIPADO_60;"
    "TAB_VI_C3_VL_ANTECIPADO_90;TAB_VI_C4_VL_ANTECIPADO_120;TAB_VI_C5_VL_ANTECIPADO_150;"
    "TAB_VI_C6_VL_ANTECIPADO_180;TAB_VI_C7_VL_ANTECIPADO_360;TAB_VI_C8_VL_ANTECIPADO_720;"
    "TAB_VI_C9_VL_ANTECIPADO_1080;TAB_VI_C10_VL_ANTECIPADO_MAIOR_1080"
)
_TAB_II_VALUES = (
    "TAB_II_VL_CARTEIRA;TAB_II_A_VL_INDUST;TAB_II_B_VL_IMOBIL;TAB_II_C_VL_COMERC;"
    "TAB_II_C1_VL_COMERC;TAB_II_C2_VL_VAREJO;TAB_II_C3_VL_ARREND;TAB_II_D_VL_SERV;"
    "TAB_II_D1_VL_SERV;TAB_II_D2_VL_SERV_PUBLICO;TAB_II_D3_VL_SERV_EDUC;TAB_II_D4_VL_ENTRET;"
    "TAB_II_E_VL_AGRONEG;TAB_II_F_VL_FINANC;TAB_II_F1_VL_CRED_PESSOA;"
    "TAB_II_F2_VL_CRED_PESSOA_CONSIG;TAB_II_F3_VL_CRED_CORP;TAB_II_F4_VL_MIDMARKET;"
    "TAB_II_F5_VL_VEICULO;TAB_II_F6_VL_IMOBIL_EMPRESA;TAB_II_F7_VL_IMOBIL_RESID;"
    "TAB_II_F8_VL_OUTRO;TAB_II_G_VL_CREDITO;TAB_II_H_VL_FACTOR;TAB_II_H1_VL_PESSOA;"
    "TAB_II_H2_VL_CORP;TAB_II_I_VL_SETOR_PUBLICO;TAB_II_I1_VL_PRECAT;TAB_II_I2_VL_TRIBUT;"
    "TAB_II_I3_VL_ROYALTIES;TAB_II_I4_VL_OUTRO;TAB_II_J_VL_JUDICIAL;TAB_II_K_VL_MARCA"
)

# Key prefix and date per era.
_ERAS = {
    "hist_2013": ("CNPJ_FUNDO;DENOM_SOCIAL;DT_COMPTC", "", "2013-01-31"),
    "monthly_2026": ("TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;DENOM_SOCIAL;DT_COMPTC", "Classe;", "2026-10-31"),
}
_FUND_A = "05.754.060/0001-13"
_FUND_B = "05.285.819/0001-66"


def _rows(header: str, *lines: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO("\n".join((header, *lines))), delimiter=";"))


def _tab(era: str, values_header: str, cnpj: str, *values: str) -> tuple[str, str]:
    key_header, tp, date = _ERAS[era]
    n = values_header.count(";") + 1
    cells = list(values) + ["0.00"] * (n - len(values))
    return f"{key_header};{values_header}", f"{tp}{cnpj};FUNDO TESTE FIDC;{date};" + ";".join(cells)


def _iv(era, cnpj=_FUND_A, pl="1764833824.12"):
    header, line = _tab(era, "TAB_IV_A_VL_PL;TAB_IV_B_VL_PL_MEDIO", cnpj, pl, "1741587638.46")
    return header, line


def _vi(era, cnpj=_FUND_A, inad="125000.00"):
    # TAB_VI_B_VL_DIRCRED_INAD is the 12th value column.
    vals = ["0.00"] * 11 + [inad]
    return _tab(era, _TAB_VI_VALUES, cnpj, *vals)


def _ii(era, cnpj=_FUND_A, carteira="1095716068.62"):
    return _tab(era, _TAB_II_VALUES, cnpj, carteira)


def _one(builder, era, **kw) -> list[dict]:
    header, line = builder(era, **kw)
    return _rows(header, line)


@pytest.fixture
def captured(monkeypatch):
    out: dict = {}

    def fake_upsert(conn, table, records, conflict_columns):
        out["records"] = records
        return len(records)

    monkeypatch.setattr("src.pipeline.ingest_fidc.upsert_rows", fake_upsert)
    return out


def _drift_warnings(caplog) -> list[str]:
    return [
        r.getMessage() for r in caplog.records
        if r.levelno >= logging.WARNING
        and ("matched only" in r.getMessage() or "fidc/mensal" in r.getMessage())
    ]


@pytest.mark.parametrize("era", sorted(_ERAS))
def test_normal_headers_load_without_drift_warning(era, captured, caplog):
    with caplog.at_level(logging.WARNING):
        n = ingest_fidc_mensal(None, _one(_iv, era), _one(_vi, era), _one(_ii, era))
    assert n == 1
    (rec,) = captured["records"]
    assert rec["cnpj"] == "05754060000113"
    assert rec["vl_patrim_liq"] == 1764833824.12
    assert rec["vl_inadimpl"] == 125000.00
    assert rec["vl_total"] == 1095716068.62
    assert _drift_warnings(caplog) == []


@pytest.mark.parametrize("era", sorted(_ERAS))
def test_contracts_match_the_real_headers(era):
    """Every contract column has a candidate in the real header of its tab."""
    from src.parsers.mapping import map_coverage

    for tab, builder in (("tab_IV", _iv), ("tab_VI", _vi), ("tab_II", _ii)):
        header, _ = builder(era)
        cov = map_coverage(header.split(";"), MENSAL_TAB_CONTRACTS[tab])
        assert not cov.unmatched, (tab, cov.unmatched)


_KEY_COLS = {"cnpj": ("CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO"), "period": ("DT_COMPTC",)}


def _drop_column(rows: list[dict], names) -> list[dict]:
    return [{k: v for k, v in r.items() if k not in names} for r in rows]


def _rename_column(rows: list[dict], old: str, new: str) -> list[dict]:
    return [{(new if k == old else k): v for k, v in r.items()} for r in rows]


@pytest.mark.parametrize("era", sorted(_ERAS))
@pytest.mark.parametrize("tab", ["tab_IV", "tab_VI", "tab_II"])
@pytest.mark.parametrize("key", ["cnpj", "period"])
def test_each_missing_natural_key_raises(era, tab, key, captured):
    tabs = {"tab_IV": _one(_iv, era), "tab_VI": _one(_vi, era), "tab_II": _one(_ii, era)}
    tabs[tab] = _drop_column(tabs[tab], _KEY_COLS[key])
    with pytest.raises(FieldMapMismatch, match=f"fidc/mensal {tab}"):
        ingest_fidc_mensal(None, tabs["tab_IV"], tabs["tab_VI"], tabs["tab_II"])
    assert "records" not in captured


_VALUE = {
    "tab_IV": ("TAB_IV_A_VL_PL", "vl_patrim_liq"),
    "tab_VI": ("TAB_VI_B_VL_DIRCRED_INAD", "vl_inadimpl"),
    "tab_II": ("TAB_II_VL_CARTEIRA", "vl_total"),
}


@pytest.mark.parametrize("change", ["renamed", "missing"])
@pytest.mark.parametrize("tab", ["tab_IV", "tab_VI", "tab_II"])
def test_renamed_or_missing_value_header_warns_and_stays_null(tab, change, captured, caplog):
    era = "monthly_2026"
    tabs = {"tab_IV": _one(_iv, era), "tab_VI": _one(_vi, era), "tab_II": _one(_ii, era)}
    source, column = _VALUE[tab]
    if change == "renamed":
        tabs[tab] = _rename_column(tabs[tab], source, source + "_NOVO")
    else:
        tabs[tab] = _drop_column(tabs[tab], (source,))
    with caplog.at_level(logging.WARNING):
        n = ingest_fidc_mensal(None, tabs["tab_IV"], tabs["tab_VI"], tabs["tab_II"])
    assert n == 1
    assert captured["records"][0][column] is None
    warnings = _drift_warnings(caplog)
    assert len(warnings) == 1
    assert f"fidc/mensal {tab}" in warnings[0]
    expected = {"tab_IV": "vl_patrim_liq", "tab_VI": "vl_total_inad", "tab_II": "vl_carteira"}[tab]
    assert expected in warnings[0]


@pytest.mark.parametrize("sibling", [None, []])
def test_absent_or_empty_siblings_are_not_drift(sibling, captured, caplog):
    era = "monthly_2026"
    with caplog.at_level(logging.WARNING):
        n = ingest_fidc_mensal(None, _one(_iv, era), sibling, sibling)
    assert n == 1
    rec = captured["records"][0]
    assert rec["vl_inadimpl"] is None
    assert rec["vl_total"] is None
    assert _drift_warnings(caplog) == []


def test_header_only_sibling_is_empty_not_drift(captured, caplog):
    """A sibling CSV with a header and no rows parses to [] and is not checked."""
    era = "monthly_2026"
    vi_header, _ = _vi(era)
    with caplog.at_level(logging.WARNING):
        ingest_fidc_mensal(None, _one(_iv, era), _rows(vi_header), _one(_ii, era))
    assert captured["records"][0]["vl_inadimpl"] is None
    assert _drift_warnings(caplog) == []


def test_partial_sibling_rows_leave_absent_funds_null(captured, caplog):
    """Fund B files tab_IV but is absent from tab_VI and tab_II: NULL, not zero."""
    era = "hist_2013"
    iv_header, iv_a = _iv(era)
    _, iv_b = _iv(era, cnpj=_FUND_B, pl="107727.68")
    vi_header, vi_a = _vi(era)
    ii_header, ii_a = _ii(era)
    with caplog.at_level(logging.WARNING):
        n = ingest_fidc_mensal(
            None, _rows(iv_header, iv_a, iv_b), _rows(vi_header, vi_a), _rows(ii_header, ii_a),
        )
    assert n == 2
    by_cnpj = {r["cnpj"]: r for r in captured["records"]}
    assert by_cnpj["05754060000113"]["vl_inadimpl"] == 125000.00
    assert by_cnpj["05754060000113"]["vl_total"] == 1095716068.62
    assert by_cnpj["05285819000166"]["vl_patrim_liq"] == 107727.68
    assert by_cnpj["05285819000166"]["vl_inadimpl"] is None
    assert by_cnpj["05285819000166"]["vl_total"] is None
    assert _drift_warnings(caplog) == []


def test_blank_value_cells_stay_null(captured, caplog):
    """A blank PL, delinquency or carteira cell is stored NULL, never zero."""
    era = "monthly_2026"
    with caplog.at_level(logging.WARNING):
        ingest_fidc_mensal(
            None, _one(_iv, era, pl=""), _one(_vi, era, inad=""), _one(_ii, era, carteira=""),
        )
    rec = captured["records"][0]
    assert rec["vl_patrim_liq"] is None
    assert rec["vl_inadimpl"] is None
    assert rec["vl_total"] is None
    assert _drift_warnings(caplog) == []

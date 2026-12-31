"""F2.AC1: the IF.data parser maps recorded Olinda pages into long rows with natural keys.

Fixtures in tests/fixtures/bcb_ifdata/ are pages recorded from the live service
on 2026-12-17 (UTC-3), quarter 202406, institution type 1, reports 1 (Resumo)
and 2 (Ativo), plus the register, trimmed to a few institutions. They keep a
NULL Saldo, an integer Saldo, a conglomerate code ("C" + 7 digits) and report
2's account 78196 that repeats under two Grupo values. Invalid rows are built
inside the tests and are synthetic; the recorded pages hold none.
"""

from __future__ import annotations

import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest

from src.fetchers import bcb_ifdata_fetcher as f
from src.parsers.bcb_ifdata import (
    ACCOUNT_KEY, ACCOUNT_LABELS, IfDataContractError, VALUE_KEY, parse_cadastro, parse_valores,
)

FIXTURES = Path(__file__).parent / "fixtures" / "bcb_ifdata"


def _page(name: str) -> list:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))["value"]


def _r1():
    return _page("valores_202406_t1_r1.json")


def _r2():
    return _page("valores_202406_t1_r2.json")


def test_recorded_report_maps_every_row_with_its_natural_key():
    records = _r1()
    rows, accounts, dropped = parse_valores(records, ano_mes="202406", tipo=1, relatorio="1")
    assert dropped == 0
    assert len(rows) == len(records) == 27
    first = next(r for r in rows if r["cod_inst"] == "01604998" and r["conta"] == "78182")
    assert set(first) == set(VALUE_KEY) | {"saldo"}  # keys and the value only
    assert first["ano_mes"] == "202406"
    assert first["tipo_instituicao"] == 1
    assert first["relatorio"] == "1"
    assert isinstance(first["saldo"], Decimal)


def test_labels_go_to_one_account_row_per_column():
    records = _r1()
    rows, accounts, _ = parse_valores(records, ano_mes="202406", tipo=1, relatorio="1")
    assert len(accounts) == len({(r["conta"], r["grupo"]) for r in rows}) == 9
    ativo = next(a for a in accounts if a["conta"] == "78182")
    assert set(ativo) == set(ACCOUNT_KEY) | set(ACCOUNT_LABELS)
    assert ativo["nome_coluna"] == "Ativo Total"
    assert ativo["nome_relatorio"] == "Resumo"
    assert ativo["descricao_coluna"] == "[10000007] + [20000004]"


def test_report_2_twins_get_two_account_rows():
    _, accounts, _ = parse_valores(_r2(), ano_mes="202406", tipo=1, relatorio="2")
    twins = [a for a in accounts if a["conta"] == "78196"]
    assert sorted((a["grupo"] or "") for a in twins) == ["", "Arrendamento Mercantil"]


def test_one_account_with_two_labels_in_a_slice_raises():
    records = _r1()
    other = next(r for r in records if r["CodInst"] != records[0]["CodInst"] and r["Conta"] == records[0]["Conta"])
    bad = dict(other, NomeColuna="Outro nome")  # synthetic
    with pytest.raises(IfDataContractError, match="two labels"):
        parse_valores([records[0], bad], ano_mes="202406", tipo=1, relatorio="1")


@pytest.mark.parametrize("field", ["NomeRelatorio", "NomeColuna", "DescricaoColuna"])
def test_a_missing_label_field_raises(field):
    rec = dict(_r1()[0])  # synthetic
    del rec[field]
    with pytest.raises(IfDataContractError, match="missing"):
        parse_valores([rec], ano_mes="202406", tipo=1, relatorio="1")


@pytest.mark.parametrize("field", [
    "NomeInstituicao", "Tcb", "Td", "SegmentoTb", "Atividade", "Uf", "Municipio", "Sr",
    "CodConglomeradoFinanceiro", "CodConglomeradoPrudencial", "Situacao",
])
def test_a_missing_descriptive_register_field_raises(field):
    rec = dict(_page("cadastro_202406.json")[0])  # synthetic: a renamed or dropped field
    del rec[field]
    with pytest.raises(IfDataContractError, match="missing"):
        parse_cadastro([rec], ano_mes="202406")


def test_a_descriptive_field_present_with_null_stays_null():
    rec = dict(_page("cadastro_202406.json")[0], NomeInstituicao=None)  # synthetic
    rows, dropped = parse_cadastro([rec], ano_mes="202406")
    assert dropped == 0 and rows[0]["nome_instituicao"] is None


def test_saldo_keeps_cents_exactly_and_ints_as_published():
    rows, _, _ = parse_valores(_r1(), ano_mes="202406", tipo=1, relatorio="1")
    by_key = {(r["cod_inst"], r["conta"]): r["saldo"] for r in rows}
    assert by_key[("01604998", "78183")] == Decimal("879861496")


def test_null_saldo_stays_null_never_zero():
    rows, _, dropped = parse_valores(_r1(), ano_mes="202406", tipo=1, relatorio="1")
    nulls = [r for r in rows if r["cod_inst"] == "10013534"]
    assert dropped == 0
    assert nulls and all(r["saldo"] is None for r in nulls)


def test_conglomerate_codes_are_kept_as_published():
    rows, _, _ = parse_valores(_r1(), ano_mes="202406", tipo=1, relatorio="1")
    assert "C0084789" in {r["cod_inst"] for r in rows}


def test_report_2_repeats_an_account_under_two_groups_and_both_rows_survive():
    rows, _, dropped = parse_valores(_r2(), ano_mes="202406", tipo=1, relatorio="2")
    assert dropped == 0
    twins = [r for r in rows if r["cod_inst"] == "01604998" and r["conta"] == "78196"]
    assert sorted((r["grupo"] or "") for r in twins) == ["", "Arrendamento Mercantil"]
    keys = [tuple(r[c] for c in VALUE_KEY) for r in rows]
    assert len(keys) == len(set(keys))


def test_invalid_rows_are_dropped_and_counted():
    records = copy.deepcopy(_r1())
    good = len(records)
    bad = [  # synthetic
        dict(records[0], CodInst=None),
        dict(records[0], CodInst="123"),
        dict(records[0], Conta="", CodInst="99999999"),
        dict(records[0], Saldo="abc", CodInst="99999998"),
        dict(records[0], Saldo=True, CodInst="99999997"),
        dict(records[0], Saldo=float("nan"), CodInst="99999996"),
    ]
    rows, _, dropped = parse_valores(records + bad, ano_mes="202406", tipo=1, relatorio="1")
    assert dropped == len(bad)
    assert len(rows) == good


def test_numeric_text_saldo_is_accepted():
    rec = dict(_r1()[0], Saldo="-1234.56")  # synthetic
    rows, _, dropped = parse_valores([rec], ano_mes="202406", tipo=1, relatorio="1")
    assert dropped == 0 and rows[0]["saldo"] == Decimal("-1234.56")


@pytest.mark.parametrize("field,value", [
    ("AnoMes", "202403"), ("TipoInstituicao", 2), ("NumeroRelatorio", "2"),
])
def test_a_row_for_another_slice_raises(field, value):
    rec = dict(_r1()[0], **{field: value})  # synthetic
    with pytest.raises(IfDataContractError):
        parse_valores([rec], ano_mes="202406", tipo=1, relatorio="1")


def test_a_repeated_natural_key_raises_instead_of_keeping_one():
    rec = _r1()[0]
    with pytest.raises(IfDataContractError, match="repeats"):
        parse_valores([rec, dict(rec, Saldo=1.0)], ano_mes="202406", tipo=1, relatorio="1")


def test_register_maps_rows_and_keeps_the_8_digit_cnpj_root():
    records = _page("cadastro_202406.json")
    rows, dropped = parse_cadastro(records, ano_mes="202406")
    assert dropped == 0 and len(rows) == 3
    abc = next(r for r in rows if r["cod_inst"] == "28195667")
    assert abc["cnpj_instituicao_lider"] == "28195667"  # root as published, not padded
    assert abc["cod_conglomerado_prudencial"] == "C0080312"
    assert abc["tc"] == 3 and abc["data_inicio_atividade"] == 198312
    assert all(r["ano_mes"] == "202406" for r in rows)


def _dual_register():
    # Synthetic. One group carries the same financial and prudential code.
    common = dict(_page("cadastro_202406.json")[0], CodInst="C0000001",
                  CodConglomeradoFinanceiro="C0000001", CodConglomeradoPrudencial="C0000001")
    return (
        dict(common, NomeInstituicao="TESTE - FINANCEIRO", Atividade=None, DataInicioAtividade=201901),
        dict(common, NomeInstituicao="TESTE - PRUDENCIAL", Atividade="Banco", DataInicioAtividade=180001),
    )


def test_register_shared_group_code_keeps_all_source_rows_and_only_consensus_fields():
    fin, pru = _dual_register()
    rows, dropped = parse_cadastro([fin, pru, fin, pru], ano_mes="202406")
    row, = rows
    assert dropped == 0 and row["cod_inst"] == "C0000001"
    assert row["cnpj_instituicao_lider"] == fin["CnpjInstituicaoLider"]
    assert row["nome_instituicao"] is row["atividade"] is row["data_inicio_atividade"] is None
    assert row["source_variants"] == [fin, fin, pru, pru]
    assert parse_cadastro([pru, fin, pru, fin], ano_mes="202406") == (rows, 0)
    # A later unambiguous publication clears the previous variants on upsert.
    single, _ = parse_cadastro([pru], ano_mes="202406")
    assert single[0]["source_variants"] is None and single[0]["atividade"] == "Banco"


def test_register_preserves_identical_repeats_of_an_individual_institution():
    item = _page("cadastro_202406.json")[0]
    rows, dropped = parse_cadastro([item, item], ano_mes="202406")
    row, = rows
    assert dropped == 0 and row["nome_instituicao"] == item["NomeInstituicao"]
    assert row["source_variants"] == [item, item]


@pytest.mark.parametrize("change", [
    {"CnpjInstituicaoLider": "99999999"}, {"NomeInstituicao": "CONFLICT"},
    {"CodConglomeradoPrudencial": "C0000022"}, {"DataInicioAtividade": 202413},
])
def test_register_cannot_hide_an_unknown_conflict_or_invalid_duplicate(change):
    fin, pru = _dual_register()
    with pytest.raises(IfDataContractError):
        parse_cadastro([fin, dict(pru, **change)], ano_mes="202406")


def test_register_drops_a_cnpj_that_is_not_an_8_digit_root():
    rec = dict(_page("cadastro_202406.json")[0], CnpjInstituicaoLider="28.195.667/0001-06")  # synthetic
    rows, dropped = parse_cadastro([rec], ano_mes="202406")
    assert rows == [] and dropped == 1


def test_register_row_for_another_quarter_raises():
    rec = dict(_page("cadastro_202406.json")[0], Data="202403")  # synthetic
    with pytest.raises(IfDataContractError):
        parse_cadastro([rec], ano_mes="202406")


def test_quarter_helpers():
    from datetime import date

    assert f.recent_quarters(date(2026, 12, 17)) == ["202606", "202609"]
    assert f.recent_quarters(date(2026, 1, 1)) == ["202509", "202512"]
    assert f.quarters_between("201403", "201503") == ["201403", "201406", "201409", "201412", "201503"]
    with pytest.raises(ValueError):
        f.check_ano_mes("202405")


async def test_fetch_valores_sends_the_encoded_alias_parameters(monkeypatch):
    monkeypatch.setenv("BCB_IFDATA_PACE_SECONDS", "0")
    seen = {}

    async def fake_get(service, resource, params, *, paginate=True):
        seen.update(service=service, resource=resource, params=params, paginate=paginate)
        return []

    monkeypatch.setattr(f, "_olinda_get", fake_get)
    assert await f.fetch_valores("202406", 1, "2") == []
    assert seen["service"] == "IFDATA"
    assert seen["resource"].startswith("IfDataValores(AnoMes=@AnoMes,")
    assert seen["params"] == {"@AnoMes": "202406", "@TipoInstituicao": "1", "@Relatorio": "'2'"}
    assert seen["paginate"] is False


@pytest.mark.parametrize("field", ["Saldo", "Conta", "Grupo", "CodInst"])
def test_a_field_missing_from_the_page_raises_never_reads_as_null(field):
    rec = dict(_r1()[0])  # synthetic: the source renamed or dropped a field
    del rec[field]
    with pytest.raises(IfDataContractError, match="missing"):
        parse_valores([rec], ano_mes="202406", tipo=1, relatorio="1")


def test_a_register_field_missing_from_the_page_raises():
    rec = dict(_page("cadastro_202406.json")[0])  # synthetic
    del rec["CnpjInstituicaoLider"]
    with pytest.raises(IfDataContractError, match="missing"):
        parse_cadastro([rec], ano_mes="202406")


@pytest.mark.parametrize("value", [202413, 202400, 0, -194602, "2024-06"])
def test_an_activity_start_that_is_not_yyyymm_drops_the_row(value):
    rec = dict(_page("cadastro_202406.json")[0], DataInicioAtividade=value)  # synthetic
    rows, dropped = parse_cadastro([rec], ano_mes="202406")
    assert rows == [] and dropped == 1


def test_a_null_activity_start_stays_null():
    rec = dict(_page("cadastro_202406.json")[0], DataInicioAtividade=None)  # synthetic
    rows, dropped = parse_cadastro([rec], ano_mes="202406")
    assert dropped == 0 and rows[0]["data_inicio_atividade"] is None


@pytest.mark.parametrize("value,expected", [
    (1e-07, Decimal("1E-7")), (1.5e20, Decimal("1.5E+20")), (-3, Decimal("-3")),
])
def test_json_numbers_in_exponent_form_pass_the_validator(value, expected):
    rec = dict(_r1()[0], Saldo=value)  # synthetic
    rows, _, dropped = parse_valores([rec], ano_mes="202406", tipo=1, relatorio="1")
    assert dropped == 0 and rows[0]["saldo"] == expected


def test_the_validator_sees_every_saldo(monkeypatch):
    import src.parsers.bcb_ifdata as mod

    seen = []
    real = mod._validator.validate_field

    def spy(name, value, kind=None):
        seen.append((name, value, kind))
        return real(name, value, kind)

    monkeypatch.setattr(mod._validator, "validate_field", spy)
    rows, _, _ = parse_valores(_r1(), ano_mes="202406", tipo=1, relatorio="1")
    assert sum(1 for n, _, k in seen if n == "saldo" and k == "numeric") == sum(
        1 for r in rows if r["saldo"] is not None)
    seen.clear()
    parse_cadastro(_page("cadastro_202406.json"), ano_mes="202406")
    assert {n for n, _, _ in seen} >= {"cod_inst", "data_inicio_atividade", "tc"}

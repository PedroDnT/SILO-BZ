"""Synthetic monthly CDA fixtures for the offline BLC_5 audit (#1523)."""

import csv
import hashlib
import json
import sys
import zipfile
from datetime import date
from decimal import Decimal

import pytest

from scripts.audit_cda_bancos import audit, main
from src.fetchers.cvm_config import DatasetConfig
from src.parsers.fi_cda_bancos import positions
from src.parsers.mapping import FieldMapMismatch
from src.pipeline.daily_window import CDA_DOC_TYPES

PERIOD = date(2026, 8, 1)
MEMBER = "cda_fi_BLC_5_202608.csv"
HEADER = (
    "TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;DT_COMPTC;TP_APLIC;TP_ATIVO;EMISSOR;"
    "CNPJ_EMISSOR;DT_VENC;VL_MERC_POS_FINAL;CD_INDEXADOR_POSFX;PR_INDEXADOR_POSFX;"
    "PR_CUPOM_POSFX;PR_TAXA_PREFX;GRAU_RISCO;DT_RISCO;DT_CONFID_APLIC;EXTRA\n"
)
ROW = (
    'FIF;10.406.511/0001-61;2026-08-31;Depósito;CDB;"Banco; teste";'
    '00.000.000/0001-91;2026-09-30;100.01;DI1;102,5000;0;;AA;2026-07-01;;x\n'
)


def payload(rows=ROW, header=HEADER):
    return (header + rows).encode("latin-1")


def archive(tmp_path, members):
    path = tmp_path / "local.zip"
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def test_only_exact_member_and_unmodified_scheduled_set(tmp_path):
    cfg = DatasetConfig.FI_DATASETS
    assert cfg["cda_bancos"]["url_pattern"] == cfg["cda"]["url_pattern"]
    assert "BLC_1" in cfg["cda"]["csv_name_pattern"]
    assert "cda_bancos" not in CDA_DOC_TYPES
    path = archive(tmp_path, {
        MEMBER.replace("BLC_5", "BLC_1"): b"unread",
        "copy_" + MEMBER: b"unread", "data/" + MEMBER: payload(),
        "cda_fi_CONFID_202608.csv": b"unread",
    })
    report = audit(path, PERIOD)
    assert report == audit(path, PERIOD)
    assert report["source_rows"] == 1
    assert report["archive_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert report["member_sha256"] == hashlib.sha256(payload()).hexdigest()
    assert report["member"] == "data/" + MEMBER


@pytest.mark.parametrize("names", [
    ["old_" + MEMBER], [MEMBER.replace("08.csv", "09.csv")],
    [MEMBER, "other/" + MEMBER.lower()], ["cda_fi_BLC_5_2026.csv"],
    ["cda_fi_BLC_6_202608.csv"],
])
def test_no_fallback(tmp_path, names):
    with pytest.raises(ValueError, match="exactly one"):
        audit(archive(tmp_path, dict.fromkeys(names, payload())), PERIOD)


@pytest.mark.parametrize("header", [HEADER, HEADER.replace("_FUNDO_CLASSE", "_FUNDO")])
def test_fields_and_original_report_date(header):
    row, = positions(payload(header=header), PERIOD)
    assert row["cnpj"] == "10406511000161"
    assert row["issuer_as_filed"] == "00.000.000/0001-91"
    assert row["cnpj_emissor"] == "00000000000191"
    assert row["emissor"] == "Banco; teste"
    assert row["tp_aplic"] == "Depósito"
    assert row["period"] == PERIOD and row["dt_comptc"] == date(2026, 8, 31)
    assert row["dt_venc"] == date(2026, 9, 30)
    assert row["pr_indexador_posfx"] == Decimal("102.5000")
    assert row["pr_cupom_posfx"] == 0 and row["pr_taxa_prefx"] is None
    assert row["grau_risco"] == "AA" and row["dt_risco"] == date(2026, 7, 1)
    assert row["raw"]["EXTRA"] == "x"


def test_multiplicity_and_key_loss(tmp_path):
    data = payload(ROW * 2 + ROW.replace("102,5000", "103"))
    first, second, third = positions(data, PERIOD)
    assert first["row_hash"] == second["row_hash"] != third["row_hash"]
    assert first["source_record"] != second["source_record"]
    report = audit(archive(tmp_path, {MEMBER: data}), PERIOD)
    assert report["identical_extra_rows"] == 1
    assert report["excess_rows_by_fund_issuer_maturity"] == 2
    assert report["reported_brl"] == "300.03"


@pytest.mark.parametrize("value", ["12345678901", "A00000000000191", "AB123456000191",
                                   "00000000000190", ""])
def test_never_invent_an_issuer(tmp_path, value):
    data = payload(ROW.replace("00.000.000/0001-91", value))
    row, = positions(data, PERIOD)
    assert row["cnpj_emissor"] is None
    report = audit(archive(tmp_path, {MEMBER: data}), PERIOD)
    assert report["unresolved_issuer_brl"] == "100.01"
    assert report["missing_issuer"] == int(not value)
    assert report["invalid_or_unsupported_issuer"] == int(bool(value))
    if value:
        assert value not in json.dumps(report)


@pytest.mark.parametrize("bad", [
    ROW.replace("10.406.511/0001-61", "A10406511000161"),
    ROW.replace("2026-08-31", "2026-07-31"),
    ROW.replace("2026-09-30", "2026-09-31"),
    ROW.replace("100.01", "NaN"), ROW.replace("100.01", "1.2.3"),
    ROW.replace("100.01", "inf"), ROW.rstrip() + ";extra", ROW[:-4], '"open',
])
def test_invalid_late_row_aborts_entire_report(tmp_path, bad):
    with pytest.raises((ValueError, csv.Error)):
        audit(archive(tmp_path, {MEMBER: payload(ROW + bad)}), PERIOD)


@pytest.mark.parametrize("data", [
    b"", payload(""), payload(header=HEADER.replace("CNPJ_EMISSOR", "CPF_CNPJ_EMISSOR")),
    payload(header=HEADER.replace("EXTRA", "CNPJ_FUNDO")),
    payload(header=HEADER.replace("EXTRA", "DT_COMPTC")),
])
def test_header_drift_or_empty_member(data):
    with pytest.raises((ValueError, FieldMapMismatch)):
        list(positions(data, PERIOD))


def test_missing_is_not_zero(tmp_path):
    for cell, expected in [("", None), ("0", "0")]:
        data = payload(ROW.replace("100.01", cell))
        report = audit(archive(tmp_path, {MEMBER: data}), PERIOD)
        assert report["reported_brl"] == expected
        assert report["missing_market_value"] == int(not cell)


def test_cli_cumulative_from_actual_reporting_date(tmp_path, monkeypatch, capsys):
    dates = ["2026-08-30", "2026-09-30", "2026-11-29", "2027-02-27", "2027-02-28", ""]
    data = payload("".join(ROW.replace("2026-09-30", d) for d in dates))
    path = archive(tmp_path, {MEMBER: data})
    monkeypatch.setattr(sys, "argv", ["audit", str(path), "--month", "2026-08"])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["valued_rows_without_maturity"] == 1
    assert report["cumulative_maturing_brl"] == {"30": "100.01", "90": "200.02", "180": "300.03"}


def test_unvalued_unresolved_exposure_is_unknown(tmp_path):
    data = payload(ROW + ROW.replace("100.01", "").replace("00.000.000/0001-91", ""))
    report = audit(archive(tmp_path, {MEMBER: data}), PERIOD)
    assert report["reported_brl"] == "100.01"
    assert report["unresolved_issuer_without_value"] == 1
    assert report["unresolved_issuer_brl"] is None


def test_truncated_zip(tmp_path):
    path = archive(tmp_path, {MEMBER: payload()})
    path.write_bytes(path.read_bytes()[:-12])
    with pytest.raises(zipfile.BadZipFile):
        audit(path, PERIOD)

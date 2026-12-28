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
                                   "00000000000190", "12345678000190", ""])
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
    payload(header=HEADER.replace("DT_CONFID_APLIC", "UNKNOWN_EMBARGO")),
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


def test_isolated_plan_before_connection(monkeypatch, tmp_path):
    import asyncio
    from argparse import Namespace
    from unittest.mock import AsyncMock, Mock

    from src.pipeline import run_backfill
    from src.pipeline.gaps import bank_revision_months

    db = "postgresql://127.0.0.1/silo_blc5_test"
    path = archive(tmp_path, {MEMBER: payload()})
    pin = audit(path, PERIOD)
    args = dict(entity="fi", doc_type="cda_bancos", cvm_only=True, start_year=2026,
                end_year=2026, months="2026-08", blc5_receipt=json.dumps(pin),
                blc5_archive=str(path))
    constructor = Mock()
    constructor.return_value.backfill = AsyncMock()
    monkeypatch.setattr(run_backfill, "CVMIngestor", constructor)
    for url, changes in [
        (db, {"months": "2026-07,2026-08"}), (db, {"months": "2026-07"}),
        (db, {"repair_gaps": True}), (db, {"include_b3": True}), (db, {"blc5_receipt": "{}"}),
        (db, {"doc_type": "cda"}), (db + "?host=other", {}),
        (db.replace("127.0.0.1", "127.0.0.1:5432,other"), {}),
        (db.replace("127.0.0.1", "other"), {}), (db.replace("silo_blc5_test", "postgres"), {}),
    ]:
        monkeypatch.setenv("POSTGRES_URL", url)
        with pytest.raises(SystemExit):
            asyncio.run(run_backfill.main(Namespace(**(args | changes))))
    constructor.assert_not_called()
    monkeypatch.setenv("POSTGRES_URL", db)
    asyncio.run(run_backfill.main(Namespace(**args)))
    constructor.return_value.backfill.assert_awaited_once_with(
        2026, 2026, "fi", "cda_bancos", [(2026, 8)], bank_receipt=pin, bank_archive=path.read_bytes())
    months = bank_revision_months(date(2026, 12, 27))
    assert len(months) == 12 and months[0] == date(2026, 11, 1) and months[-1] == date(2025, 12, 1)


def test_portfolio_bank_coverage():
    from src.portfolio.client import FakeClient
    from src.portfolio.identify import LineId
    from src.portfolio.lookthrough import compute_lookthrough
    from src.portfolio.statement import Position

    def line(i, tipo, value, issuer=None, **kw):
        return LineId(Position(i, i, "example", tipo, None, None, None, Decimal(value),
                               date(2026, 12, 27), emissor=issuer), **kw)

    bank = "00000000000191"
    fund = "10406511000161"
    lines = [line(1, "fundo", 1000, kind="fund", cnpj=fund),
             line(2, "fundo", 500, kind="fund", cnpj=bank),
             line(3, "CDB", 300, "00.000.000/0001-91"),
             line(4, "LCI", 100, "name only", issuer_cnpj=bank, issuer_source={"data_date": "2027-01-01"}),
             line(5, "LCA", 100, bank, issuer_cnpj=fund, issuer_source={"data_date": "2026-12-01"})]
    row = dict(asset_kind="bank_credit", block=5, issuer_cnpj=bank, weight_in_root="0.25",
               maturity="2027-01-12", indexer_code="DI1", tp_ativo="CDB", depth=1, period="2026-08-01")
    api = FakeClient({"portfolio_lookthrough": [{"rows": [
        row, dict(row, weight_in_root="0.05", issuer_cnpj="00000000", maturity="2027-04-01"),
        dict(row, weight_in_root=None), dict(row, is_cycle=True),
    ]}]})
    section, _ = compute_lookthrough(lines, api, PERIOD, 3)
    b = section["bank_credit"]
    assert (b["portfolio_brl"], b["explained_before_brl"], b["explained_after_brl"]) == (2000, 500, 950)
    assert (b["explained_before_pct"], b["explained_after_pct"], b["residual_brl"]) == (25, 47.5, 1050)
    assert b["incomplete_lines"] == [1, 2] and b["bank_rows_without_weight"] == 2
    assert (b["matched_gross_brl"], b["unidentified_gross_brl"], b["issuer_match_pct"]) == (675, 275, 71.0526)
    issuer, = b["establishments"]
    assert (issuer["cnpj"], issuer["direct_brl"], issuer["via_funds_brl"]) == (bank, 300, 375)
    assert b["breakdown"]["cumulative_maturing_brl"] == {"30": 375, "90": 375, "180": 450}
    assert b["breakdown"]["unknown_maturity_brl"] == 500
    assert b["breakdown"]["indexer_brl"]["DI1"] == 450


def test_bank_versions_local_postgres(tmp_path, monkeypatch):
    import os
    from concurrent.futures import ThreadPoolExecutor

    from src.pipeline.bank_month import local_target
    from src.pipeline.gaps import bank_release_health
    from src.pipeline.ingest_fi import ingest_fi_cda_bancos
    from src.store import cda_bancos
    from src.store.pg_client import _PgClient

    url = os.getenv("SILO_TEST_BLC5_DATABASE_URL")
    if not url:
        pytest.skip("requires disposable local SILO_TEST_BLC5_DATABASE_URL with migration 116")
    local_target(url)
    db = _PgClient(url)
    period = date(2025, 8, 1)
    assert bank_release_health(db, period) == {"status": "unloaded"}

    def sample(rows):
        path = archive(tmp_path, {MEMBER.replace("2026", "2025"): payload(rows.replace("2026", "2025"))})
        return path.read_bytes(), audit(path, period)

    def send(item, previous_id=0):
        data, pin = item
        return ingest_fi_cda_bancos(db, data, period, dict(pin, previous_id=previous_id), "offline")

    def health():
        return bank_release_health(db, period)

    other = ROW.replace("10.406.511/0001-61", "00.000.000/0001-91").replace("100.01", "")
    invalid = ROW.replace("00.000.000/0001-91", "12345678901")
    a = sample(ROW * 2 + other + invalid)
    b = sample(ROW + other)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(send, [a, a])) == [4, 4]
        first = health()
        assert first["unresolved"] == 1 and first["brl"] == Decimal("300.03")
        prev = first["release_id"]
        with pytest.raises(ValueError, match="hashes"):
            send((b[0], a[1]), prev)
        with pytest.raises(ValueError, match="missing previously"):
            send(sample(ROW), prev)
        with pytest.raises(ValueError, match="occurrence count"):
            send((b[0], dict(b[1], source_rows=3)), prev)
        with monkeypatch.context() as patch:
            def abort(*args):
                raise RuntimeError("before commit")
            patch.setattr(cda_bancos, "_check", abort)
            with pytest.raises(RuntimeError, match="before commit"):
                send(b, prev)
        assert health() == first
        assert send(b, prev) == 2
        second = health()
        with pytest.raises(ValueError, match="stale"):
            send(a, prev)
        assert send(a, second["release_id"]) == 4
        with db.cursor() as cur:
            cur.execute("""SELECT first_observed_at, source_rows, reported_brl
                           FROM cvm_fi_cda_bancos_release WHERE period=%s ORDER BY first_observed_at""", (period,))
            versions = cur.fetchall()
            assert [v[1] for v in versions] == [4, 2, 4]
            assert versions[0][0] < versions[1][0] < versions[2][0]
            cur.execute("""SELECT count(*) FROM cvm_fi_cda_bancos WHERE period=%s
                           AND cnpj_emissor IS NULL AND issuer_as_filed IS NULL AND emissor IS NULL""", (period,))
            assert cur.fetchone()[0] == 2
    finally:
        with db.cursor() as cur, cur.connection:
            cur.execute("DELETE FROM cvm_fi_cda_bancos WHERE period=%s", (period,))
            cur.execute("DELETE FROM cvm_fi_cda_bancos_release WHERE period=%s", (period,))
        db.closeall()


def test_bank_dispatch_has_no_path_to_shared_database():
    from pathlib import Path

    import yaml

    jobs = yaml.safe_load(Path(".github/workflows/backfill.yml").read_text())["jobs"]
    local = jobs.pop("bank-rehearsal")
    assert "secrets." not in str(local)
    assert "127.0.0.1:5432/silo_blc5_test" in local["env"]["POSTGRES_URL"]
    for name, job in jobs.items():
        guard = job.get("if", "")
        if "always()" in guard and "needs.apply-schema.result == 'success'" in guard:
            continue
        if name in ("apply-schema", "cvm-preflight") or "always()" in guard:
            assert "inputs.fi_doc_type != 'cda_bancos'" in guard and "inputs.blc5_receipt == ''" in guard
        else:
            assert "apply-schema" in job["needs"]

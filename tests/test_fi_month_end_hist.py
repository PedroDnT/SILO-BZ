"""Offline tests for the pre-2019 FI month-end reduction (#1286 step 3)."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest

from src.pipeline.ingest_fi import ingest_fi_month_end_hist, reduce_fi_month_end

HDR = "CNPJ_FUNDO;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST"


def _rows(*lines):
    cols = HDR.split(";")
    return [dict(zip(cols, line.split(";"))) for line in lines]


def test_keeps_last_report_and_sums_flows():
    rows = _rows(
        "00.000.432/0001-00;2012-06-01;100.00;10.0;100.00;5.00;0.00;10",
        "00.000.432/0001-00;2012-06-29;110.00;11.0;110.00;1.00;2.00;12",
        "00.000.432/0001-00;2012-06-15;105.00;10.5;105.00;;3.00;11",
        "00.017.024/0001-53;2012-06-20;50.00;5.0;50.00;;;",
        "00.017.024/0001-53;2012-06-29;50.00;0;50.00;;;",
        "00.000.746/0001-03;2012-06-29;50.00;;50.00;;;",
    )
    recs, dropped = reduce_fi_month_end(rows, 2012, 6)
    assert dropped == 0
    by = {r["cnpj"]: r for r in recs}
    a = by["00000432000100"]
    assert a["competencia"] == date(2012, 6, 1)
    assert a["dt_comptc_last"] == date(2012, 6, 29)
    assert a["vl_quota"] == Decimal("11.0")
    assert a["nr_cotst"] == 12
    assert a["captc_mes"] == Decimal("6.00")
    assert a["resg_mes"] == Decimal("5.00")
    assert a["n_reports"] == 3
    b = by["00017024000153"]
    # a zero quota is not a price: the earlier valid report is the month-end
    assert b["vl_quota"] == Decimal("5.0")
    assert b["captc_mes"] is None and b["resg_mes"] is None
    assert b["dt_comptc_last"] == date(2012, 6, 20)
    assert "00000746000103" not in by    # no priced report: no row


def test_drops_bad_cnpj_bad_date_and_other_month():
    rows = _rows(
        "00.000.432/0001-00;2012-06-29;1;1;1;0;0;1",
        "123;2012-06-29;1;1;1;0;0;1",
        "00.000.432/0001-00;29/06/2012x;1;1;1;0;0;1",
        "00.000.432/0001-00;2012-07-02;1;2;1;0;0;1",
    )
    recs, dropped = reduce_fi_month_end(rows, 2012, 6)
    assert dropped == 3
    assert len(recs) == 1 and recs[0]["vl_quota"] == Decimal("1")


def test_header_without_quota_raises():
    rows = [{"CNPJ_FUNDO": "00.000.432/0001-00", "DT_COMPTC": "2012-06-29"}]
    with pytest.raises(Exception):
        reduce_fi_month_end(rows, 2012, 6)


def test_ingest_upserts_on_fund_month_key():
    rows = _rows("00.000.432/0001-00;2012-06-29;1;1;1;0;0;1")
    seen = {}

    def _fake(conn, table, recs, conflict_columns):
        seen.update(table=table, n=len(recs), key=conflict_columns)
        return len(recs)

    with patch("src.pipeline.ingest_fi.upsert_rows", side_effect=_fake):
        assert ingest_fi_month_end_hist(object(), rows, 2012, 6) == 1
    assert seen == {"table": "cvm_fi_month_end_hist", "n": 1, "key": "cnpj,competencia"}


def test_migration_and_schema_define_the_table():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "src/store"
    for text in ((root / "migrations/94_fi_month_end_hist.sql").read_text(),
                 (root / "schema.sql").read_text()):
        assert "CREATE TABLE IF NOT EXISTS cvm_fi_month_end_hist" in text
        assert "CONSTRAINT uq_fi_month_end_hist UNIQUE (cnpj, competencia)" in text

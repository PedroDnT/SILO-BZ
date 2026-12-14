"""Unit tests for src/pipeline/mapped_ingest.py and the mapped-ingest refactor."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.parsers.mapping import FieldMapMismatch, map_rows
from src.pipeline.mapped_ingest import ingest_mapped_rows

_SAMPLE_MAP = {
    "cnpj":   (["CNPJ_FUNDO"], "cnpj"),
    "seq":    (["SEQ"], "int"),
    "valor":  (["VALOR"], "numeric"),
}


def _capture():
    calls = []

    def upsert(conn, table, rows, **kw):
        calls.append((conn, table, rows, kw))
        return len(rows)

    return calls, upsert


def test_maps_filters_transforms_and_upserts():
    calls, upsert = _capture()
    seen_counts = []

    raw_rows = [
        {"CNPJ_FUNDO": "12.345.678/0001-90", "SEQ": "0", "VALOR": "10.5", "EXTRA": "keep"},
        {"CNPJ_FUNDO": "", "SEQ": "1", "VALOR": "20.0", "EXTRA": "drop-cnpj"},
        {"CNPJ_FUNDO": "12.345.678/0001-90", "SEQ": "", "VALOR": "30.0", "EXTRA": "drop-seq"},
        {"CNPJ_FUNDO": "98.765.432/0001-10", "SEQ": "2", "VALOR": "-5.0", "EXTRA": "drop-neg"},
    ]

    def drop_negative(typed, _residual, _row):
        if typed["valor"] is not None and typed["valor"] < 0:
            return None
        return typed

    conn = MagicMock()
    n = ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_SAMPLE_MAP,
        table="my_table",
        conflict=("cnpj", "seq"),
        dataset="test/sample",
        required=("cnpj", "seq"),
        extra_fields={"source": "unit"},
        require_truthy=("cnpj",),
        require_not_none=("seq",),  # SEQ=0 must survive
        transform=drop_negative,
        on_complete=lambda total, kept: seen_counts.append((total, kept)),
        upsert=upsert,
    )

    assert n == 1
    assert seen_counts == [(4, 1)]
    assert len(calls) == 1
    got_conn, table, rows, kw = calls[0]
    assert got_conn is conn
    assert table == "my_table"
    assert kw["conflict_columns"] == "cnpj,seq"
    assert rows == [{
        "cnpj": "12345678000190",
        "seq": 0,
        "valor": 10.5,
        "source": "unit",
        "raw": {"EXTRA": "keep"},
    }]


def test_keep_raw_false_omits_raw_column():
    calls, upsert = _capture()
    n = ingest_mapped_rows(
        MagicMock(),
        [{"CNPJ_FUNDO": "12345678000190", "SEQ": "1", "EXTRA": "ignored"}],
        field_map=_SAMPLE_MAP,
        table="my_table",
        conflict="cnpj,seq",
        dataset="test/sample",
        required=("cnpj",),
        keep_raw=False,
        upsert=upsert,
    )
    assert n == 1
    assert "raw" not in calls[0][2][0]


def test_empty_or_all_dropped_skips_upsert():
    calls, upsert = _capture()
    n = ingest_mapped_rows(
        MagicMock(),
        [{"CNPJ_FUNDO": "", "SEQ": "1"}],
        field_map=_SAMPLE_MAP,
        table="my_table",
        conflict=("cnpj",),
        dataset="test/sample",
        required=("cnpj",),
        require_truthy=("cnpj",),
        upsert=upsert,
    )
    assert n == 0
    assert calls == []


def test_validate_drops_rows_before_coercion():
    """validate() sees the raw row first: a dropped row is never coerced."""
    calls, upsert = _capture()
    rows = [
        # 400 digits: int(float(...)) is int(inf) -> OverflowError if coerced.
        {"CNPJ_FUNDO": "123", "SEQ": "9" * 400},
        {"CNPJ_FUNDO": "12345678000190", "SEQ": "1"},
    ]
    n = ingest_mapped_rows(
        MagicMock(),
        rows,
        field_map=_SAMPLE_MAP,
        table="my_table",
        conflict=("cnpj",),
        dataset="test/sample",
        required=("cnpj",),
        validate=lambda row: len(row["CNPJ_FUNDO"]) == 14,
        upsert=upsert,
    )
    assert n == 1
    assert [r["cnpj"] for r in calls[0][2]] == ["12345678000190"]


@pytest.mark.parametrize(
    "bad",
    [
        {"CNPJ_FUNDO_CLASSE": "123"},          # short CNPJ
        {"DT_COMPTC": "not-a-date"},           # unparseable date
    ],
)
def test_fidc_mensal_drops_invalid_row_with_overflowing_nr_cotst(monkeypatch, caplog, bad):
    """An invalid row whose NR_COTST overflows int is dropped and counted;
    it must not abort the slice before the valid rows are written."""
    captured = {}

    def fake_upsert(conn, table, records, conflict_columns):
        captured["records"] = records
        return len(records)

    monkeypatch.setattr("src.pipeline.ingest_fidc.upsert_rows", fake_upsert)
    from src.pipeline.ingest_fidc import ingest_fidc_mensal

    good = {
        "TP_FUNDO_CLASSE": "Classe",
        "CNPJ_FUNDO_CLASSE": "12345678000190",
        "DENOM_SOCIAL": "FUNDO TESTE FIDC",
        "DT_COMPTC": "2026-07-31",
        "TAB_IV_A_VL_PL": "1000000,00",
        "NR_COTST": "10",
    }
    invalid = {**good, "NR_COTST": "9" * 400, **bad}

    with caplog.at_level("INFO", logger="src.pipeline.ingest_fidc"):
        n = ingest_fidc_mensal(None, [invalid, good])

    assert n == 1
    assert captured["records"][0]["cnpj"] == "12345678000190"
    assert captured["records"][0]["nr_cotst"] == 10
    assert "1 row(s) dropped by validation" in caplog.text


def test_post_process_can_transform_or_empty_batch():
    calls, upsert = _capture()
    n = ingest_mapped_rows(
        MagicMock(),
        [{"CNPJ_FUNDO": "12345678000190", "SEQ": "1"}],
        field_map=_SAMPLE_MAP,
        table="my_table",
        conflict=("cnpj",),
        dataset="test/sample",
        required=("cnpj",),
        post_process=lambda _rows: [],
        upsert=upsert,
    )
    assert n == 0
    assert calls == []


def test_header_drift_raises_field_map_mismatch():
    calls, upsert = _capture()
    with pytest.raises(FieldMapMismatch):
        ingest_mapped_rows(
            MagicMock(),
            [{"WRONG_COL": "1"}],
            field_map=_SAMPLE_MAP,
            table="my_table",
            conflict=("cnpj",),
            dataset="test/sample",
            required=("cnpj",),
            upsert=upsert,
        )
    assert calls == []


def test_ingest_fii_reuses_mapping_row_hash():
    from src.pipeline import ingest_fii

    assert not hasattr(ingest_fii, "_row_hash")


def test_ingest_modules_do_not_call_private_validator_methods():
    for name in ("ingest_fi.py", "ingest_fidc.py"):
        body = Path("src/pipeline").joinpath(name).read_text(encoding="utf-8")
        assert "_validate_" not in body, f"{name} calls private _validate_* directly"


def test_alias_choice_is_per_row_and_header_order_is_significant():
    field_map = {"name": (["new", "old"], "text")}
    rows = [
        {"NEW": "first", "old": "legacy"},
        {"NEW": "NA", "old": "fallback"},
        {"old": "alone"},
        {"NEW": "shadowed", "New": "last"},
        {"New": "shadowed", "NEW": "last"},
    ]
    assert [(typed["name"], raw) for _, typed, raw in map_rows(rows, field_map)] == [
        ("first", {"old": "legacy"}),
        ("fallback", {"NEW": "NA"}),
        ("alone", {}),
        ("last", {"NEW": "shadowed"}),
        ("last", {"New": "shadowed"}),
    ]

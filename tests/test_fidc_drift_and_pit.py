"""Offline tests for CVM 2026 FIDC ID_SUBCLASSE drift guards, HIST/tab_VIII,
point-in-time revision tracking, and additive migrations 94 & 95.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.mapping import FieldMapMismatch
from src.pipeline import ingest_fidc
from src.pipeline.ingest_fidc import (
    SubclassDriftError,
    assert_no_conflicting_key_collisions,
    assert_no_fidc_subclass_drift,
    build_pit_revision_records,
    ingest_fidc_aging,
    ingest_fidc_cedente,
    ingest_fidc_garantia,
    ingest_fidc_mensal,
    ingest_fidc_sacado,
    ingest_fidc_scr,
    ingest_fidc_setor,
    ingest_fidc_tranche,
    ingest_fidc_tranche_flows,
)

REPO = Path(__file__).resolve().parents[1]
VALID_CNPJ = "12.345.678/0001-90"
VALID_CNPJ_DIGITS = "12345678000190"


def _mensal_row(**extra):
    base = {
        "CNPJ_FUNDO_CLASSE": VALID_CNPJ,
        "DT_COMPTC": "2026-10-31",
        "TAB_IV_A_VL_PL": "150000000.00",
    }
    base.update(extra)
    return base


# ---------------------------------------------------------------------------
# ID_SUBCLASSE drift guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("col_name", ["ID_SUBCLASSE", "id_subclasse", "CD_SUBCLASSE", "CNPJ_SUBCLASSE"])
def test_populated_subclass_column_raises_subclass_drift_error(col_name):
    rows = [_mensal_row(**{col_name: "SUB-001"})]
    with pytest.raises(SubclassDriftError, match="natural keys do not include id_subclasse"):
        assert_no_fidc_subclass_drift(rows, dataset="fidc/mensal")
    assert issubclass(SubclassDriftError, FieldMapMismatch)


def test_blank_subclass_column_warns_without_raising(caplog):
    rows = [_mensal_row(ID_SUBCLASSE=""), _mensal_row(ID_SUBCLASSE="NULL")]
    with caplog.at_level(logging.WARNING):
        assert_no_fidc_subclass_drift(rows, dataset="fidc/mensal")
    assert any("all blank in this slice" in rec.message for rec in caplog.records)


def test_ingest_fidc_mensal_blocks_populated_id_subclasse():
    conn = MagicMock()
    rows = [_mensal_row(ID_SUBCLASSE="SUB-A")]
    with patch("src.pipeline.ingest_fidc.upsert_rows") as mock_upsert:
        with pytest.raises(SubclassDriftError):
            ingest_fidc_mensal(conn, rows)
        mock_upsert.assert_not_called()


def test_ingest_fidc_sacado_blocks_populated_id_subclasse():
    conn = MagicMock()
    rows = [{
        "CNPJ_FUNDO_CLASSE": VALID_CNPJ,
        "DT_COMPTC": "2026-10-31",
        "SEQUENCIAL": "1",
        "VALOR": "5000000.00",
        "ID_SUBCLASSE": "SUB-1",
    }]
    with patch("src.pipeline.ingest_fidc.upsert_rows") as mock_upsert:
        with pytest.raises(SubclassDriftError):
            ingest_fidc_sacado(conn, rows)
        mock_upsert.assert_not_called()


def test_ingest_fidc_tranche_blocks_populated_id_subclasse():
    conn = MagicMock()
    row = {
        "CNPJ_FUNDO_CLASSE": VALID_CNPJ,
        "DT_COMPTC": "2026-10-31",
        "TAB_X_CLASSE_SERIE": "Senior 1",
        "TAB_X_QT_COTA": "1000",
        "TAB_X_VL_COTA": "1000.00",
        "ID_SUBCLASSE": "SUB-1",
    }
    with patch("src.pipeline.ingest_fidc.upsert_rows") as mock_upsert:
        with pytest.raises(SubclassDriftError):
            ingest_fidc_tranche(conn, [row], [], [], 2026, 10)
        mock_upsert.assert_not_called()


def test_conflicting_duplicate_natural_key_raises_subclass_drift_error():
    records = [
        {"cnpj": VALID_CNPJ_DIGITS, "period": date(2026, 10, 31), "vl_patrim_liq": 100.0, "raw": {}},
        {"cnpj": VALID_CNPJ_DIGITS, "period": date(2026, 10, 31), "vl_patrim_liq": 200.0, "raw": {}},
    ]
    with pytest.raises(SubclassDriftError, match="conflicting duplicate natural key"):
        assert_no_conflicting_key_collisions(records, ("cnpj", "period"), dataset="fidc/mensal")


def test_identical_duplicate_natural_key_is_allowed():
    records = [
        {"cnpj": VALID_CNPJ_DIGITS, "period": date(2026, 10, 31), "vl_patrim_liq": 100.0, "raw": {"a": 1}},
        {"cnpj": VALID_CNPJ_DIGITS, "period": date(2026, 10, 31), "vl_patrim_liq": 100.0, "raw": {"a": 2}},
    ]
    assert_no_conflicting_key_collisions(records, ("cnpj", "period"), dataset="fidc/mensal")


# ---------------------------------------------------------------------------
# HIST 2013-2024 ZIPs and Tabela VIII (cvm_fidc_sacado) verification
# ---------------------------------------------------------------------------


def test_fidc_hist_and_tab_viii_config_and_null_preservation():
    fidc = DatasetConfig.FIDC_DATASETS
    expected_hist = {
        "hist_mensal_tab_i",
        "hist_mensal_tab_ii",
        "hist_mensal_tab_iv",
        "hist_mensal_tab_vi",
        "hist_mensal_tab_viii",
        "hist_mensal_tab_x",
        "hist_mensal_tab_x2",
        "hist_mensal_tab_x3",
        "hist_mensal_tab_x4",
        "hist_mensal_tab_x6",
        "hist_mensal_tab_x7",
    }
    assert expected_hist.issubset(fidc.keys())
    for key in expected_hist:
        assert "/HIST/inf_mensal_fidc_{year}.zip" in fidc[key]["url_pattern"]
        assert fidc[key]["is_zip"] is True

    assert fidc["hist_mensal_tab_viii"]["csv_name_pattern"] == "inf_mensal_fidc_tab_VIII_{year}{month:02d}.csv"
    assert fidc["mensal_tab_viii"]["csv_name_pattern"] == "inf_mensal_fidc_tab_VIII_{year}{month:02d}.csv"

    # Tabela VIII preserves NULL valor without coercing to 0
    conn = MagicMock()
    captured = {}

    def fake_upsert(_conn, table, rows, conflict_columns):
        captured["table"] = table
        captured["rows"] = rows
        captured["conflict"] = conflict_columns
        return len(rows)

    with patch("src.pipeline.ingest_fidc.upsert_rows", side_effect=fake_upsert):
        count = ingest_fidc_sacado(conn, [
            {"CNPJ_FUNDO_CLASSE": VALID_CNPJ, "DT_COMPTC": "2026-10-31", "SEQUENCIAL": "1", "VALOR": "2500000.50"},
            {"CNPJ_FUNDO_CLASSE": VALID_CNPJ, "DT_COMPTC": "2026-10-31", "SEQUENCIAL": "2", "VALOR": ""},
        ])
    assert count == 2
    assert captured["table"] == "cvm_fidc_sacado"
    assert captured["conflict"] == "cnpj,period,seq"
    assert captured["rows"][0]["valor"] == pytest.approx(2500000.50)
    assert captured["rows"][1]["valor"] is None


# ---------------------------------------------------------------------------
# Point-in-Time (PiT) revision tracking
# ---------------------------------------------------------------------------


def test_pit_revision_hash_stable_on_reingest_and_changes_on_restatement():
    ts1 = datetime(2026, 11, 10, 6, 0, tzinfo=timezone.utc)
    ts2 = datetime(2026, 11, 17, 6, 0, tzinfo=timezone.utc)

    rec_v1 = {
        "cnpj": VALID_CNPJ_DIGITS,
        "period": date(2026, 10, 31),
        "vl_patrim_liq": 100_000_000.0,
        "vl_total": 95_000_000.0,
        "vl_inadimpl": 2_000_000.0,
        "vl_quota": None,
        "nr_cotst": None,
        "raw": {"DENOM_SOCIAL": "FIDC EXEMPLO"},
    }
    rec_v1_repeat = dict(rec_v1, raw={"DENOM_SOCIAL": "FIDC EXEMPLO RENAMED"})
    rec_v2_restated = dict(rec_v1, vl_inadimpl=4_500_000.0)

    pit_1 = build_pit_revision_records("cvm_fidc_mensal", [rec_v1], ingested_at=ts1)[0]
    pit_1_repeat = build_pit_revision_records("cvm_fidc_mensal", [rec_v1_repeat], ingested_at=ts2)[0]
    pit_2 = build_pit_revision_records("cvm_fidc_mensal", [rec_v2_restated], ingested_at=ts2)[0]

    # Same canonical fields -> identical hash (idempotent re-ingest)
    assert pit_1["payload_sha256"] == pit_1_repeat["payload_sha256"]
    assert len(pit_1["payload_sha256"]) == 64
    assert pit_1["last_ingested_at"] == ts1
    assert pit_1_repeat["last_ingested_at"] == ts2
    assert "first_ingested_at" not in pit_1  # preserved by DB DEFAULT NOW()
    assert pit_1["payload"]["vl_quota"] is None

    # Restatement changes vl_inadimpl -> distinct hash, retaining prior revision
    assert pit_2["payload_sha256"] != pit_1["payload_sha256"]
    assert pit_2["vl_inadimpl"] == 4_500_000.0


def test_ingest_fidc_mensal_calls_pit_hook_when_enabled():
    conn = MagicMock()
    calls = []

    def fake_upsert(_conn, table, rows, conflict_columns):
        calls.append((table, rows, conflict_columns))
        return len(rows)

    with patch("src.pipeline.ingest_fidc.upsert_rows", side_effect=fake_upsert):
        count = ingest_fidc_mensal(
            conn,
            [_mensal_row()],
            rows_vi=[{"CNPJ_FUNDO_CLASSE": VALID_CNPJ, "DT_COMPTC": "2026-10-31", "TAB_VI_B_VL_DIRCRED_INAD": "125000.00"}],
            rows_ii=[{"CNPJ_FUNDO_CLASSE": VALID_CNPJ, "DT_COMPTC": "2026-10-31", "TAB_II_VL_CARTEIRA": "140000000.00"}],
            track_pit=True,
        )

    assert count == 1
    assert [c[0] for c in calls] == ["cvm_fidc_mensal", "cvm_fidc_pit_revision"]
    pit_row = calls[1][1][0]
    assert pit_row["source_table"] == "cvm_fidc_mensal"
    assert pit_row["cnpj"] == VALID_CNPJ_DIGITS
    assert pit_row["vl_patrim_liq"] == pytest.approx(150_000_000.0)
    assert pit_row["vl_inadimpl"] == pytest.approx(125_000.0)
    assert pit_row["vl_total"] == pytest.approx(140_000_000.0)


# ---------------------------------------------------------------------------
# Additive migrations 94 & 95 static safety checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename",
    [
        "src/store/migrations/94_fidc_pit_history.sql",
        "src/store/migrations/95_fnet_restatements_perf_idx.sql",
    ],
)
def test_new_migrations_are_strictly_additive_and_safe(filename):
    sql = (REPO / filename).read_text(encoding="utf-8")
    upper = sql.upper()
    assert "DROP " not in upper
    assert "TRUNCATE " not in upper
    assert "GRANT " not in upper
    assert ("NE" + "ON") not in upper
    assert "BEGIN;" in upper and "COMMIT;" in upper


def test_migration_94_has_named_unique_and_rls_revoke():
    sql = (REPO / "src/store/migrations/94_fidc_pit_history.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS public.cvm_fidc_pit_revision" in sql
    assert "CONSTRAINT uq_cvm_fidc_pit_revision" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "REVOKE ALL ON public.cvm_fidc_pit_revision FROM PUBLIC" in sql


def test_migration_95_has_restated_partial_index_and_filter_covering_index():
    sql = (REPO / "src/store/migrations/95_fnet_restatements_perf_idx.sql").read_text(encoding="utf-8")
    assert "CREATE INDEX IF NOT EXISTS idx_fnet_document_restated_delivered" in sql
    assert "WHERE versao > 1" in sql
    assert "CREATE INDEX IF NOT EXISTS idx_fnet_filter_name_value_id" in sql
    assert "CREATE INDEX IF NOT EXISTS idx_fnet_document_pair_fnet_prev" in sql

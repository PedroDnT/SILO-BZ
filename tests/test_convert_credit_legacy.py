"""The legacy fact_credit_market conversion (#1395, plan of PR #1393).

The two database tests need a real Postgres with the schema and migrations
applied, and skip without SILO_TEST_CREDIT_DATABASE_URL (a loopback database
whose name ends in _test). test.yml's sql-compile job sets it and fails if they
skip. They seed their own captures and remove them in ``finally``; the script
converts every legacy row in that database, so nothing else may hold any.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

import pytest

from scripts import convert_credit_legacy as conv

URL = os.getenv("SILO_TEST_CREDIT_DATABASE_URL")
needs_db = pytest.mark.skipif(
    not URL, reason="requires a disposable local credit-test Postgres with the credit schema")

CAP_A = "a1395000-0000-4000-8000-00000000000a"  # first capture of the session
CAP_B = "a1395000-0000-4000-8000-00000000000b"  # second capture, same session, one row revised
CAP_C = "a1395000-0000-4000-8000-00000000000c"  # incomplete capture, same session
CAP_D = "a1395000-0000-4000-8000-00000000000d"  # already in the new layout (post #1393)
CAP_E = "a1395000-0000-4000-8000-00000000000e"  # clashes with a stored observation
LEGACY = (CAP_A, CAP_B, CAP_C)
ALL = (CAP_A, CAP_B, CAP_C, CAP_D, CAP_E)

H1, H2, H2R, H9 = ("1" * 64, "2" * 64, "3" * 64, "9" * 64)
# The new tables hold the 32 raw bytes of the hash (#1431); the legacy one hex.
NEW_HASHES = [bytes.fromhex(h) for h in (H1, H2, H2R, H9)]
SESSION = "2001-01-03"


# ---------------------------------------------------------------- offline


def test_exactly_one_mode_is_required():
    with pytest.raises(SystemExit):
        conv.parse_args([])
    with pytest.raises(SystemExit):
        conv.parse_args(["--dry-run", "--full"])
    args = conv.parse_args(["--full"])
    assert (args.batch_size, args.max_minutes) == (conv.DEFAULT_BATCH, conv.DEFAULT_MAX_MINUTES)


def test_budget_sits_under_the_workflow_timeout():
    import re
    from pathlib import Path

    wf = (Path(__file__).resolve().parents[1]
          / ".github/workflows/credit_legacy_convert.yml").read_text(encoding="utf-8")
    timeout = int(re.search(r"timeout-minutes:\s*(\d+)", wf.split("convert:", 1)[1]).group(1))
    assert conv.DEFAULT_MAX_MINUTES + 15 <= timeout <= 360
    assert "group: supabase-ingest" in wf and "cancel-in-progress: false" in wf
    assert "schedule:" not in wf
    for mode in ("dry-run", "full", "vacuum"):
        assert f"- {mode}" in wf


# ---------------------------------------------------------------- database


@pytest.fixture
def client(monkeypatch):
    parsed = urlparse(URL)
    assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed.path.endswith("_test")
    monkeypatch.setenv("POSTGRES_URL", URL)
    monkeypatch.setenv("CVM_DB_POOL_SIZE", "1")
    c = conv.pg_client.get_pg_client()
    _cleanup(c)
    try:
        yield c
    finally:
        _cleanup(c)
        c.closeall()


def _cleanup(c) -> None:
    with c.cursor() as cur:
        cur.execute("DELETE FROM b3_credit_capture_row WHERE capture_id = ANY(%s::uuid[])",
                    (list(ALL),))
        cur.execute("DELETE FROM fact_credit_observation WHERE row_sha256 = ANY(%s)",
                    (NEW_HASHES,))
        cur.execute("DELETE FROM fact_credit_market WHERE capture_id = ANY(%s::uuid[])",
                    (list(ALL),))
        cur.execute("DELETE FROM b3_credit_capture WHERE capture_id = ANY(%s::uuid[])",
                    (list(ALL),))


def _capture(cur, cid: str, seen: str, status: str = "complete") -> None:
    cur.execute(
        """INSERT INTO b3_credit_capture (
               capture_id, source, requested_from, requested_to, observed_at, source_url,
               payload_sha256, raw_csv, status, expected_dates, delivered_dates,
               missing_dates, source_rows, debenture_rows, dropped_rows)
           VALUES (%s, 'b3_bdi_consolidated_records', %s, %s, %s, 'test-only',
                   repeat('f', 64), 'synthetic test capture', %s,
                   %s::jsonb, %s::jsonb, %s::jsonb, 2, 2, 0)""",
        (cid, SESSION, SESSION, seen, status, f'["{SESSION}"]',
         f'["{SESSION}"]' if status == "complete" else "[]",
         "[]" if status == "complete" else f'["{SESSION}"]'),
    )


# (instrument, row hash, isin, avg_price, quantity); quantity may be unpublished.
ROW_1 = ("TSTA11", H1, None, "101.5", None)
ROW_2 = ("TSTB11", H2, "BRTSTBDBS001", "99.25", "40")
ROW_2_REVISED = ("TSTB11", H2R, "BRTSTBDBS001", "99.75", "40")


def _facts(row):
    code, sha, isin, avg, qty = row
    return [(code, isin, "avg_price", "BRL/unit", avg, sha),
            (code, isin, "quantity", "units", qty, sha)]


def _legacy(cur, cid: str, rows) -> None:
    for row in rows:
        for code, isin, metric, unit, value, sha in _facts(row):
            cur.execute(
                """INSERT INTO fact_credit_market (
                       capture_id, source, instrument_code, trade_date, settlement_date,
                       trade_classification, isin, issuer_name, metric, unit, value, row_sha256)
                   VALUES (%s, 'b3_bdi_consolidated_records', %s, %s, %s, 'Balcao', %s,
                           NULL, %s, %s, %s, %s)""",
                (cid, code, SESSION, SESSION, isin, metric, unit, value, sha),
            )


def _new_layout(cur, cid: str, rows, *, value_override=None) -> None:
    for row in rows:
        for code, isin, metric, unit, value, sha in _facts(row):
            cur.execute(
                """INSERT INTO fact_credit_observation (
                       source, instrument_code, trade_date, settlement_date,
                       trade_classification, isin, issuer_name, metric, unit, value, row_sha256)
                   VALUES ('b3_bdi_consolidated_records', %s, %s, %s, 'Balcao', %s, NULL,
                           %s, %s, %s, %s)
                   ON CONFLICT ON CONSTRAINT uq_fact_credit_observation DO NOTHING""",
                (code, SESSION, SESSION, isin, metric, unit,
                 value_override if value_override is not None else value, bytes.fromhex(sha)),
            )
        cur.execute("INSERT INTO b3_credit_capture_row VALUES (%s, %s, %s)",
                    (cid, SESSION, bytes.fromhex(row[1])))


def _view(c):
    with c.cursor() as cur:
        cur.execute(
            "SELECT capture_id::text, source, instrument_code, trade_date, settlement_date, "
            "trade_classification, isin, issuer_name, metric, unit, value, row_sha256 "
            "FROM fact_credit_market_full WHERE capture_id = ANY(%s::uuid[]) "
            "ORDER BY capture_id, row_sha256, metric", (list(ALL),))
        return cur.fetchall()


def _tables(c):
    with c.cursor() as cur:
        cur.execute("SELECT * FROM fact_credit_market WHERE capture_id = ANY(%s::uuid[]) "
                    "ORDER BY capture_id, row_sha256, metric", (list(ALL),))
        legacy = cur.fetchall()
        cur.execute("SELECT * FROM fact_credit_observation WHERE row_sha256 = ANY(%s) "
                    "ORDER BY row_sha256, metric", (NEW_HASHES,))
        obs = cur.fetchall()
        cur.execute("SELECT * FROM b3_credit_capture_row WHERE capture_id = ANY(%s::uuid[]) "
                    "ORDER BY capture_id, row_sha256", (list(ALL),))
        links = cur.fetchall()
    return legacy, obs, links


def _seed_session(c) -> None:
    with conv.pg_client.transaction(c) as cur:
        _capture(cur, CAP_A, "2001-01-04 09:00:00-03")
        _capture(cur, CAP_C, "2001-01-04 09:30:00-03", status="incomplete")
        _capture(cur, CAP_B, "2001-01-04 10:00:00-03")
        _capture(cur, CAP_D, "2001-01-05 09:00:00-03")
        _legacy(cur, CAP_A, [ROW_1, ROW_2])
        _legacy(cur, CAP_C, [ROW_1])
        _legacy(cur, CAP_B, [ROW_1, ROW_2_REVISED])
        # A capture written by the new ingest already holds ROW_1's facts.
        _new_layout(cur, CAP_D, [ROW_1])


@needs_db
def test_two_captures_of_a_session_convert_without_changing_what_they_read(client):
    _seed_session(client)
    before_view = _view(client)
    before_tables = _tables(client)
    assert len(before_view) == 4 + 2 + 4 + 2

    # --dry-run converts one batch inside a transaction and rolls it back.
    stats = conv.dry_run(client, batch_size=2)
    assert stats["captures"] == 2 and stats["legacy_rows"] == 4 + 2
    assert _tables(client) == before_tables
    assert _view(client) == before_view

    # --full past its budget stops after one batch (A and C) and leaves B for later;
    # the mixed state reads the same.
    assert conv.full_run(client, batch_size=2, max_minutes=1e-9) == 4
    assert _view(client) == before_view
    # The rerun continues with B.
    assert conv.full_run(client, batch_size=2, max_minutes=10) == 0
    legacy, obs, links = _tables(client)
    assert legacy == []
    # ROW_1 once (shared by A, B, C, D), ROW_2 and its revision once each.
    assert len(obs) == 3 * 2
    assert len(links) == 2 + 1 + 2 + 1
    assert _view(client) == before_view

    # Re-running is a no-op.
    assert conv.full_run(client, batch_size=2, max_minutes=10) == 0
    assert _tables(client) == (legacy, obs, links)
    assert conv.dry_run(client, batch_size=2) is None

    # The reclaim step runs once the legacy table is empty.
    conv.vacuum(client)
    assert _view(client) == before_view


@needs_db
def test_a_clash_with_a_stored_observation_rolls_the_batch_back(client):
    with conv.pg_client.transaction(client) as cur:
        _capture(cur, CAP_D, "2001-01-05 09:00:00-03")
        _capture(cur, CAP_E, "2001-01-04 09:00:00-03")
        # Same key and row hash as a stored fact, different value.
        _new_layout(cur, CAP_D, [ROW_1], value_override="555")
        _legacy(cur, CAP_E, [ROW_1])
    before = _tables(client)

    with pytest.raises(conv.ConversionCheckFailed, match="hash clash"):
        conv.dry_run(client, batch_size=20)
    with pytest.raises(conv.ConversionCheckFailed, match="hash clash"):
        conv.full_run(client, batch_size=20, max_minutes=10)
    assert _tables(client) == before
    # The reclaim step refuses while legacy rows remain.
    with pytest.raises(conv.ConversionCheckFailed, match="still holds legacy rows"):
        conv.vacuum(client)


@needs_db
def test_a_metric_new_to_a_row_another_capture_links_rolls_the_batch_back(client):
    with conv.pg_client.transaction(client) as cur:
        _capture(cur, CAP_D, "2001-01-05 09:00:00-03")
        _capture(cur, CAP_E, "2001-01-04 09:00:00-03")
        # D links ROW_1 holding only its price; E's legacy ROW_1 has the quantity too,
        # which would join into D's rows if it were inserted.
        _new_layout(cur, CAP_D, [ROW_1])
        cur.execute("DELETE FROM fact_credit_observation WHERE row_sha256 = %s "
                    "AND metric = 'quantity'", (bytes.fromhex(H1),))
        _legacy(cur, CAP_E, [ROW_1])
    before, before_view = _tables(client), _view(client)

    with pytest.raises(conv.ConversionCheckFailed, match="metric-set clash"):
        conv.full_run(client, batch_size=20, max_minutes=10)
    assert _tables(client) == before and _view(client) == before_view

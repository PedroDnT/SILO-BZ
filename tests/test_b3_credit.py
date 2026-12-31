"""Offline credit-capture contracts; the fixture is explicitly synthetic."""

from __future__ import annotations

import argparse
import csv
import io
import os
import re
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlparse

import pytest

from src.fetchers.b3_bdi_fetcher import B3BdiEmpty, B3BdiFetchError
from src.parsers import b3_credit as P
from src.parsers.b3_bdi import B3BdiParseError
from src.pipeline import b3_credit_pipeline as C

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/b3_credit/consolidated_records.csv"
DAY = date(2026, 10, 5)


def text():
    return FIXTURE.read_text()


def text_without_debentures():
    return "\n".join(line for line in text().splitlines() if ";DEB;" not in line)


def stored_pieces(calls) -> dict[str, dict]:
    """Every raw piece the pipeline upserted, keyed as the UNIQUE constraint is."""
    return {row["piece_sha256"]: row for table, rows, _ in calls
            if table == C.PIECE_TABLE for row in rows}


def rebuilt(calls, capture_id) -> str:
    """Rebuild a capture's raw file the way b3_credit_capture_full does."""
    capture = next(rows[0] for table, rows, _ in calls
                   if table == C.CAPTURE_TABLE and rows[0]["capture_id"] == capture_id)
    if capture["raw_csv"] is not None:
        return capture["raw_csv"]
    manifest = sorted((row for table, rows, _ in calls if table == C.MANIFEST_TABLE
                       for row in rows if row["capture_id"] == capture_id),
                      key=lambda row: row["ordinal"])
    assert len(manifest) == capture["raw_pieces"]
    pieces = stored_pieces(calls)
    raw = "".join(pieces[row["piece_sha256"]]["body"] for row in manifest)
    assert P.sha256_text(raw) == capture["payload_sha256"]
    return raw


def test_source_grain_keeps_settlement_and_classification():
    parsed = P.parse(text(), DAY, DAY)
    assert parsed.source_rows == 5 and parsed.dropped_rows == 0
    assert len(parsed.rows) == 4
    assert parsed.delivered_dates == [DAY]
    assert parsed.debenture_gap_dates == []
    rows = [r for r in parsed.rows if r["instrument_code"] == "TEST11"]
    assert len(rows) == 3
    assert {r["settlement_date"] for r in rows} == {DAY, date(2026, 10, 6)}
    assert {r["trade_classification"] for r in rows} == {"Intragrupo", "Extragrupo"}
    assert rows[0]["metrics"]["volume_brl"] == Decimal("100000.00")
    assert rows[0]["metrics"]["avg_price"] == Decimal("1000.000000")
    assert rows[0]["metrics"]["reference_price"] == Decimal("1020.000000")


def test_missing_prices_are_null_reference_is_never_substituted():
    parsed = P.parse(text(), DAY, DAY)
    row = next(r for r in parsed.rows if r["instrument_code"] == "NULL11")
    assert row["isin"] is None
    assert row["metrics"]["quantity"] == Decimal("1.5")
    assert row["metrics"]["last_price"] is None
    assert row["metrics"]["reference_price"] == Decimal("900")
    assert row["metrics"]["volume_brl"] == 0
    facts = P.facts(parsed, "capture")
    assert len(facts) == 4 * len(P.UNITS)
    assert not {"yield", "issuer_cnpj", "outstanding"} & set(facts[0])
    assert len({tuple(r[k] for k in C.FACT_KEY.split(",")) for r in facts}) == len(facts)


def test_only_other_instruments_is_a_real_observed_day_without_debentures():
    parsed = P.parse(text_without_debentures(), DAY, DAY)
    assert parsed.rows == [] and parsed.delivered_dates == [DAY]
    assert parsed.source_rows == 1 and parsed.dropped_rows == 0
    assert parsed.debenture_gap_dates == [DAY]


@pytest.mark.parametrize("short_row", [False, True])
def test_malformed_debenture_is_not_absent_from_source(short_row):
    row = text().splitlines()[4]
    malformed = ";".join(row.split(";")[:2]) if short_row else row.replace("100.000,00", "bad")
    parsed = P.parse(text_without_debentures() + "\n" + malformed, DAY, DAY)
    assert parsed.rows == [] and parsed.dropped_rows == 1
    assert parsed.debenture_gap_dates == []


def test_unclassified_instrument_is_a_dropped_row():
    valid_source = text_without_debentures()
    unclassified = valid_source.splitlines()[-1].replace(";CDB;", ";;")
    parsed = P.parse(valid_source + "\n" + unclassified, DAY, DAY)
    assert parsed.delivered_dates == [DAY]
    assert parsed.dropped_rows == 1
    assert parsed.debenture_gap_dates == []


def test_debenture_classification_handles_case():
    parsed = P.parse(text().replace(";DEB;", ";deb;"), DAY, DAY)
    assert len(parsed.rows) == 4
    assert parsed.debenture_gap_dates == []


def test_columns_are_discovered_not_positional():
    lines = text().splitlines()
    source = "\n".join(lines[:3] + [";".join(reversed(line.split(";"))) for line in lines[3:]])
    assert P.parse(source, DAY, DAY) == P.parse(text(), DAY, DAY)


def test_observed_b3_header_order_and_case_with_synthetic_values():
    # Exact header retrieved for 2026-10-06; only labels are real source data.
    header = (
        "Data negócio;Código IF;Instrumento financeiro;Código ISIN;Emissor;"
        "Data liquidação;Quantidade negociada;Preço mínimo;Preço médio;Preço máximo;"
        "Último preço;Preço de referência;Número de negócios;Volume financeiro (R$);"
        "Classificação do negócio;Oscilação"
    ).split(";")
    rows = list(csv.reader(io.StringIO(text()), delimiter=";"))
    old_header = [P._norm(label) for label in rows[3]]
    positions = [old_header.index(P._norm(label)) for label in header]
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(header)
    writer.writerows([row[i] for i in positions] for row in rows[4:])
    observed = P.parse(output.getvalue(), DAY, DAY)
    synthetic = P.parse(text(), DAY, DAY)
    assert observed.delivered_dates == synthetic.delivered_dates
    assert observed.dropped_rows == 0
    assert [{k: v for k, v in row.items() if k != "row_sha256"} for row in observed.rows] == [
        {k: v for k, v in row.items() if k != "row_sha256"} for row in synthetic.rows
    ]


@pytest.mark.parametrize("old,new", [
    ("100.000,00", "NaN"), ("100.000,00", "-100,00"),
    ("100.000,00", "1,234.56"), ("100.000,00", "unknown"),
    (";2;100.000,00", ";2,5;100.000,00"),
    ("990,000000", "0"), ("990,000000", "Infinity"),
    ("100.000,00", "100%"),
    ("TEST11;BRTESTDBS001", ";BRTESTDBS001"),
])
def test_invalid_rows_are_counted_not_coerced(old, new):
    parsed = P.parse(text().replace(old, new, 1), DAY, DAY)
    assert parsed.dropped_rows == 1 and len(parsed.rows) == 3


def test_invalid_and_out_of_range_dates_are_distinct():
    parsed = P.parse(text().replace("05/10/2026", "31/02/2026", 1), DAY, DAY)
    assert parsed.dropped_rows == 1
    with pytest.raises(B3BdiParseError, match="outside"):
        P.parse(text(), date(2026, 10, 1), date(2026, 10, 2))


def test_exact_duplicate_is_idempotent_conflicting_natural_key_raises():
    row = text().splitlines()[4]
    assert len(P.parse(text() + row + "\n", DAY, DAY).rows) == 4
    with pytest.raises(B3BdiParseError, match="conflicting"):
        P.parse(text() + row.replace("100.000,00", "101.000,00") + "\n", DAY, DAY)


def test_schema_drift_and_header_only_are_not_empty_success():
    with pytest.raises(B3BdiParseError, match="column labels"):
        P.parse(text().replace("Preço Médio", "Novo preço"), DAY, DAY)
    with pytest.raises(B3BdiParseError, match="without data"):
        P.parse("\n".join(text().splitlines()[:4]), DAY, DAY)


def test_quoted_issuer_can_contain_a_semicolon():
    parsed = P.parse(text().replace("EMISSOR TESTE", '"EMISSOR; TESTE"'), DAY, DAY)
    assert parsed.rows[0]["issuer_name"] == "EMISSOR; TESTE"


@pytest.fixture
def capture():
    calls = []
    fetcher = MagicMock(base_url="https://arquivos.b3.com.br")
    fetcher.fetch_table = AsyncMock(return_value=text())
    conn = MagicMock()

    def upsert(_conn, table, rows, **kwargs):
        calls.append((table, deepcopy(rows), kwargs))
        return len(rows)

    with patch.object(C, "upsert_rows", side_effect=upsert), \
         patch.object(C, "known_sessions", return_value=[DAY]), \
         patch.object(C, "yesterday", return_value=DAY):
        yield C.B3CreditIngestor(conn=conn, fetcher=fetcher), calls


async def test_capture_finishes_only_after_facts_and_has_one_audit_identity(capture):
    ing, calls = capture
    n = await ing.ingest(DAY, DAY)
    assert n == 36
    assert [c[0] for c in calls] == ["cvm_ingest_log", C.PIECE_TABLE, C.MANIFEST_TABLE,
                                    C.CAPTURE_TABLE, C.FACT_TABLE, C.LINK_TABLE,
                                    C.CAPTURE_TABLE, "cvm_ingest_log"]
    first, final = calls[3][1][0], calls[6][1][0]
    assert first["status"] == "captured" and final["status"] == "complete"
    assert all("capture_id" not in fact for fact in calls[4][1])
    assert {(link["capture_id"], link["trade_date"]) for link in calls[5][1]} == {
        (final["capture_id"], DAY)}
    assert first["raw_csv"] is None and first["raw_pieces"] == 2
    assert rebuilt(calls, first["capture_id"]) == text()
    assert final["observed_at"].date() >= DAY
    assert final["missing_dates"] == []
    assert final["expected_dates"] == final["delivered_dates"] == [DAY.isoformat()]
    assert first["debenture_gap_dates"] is None
    assert final["debenture_gap_dates"] == []
    assert calls[0][1][0]["run_id"] == final["capture_id"] == calls[-1][1][0]["run_id"]
    assert calls[-1][1][0]["rows_upserted"] == n


async def test_capture_records_gaps_by_date_and_preserves_later_corrected_vintage(capture):
    ing, calls = capture
    next_day = date(2026, 10, 6)
    cdb_row = text_without_debentures().splitlines()[-1].replace("05/10/2026", "06/10/2026")
    ing.fetcher.fetch_table.return_value = text() + cdb_row + "\n"
    with patch.object(C, "known_sessions", return_value=[DAY, next_day]), \
         patch.object(C, "yesterday", return_value=next_day):
        assert await ing.ingest(DAY, next_day) == 36
        deb_row = text().splitlines()[4].replace("05/10/2026", "06/10/2026")
        ing.fetcher.fetch_table.return_value += deb_row + "\n"
        assert await ing.ingest(DAY, next_day) == 45
    captures = [rows[0] for table, rows, _ in calls
                if table == C.CAPTURE_TABLE and rows[0]["status"] == "complete"]
    first, corrected = captures
    assert first["capture_id"] != corrected["capture_id"]
    assert first["debenture_gap_dates"] == [next_day.isoformat()]
    assert corrected["debenture_gap_dates"] == []
    facts = [rows for table, rows, _ in calls if table == C.FACT_TABLE]
    assert {row["trade_date"] for row in facts[0]} == {DAY}
    assert {row["trade_date"] for row in facts[1]} == {DAY, next_day}


async def test_gap_only_capture_completes_without_writing_a_fact(capture):
    ing, calls = capture
    ing.fetcher.fetch_table.return_value = text_without_debentures()
    assert await ing.ingest(DAY, DAY) == 0
    assert all(table != C.FACT_TABLE for table, _, _ in calls)
    final, audit = calls[-2][1][0], calls[-1][1][0]
    assert final["status"] == "complete"
    assert final["debenture_gap_dates"] == [DAY.isoformat()]
    assert audit["status"] == "ok" and audit["rows_upserted"] == 0


async def test_later_fetch_is_new_vintage_even_when_values_revert(capture):
    ing, calls = capture
    for value in ("100.000,00", "101.000,00", "100.000,00"):
        ing.fetcher.fetch_table.return_value = text().replace("100.000,00", value)
        await ing.ingest(DAY, DAY)
    captures = [r[1][0] for r in calls if r[0] == C.CAPTURE_TABLE and r[1][0]["status"] == "complete"]
    assert len({r["capture_id"] for r in captures}) == 3
    assert captures[0]["payload_sha256"] == captures[2]["payload_sha256"]
    assert captures[0]["payload_sha256"] != captures[1]["payload_sha256"]


def session_rows(day: date) -> str:
    """The fixture's data rows moved to ``day`` (settlement keeps its offset)."""
    rows = text().split("\n", 4)[4]
    nxt = date.fromordinal(day.toordinal() + 1)
    return (rows.replace("06/10/2026", nxt.strftime("%d/%m/%Y"))
                .replace("05/10/2026", day.strftime("%d/%m/%Y")))


def header() -> str:
    return "".join(text().splitlines(keepends=True)[:4])


async def test_same_file_twice_stores_its_bytes_once(capture):
    ing, calls = capture
    await ing.ingest(DAY, DAY)
    await ing.ingest(DAY, DAY)
    first, second = [rows[0] for table, rows, _ in calls
                     if table == C.CAPTURE_TABLE and rows[0]["status"] == "complete"]
    assert first["capture_id"] != second["capture_id"]
    assert first["payload_sha256"] == second["payload_sha256"]
    pieces = stored_pieces(calls)
    assert sum(p["byte_length"] for p in pieces.values()) == len(text().encode("utf-8"))
    assert rebuilt(calls, first["capture_id"]) == rebuilt(calls, second["capture_id"]) == text()


async def test_moving_window_stores_an_unchanged_session_once(capture):
    ing, calls = capture
    day2, day3 = date(2026, 10, 6), date(2026, 10, 7)
    files = [header() + session_rows(DAY) + session_rows(day2),
             header() + session_rows(day2) + session_rows(day3)]
    with patch.object(C, "yesterday", return_value=day3):
        for (start, end), raw in zip([(DAY, day2), (day2, day3)], files):
            ing.fetcher.fetch_table.return_value = raw
            with patch.object(C, "known_sessions", return_value=[start, end]):
                await ing.ingest(start, end)
    manifests = [[(row["trade_date"], row["piece_sha256"]) for row in rows]
                 for table, rows, _ in calls if table == C.MANIFEST_TABLE]
    assert [[d for d, _ in m] for m in manifests] == [[None, DAY, day2], [None, day2, day3]]
    assert manifests[0][0] == manifests[1][0] and manifests[0][2] == manifests[1][1]
    stored = sum(p["byte_length"] for p in stored_pieces(calls).values())
    assert stored == len((header() + session_rows(DAY) + session_rows(day2)
                          + session_rows(day3)).encode("utf-8"))
    captures = [rows[0]["capture_id"] for table, rows, _ in calls
                if table == C.CAPTURE_TABLE and rows[0]["status"] == "complete"]
    assert [rebuilt(calls, cid) for cid in captures] == files


def stored_facts(calls) -> dict[tuple, dict]:
    """Every fact the pipeline upserted, keyed as uq_fact_credit_observation is."""
    keys = C.FACT_KEY.split(",")
    return {tuple(row[k] for k in keys): row for table, rows, _ in calls
            if table == C.FACT_TABLE for row in rows}


def full_facts(calls, capture_id) -> list[dict]:
    """A capture's facts as fact_credit_market_full returns them: via its links,
    with the stored 32-byte row_sha256 encoded back to hex (#1431)."""
    links = {(row["trade_date"], row["row_sha256"]) for table, rows, _ in calls
             if table == C.LINK_TABLE for row in rows if row["capture_id"] == capture_id}
    return [{**fact, "capture_id": capture_id, "row_sha256": fact["row_sha256"].hex()}
            for fact in stored_facts(calls).values()
            if (fact["trade_date"], fact["row_sha256"]) in links]


def latest_view(calls, day: date) -> set[tuple]:
    """The latest complete capture of ``day``, chosen BEFORE joining its facts."""
    latest = [rows[0] for table, rows, _ in calls if table == C.CAPTURE_TABLE
              and rows[0]["status"] == "complete"
              and day.isoformat() in rows[0]["delivered_dates"]][-1]
    return {(f["instrument_code"], f["settlement_date"], f["trade_classification"],
             f["metric"], f["value"])
            for f in full_facts(calls, latest["capture_id"]) if f["trade_date"] == day}


def per_capture(raw: str, start: date, end: date) -> set[tuple]:
    """What a capture of ``raw`` held under the old one-row-per-capture layout."""
    return {(f["instrument_code"], f["trade_date"], f["settlement_date"],
             f["trade_classification"], f["metric"], f["value"], f["row_sha256"])
            for f in P.facts(P.parse(raw, start, end), "old")}


def as_held(facts: list[dict]) -> set[tuple]:
    return {(f["instrument_code"], f["trade_date"], f["settlement_date"],
             f["trade_classification"], f["metric"], f["value"], f["row_sha256"])
            for f in facts}


async def test_two_captures_of_a_session_store_its_facts_once(capture):
    """#1388: the moving window repeats a session; its facts are stored once."""
    ing, calls = capture
    day2, day3 = date(2026, 10, 6), date(2026, 10, 7)
    spans = [(DAY, day2), (day2, day3)]
    files = [header() + session_rows(DAY) + session_rows(day2),
             header() + session_rows(day2) + session_rows(day3)]
    with patch.object(C, "yesterday", return_value=day3):
        for (start, end), raw in zip(spans, files):
            ing.fetcher.fetch_table.return_value = raw
            with patch.object(C, "known_sessions", return_value=[start, end]):
                assert await ing.ingest(start, end) == 2 * 36
    # 4 debenture rows x 9 metrics per session, three distinct sessions: the
    # shared day2 is stored once, where the old layout stored it twice.
    assert len(stored_facts(calls)) == 3 * 36
    assert sum(len(rows) for table, rows, _ in calls if table == C.FACT_TABLE) == 4 * 36
    links = [row for table, rows, _ in calls if table == C.LINK_TABLE for row in rows]
    assert len(links) == 2 * 2 * 4
    # The audit still counts nine facts per debenture row, as eligibility needs.
    captures = [rows[0] for table, rows, _ in calls
                if table == C.CAPTURE_TABLE and rows[0]["status"] == "complete"]
    audits = [rows[0] for table, rows, _ in calls
              if table == "cvm_ingest_log" and rows[0]["status"] == "ok"]
    assert [a["rows_upserted"] for a in audits] == [c["debenture_rows"] * 9 for c in captures]
    # Each capture still reads exactly what it held.
    for c, (start, end), raw in zip(captures, spans, files):
        assert as_held(full_facts(calls, c["capture_id"])) == per_capture(raw, start, end)
    # Both tables get the 32 raw bytes of the parser's hex digest (#1431).
    hexes = {f[-1] for raw, (start, end) in zip(files, spans)
             for f in per_capture(raw, start, end)}
    written = [row["row_sha256"] for table, rows, _ in calls
               if table in (C.FACT_TABLE, C.LINK_TABLE) for row in rows]
    assert all(isinstance(h, bytes) and len(h) == 32 for h in written)
    assert {h.hex() for h in written} == hexes


async def test_latest_capture_drops_a_removed_row_and_keeps_old_values(capture):
    """A later capture that revises one row and removes another reads as before."""
    ing, calls = capture
    first = text()
    revised = (text().replace("100.000,00", "101.000,00")
               .replace(next(line for line in text().splitlines() if "NULL11" in line) + "\n", ""))
    for raw in (first, revised):
        ing.fetcher.fetch_table.return_value = raw
        await ing.ingest(DAY, DAY)
    old, new = [rows[0]["capture_id"] for table, rows, _ in calls
                if table == C.CAPTURE_TABLE and rows[0]["status"] == "complete"]
    assert as_held(full_facts(calls, old)) == per_capture(first, DAY, DAY)
    assert as_held(full_facts(calls, new)) == per_capture(revised, DAY, DAY)
    held = latest_view(calls, DAY)
    assert not any(code == "NULL11" for code, *_ in held)
    assert ("TEST11", DAY, "Extragrupo", "volume_brl", Decimal("101000.00")) in held
    # Two unchanged rows stored once; the revised row is a new fact, the old kept.
    assert len(stored_facts(calls)) == (4 + 1) * 9


async def test_changed_session_stores_a_new_piece_as_evidence(capture):
    ing, calls = capture
    for raw in (text(), text().replace("100.000,00", "101.000,00")):
        ing.fetcher.fetch_table.return_value = raw
        await ing.ingest(DAY, DAY)
    old, new = [[row["piece_sha256"] for row in rows]
                for table, rows, _ in calls if table == C.MANIFEST_TABLE]
    assert old[0] == new[0] and old[1] != new[1]
    assert len(stored_pieces(calls)) == 3
    captures = [rows[0]["capture_id"] for table, rows, _ in calls
                if table == C.CAPTURE_TABLE and rows[0]["status"] == "complete"]
    assert rebuilt(calls, captures[0]) == text()
    assert rebuilt(calls, captures[1]) == text().replace("100.000,00", "101.000,00")


@pytest.mark.parametrize("raw", [
    "", "unexpected source layout", "\ufeff" + "\n" * 3, None, "crlf", "no-final-newline",
    "interleaved", "huge-field", "open-quote", "multiline-quote",
])
def test_split_by_trade_date_is_lossless(raw):
    if raw is None:
        raw = text()
    elif raw == "crlf":
        raw = text().replace("\n", "\r\n")
    elif raw == "no-final-newline":
        raw = text().rstrip("\n")
    elif raw == "huge-field":  # past csv.field_size_limit(): csv.Error if read
        raw = text().replace("EMISSOR TESTE", '"' + "X" * 200_000 + '"', 1)
    elif raw == "open-quote":
        raw = header() + '05/10/2026;"DEB\n' + session_rows(DAY)
    elif raw == "multiline-quote":
        raw = text().replace("EMISSOR TESTE", '"EMISSOR\n06/10/2026;TESTE"', 1)
    elif raw == "interleaved":
        raw = (header() + session_rows(DAY) + "\n" + session_rows(date(2026, 10, 6))
               + session_rows(DAY) + "Fonte: B3\n")
    pieces = P.split_by_trade_date(raw)
    assert pieces and "".join(body for _, body in pieces) == raw
    if raw == text() or "\n06/10/2026;TESTE" in raw:
        # A quoted continuation line stays with its record and its date.
        assert [day for day, _ in pieces] == [None, DAY]


async def test_silently_clamped_range_lands_evidence_and_fails(capture):
    ing, calls = capture
    with patch.object(C, "known_sessions", return_value=[date(2026, 10, 2), DAY]):
        with pytest.raises(C.ingest_log.PartialIngestError, match="2026-10-02"):
            await ing.ingest(date(2026, 10, 2), DAY)
    assert calls[-2][1][0]["status"] == "incomplete"
    assert calls[-1][1][0]["status"] == "error"
    assert calls[-1][1][0]["rows_upserted"] == 36


async def test_bad_row_marks_whole_capture_incomplete(capture):
    ing, calls = capture
    ing.fetcher.fetch_table.return_value = text().replace("100.000,00", "bad", 1)
    with pytest.raises(C.ingest_log.PartialIngestError, match="dropped rows=1"):
        await ing.ingest(DAY, DAY)
    assert calls[-2][1][0]["dropped_rows"] == 1
    assert calls[-2][1][0]["status"] == "incomplete"
    assert calls[-2][1][0]["debenture_gap_dates"] is None


@pytest.mark.parametrize("error", [B3BdiEmpty("empty"), B3BdiFetchError("timeout")])
async def test_empty_known_session_and_transport_failure_are_errors(capture, error):
    ing, calls = capture
    ing.fetcher.fetch_table.side_effect = error
    with pytest.raises(RuntimeError):
        await ing.ingest(DAY, DAY)
    assert all(table == "cvm_ingest_log" for table, _, _ in calls)
    assert calls[-1][1][0]["status"] == "error"


async def test_parse_failure_keeps_raw_evidence_but_never_complete(capture):
    ing, calls = capture
    ing.fetcher.fetch_table.return_value = "unexpected source layout"
    with pytest.raises(B3BdiParseError):
        await ing.ingest(DAY, DAY)
    first = next(rows[0] for table, rows, _ in calls if table == C.CAPTURE_TABLE)
    assert rebuilt(calls, first["capture_id"]) == "unexpected source layout"
    assert first["status"] == "captured"
    assert calls[-1][1][0]["status"] == "error"


async def test_db_failure_cannot_publish_complete_snapshot(capture):
    ing, calls = capture
    writer = C.upsert_rows.side_effect

    def fail(conn, table, rows, **kwargs):
        if table == C.FACT_TABLE:
            raise RuntimeError("database write failed")
        return writer(conn, table, rows, **kwargs)

    with patch.object(C, "upsert_rows", side_effect=fail):
        with pytest.raises(C.ingest_log.PartialIngestError):
            await ing.ingest(DAY, DAY)
    assert all(rows[0]["status"] != "complete" for table, rows, _ in calls
               if table == C.CAPTURE_TABLE)


async def test_link_failure_cannot_publish_complete_snapshot(capture):
    """Facts landed but links did not: the capture never reads as complete."""
    ing, calls = capture
    writer = C.upsert_rows.side_effect

    def fail(conn, table, rows, **kwargs):
        if table == C.LINK_TABLE:
            raise RuntimeError("link write failed")
        return writer(conn, table, rows, **kwargs)

    with patch.object(C, "upsert_rows", side_effect=fail):
        with pytest.raises(C.ingest_log.PartialIngestError) as exc:
            await ing.ingest(DAY, DAY)
    assert exc.value.rows == 36
    assert any(table == C.FACT_TABLE for table, _, _ in calls)
    assert all(rows[0]["status"] != "complete" for table, rows, _ in calls
               if table == C.CAPTURE_TABLE)
    assert calls[-1][1][0]["status"] == "error"


async def test_empty_calendar_refuses_before_fetch(capture):
    ing, calls = capture
    with patch.object(C, "known_sessions", return_value=[]):
        with pytest.raises(RuntimeError, match="COTAHIST"):
            await ing.ingest(DAY, DAY)
    ing.fetcher.fetch_table.assert_not_awaited()
    assert calls[-1][1][0]["status"] == "error"


async def test_later_batch_failure_counts_previously_committed_facts(capture):
    ing, calls = capture
    writer = C.upsert_rows.side_effect
    fact_batches = 0

    def fail_second_batch(conn, table, rows, **kwargs):
        nonlocal fact_batches
        if table == C.FACT_TABLE:
            fact_batches += 1
            if fact_batches == 2:
                raise RuntimeError("second batch failed")
        return writer(conn, table, rows, **kwargs)

    with patch.object(C, "_get_upsert_chunk_size", return_value=10), \
         patch.object(C, "upsert_rows", side_effect=fail_second_batch):
        with pytest.raises(C.ingest_log.PartialIngestError) as exc:
            await ing.ingest(DAY, DAY)
    assert exc.value.rows == 10
    assert calls[-1][1][0]["rows_upserted"] == 10
    assert calls[-1][1][0]["status"] == "error"


async def test_daily_and_backfill_are_bounded(capture):
    ing, _ = capture
    ing.ingest = AsyncMock(return_value=10)
    await ing.daily_update()
    ing.ingest.assert_awaited_once_with(date(2026, 9, 29), DAY)
    ing.ingest.reset_mock()
    result = await ing.backfill(date(2026, 9, 20), DAY)
    assert result == {C.FACT_TABLE: 30}
    assert ing.ingest.await_args_list[-1].args == (date(2026, 10, 4), DAY)
    assert all((end - start).days <= 6 for start, end in (c.args for c in ing.ingest.await_args_list))


def test_range_rejects_future_reversed_or_oversized_requests():
    with patch.object(C, "yesterday", return_value=DAY):
        for start, end in [(DAY, date(2026, 10, 6)), (DAY, date(2026, 10, 2)),
                           (date(2026, 1, 1), DAY)]:
            with pytest.raises(ValueError):
                C.validate_range(start, end)


async def test_dry_run_uses_no_database(capsys):
    fetcher = MagicMock()
    fetcher.fetch_table = AsyncMock(return_value=text())
    with patch.object(C, "B3BdiFetcher", return_value=fetcher), \
         patch.object(C, "get_pg_client", side_effect=AssertionError("must not connect")), \
         patch.object(C, "yesterday", return_value=DAY):
        await C.main(argparse.Namespace(start=DAY.isoformat(), end=DAY.isoformat(), dry_run=True))
    assert '"calendar_reconciled": false' in capsys.readouterr().out


def test_schema_and_migration_keep_the_same_contract():
    schema = (ROOT / "src/store/schema.sql").read_text()
    for name in ("74_b3_credit_observations.sql", "101_b3_credit_source_gaps.sql",
                 "102_b3_credit_raw_pieces.sql"):
        migration = (ROOT / "src/store/migrations" / name).read_text()
        body = migration.split("BEGIN;\n", 1)[1].rsplit("\nCOMMIT;", 1)[0]
        assert body in schema


async def test_credit_backfill_cli_runs_alone():
    from src.pipeline import run_backfill as rb

    ing = MagicMock()
    ing.backfill = AsyncMock(return_value={C.FACT_TABLE: 0})
    args = argparse.Namespace(doc_type=None, b3_credit_start="2026-10-01",
                              b3_credit_end="2026-10-05")
    with patch.object(C, "B3CreditIngestor", return_value=ing), \
         patch.object(rb, "CVMIngestor", side_effect=AssertionError("must run alone")):
        await rb.main(args)
    ing.backfill.assert_awaited_once_with(date(2026, 10, 1), DAY)


async def test_credit_backfill_cli_requires_both_boundaries():
    from src.pipeline import run_backfill as rb

    args = argparse.Namespace(doc_type=None, b3_credit_start="2026-10-01", b3_credit_end=None)
    with pytest.raises(SystemExit, match="both required"):
        await rb.main(args)


@pytest.mark.parametrize("start,end", [("", ""), ("2026-10-01", ""), ("", "2026-10-05")])
async def test_credit_backfill_refuses_a_blank_date_from_the_dispatch(start, end):
    """daily_ingest mode=b3-credit passes "" for a blank input. That must stop,
    not fall through to a default full backfill (#882)."""
    from src.pipeline import run_backfill as rb

    args = argparse.Namespace(doc_type=None, b3_credit_start=start, b3_credit_end=end)
    with patch.object(rb, "CVMIngestor", side_effect=AssertionError("must not fall through")):
        with pytest.raises(SystemExit, match="both required"):
            await rb.main(args)


@pytest.mark.parametrize("start,end,why", [
    ("2026-10-05", "2026-10-01", "empty"),
    ("2026-09-01", "2026-09-08", "8 days"),
    ("2025-10-01", "2026-09-30", "at most 7"),
])
async def test_credit_backfill_refuses_an_empty_or_over_wide_window(start, end, why):
    """One dispatch is one owner-approved slice (OPEN_ITEMS item 18). Refused, never trimmed."""
    from src.pipeline import run_backfill as rb

    ing = MagicMock()
    ing.backfill = AsyncMock(side_effect=AssertionError("must not fetch"))
    args = argparse.Namespace(doc_type=None, b3_credit_start=start, b3_credit_end=end)
    with patch.object(C, "B3CreditIngestor", return_value=ing):
        with pytest.raises(SystemExit, match=why):
            await rb.main(args)
    ing.backfill.assert_not_awaited()


async def test_credit_backfill_takes_a_full_seven_day_slice():
    from src.pipeline import run_backfill as rb

    ing = MagicMock()
    ing.backfill = AsyncMock(return_value={C.FACT_TABLE: 0})
    args = argparse.Namespace(doc_type=None, b3_credit_start="2026-09-01",
                              b3_credit_end="2026-09-07")
    with patch.object(C, "B3CreditIngestor", return_value=ing):
        await rb.main(args)
    ing.backfill.assert_awaited_once_with(date(2026, 9, 1), date(2026, 9, 7))


@pytest.mark.skipif(not os.getenv("SILO_TEST_CREDIT_DATABASE_URL"),
                    reason="requires a disposable local credit-test Postgres with the credit schema")
async def test_real_pg_client_writes_capture_dates_facts_and_single_audit(monkeypatch):
    """Optional local integration, using pg_client rather than a mock upsert.

    SILO_TEST_CREDIT_DATABASE_URL must name a loopback DB ending in _test.
    Calendar/audit tables are session-local; capture rows use a fresh run UUID.
    """
    url = os.environ["SILO_TEST_CREDIT_DATABASE_URL"]
    parsed_url = urlparse(url)
    assert parsed_url.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed_url.path.endswith("_test")
    monkeypatch.setenv("POSTGRES_URL", url)
    monkeypatch.setenv("CVM_DB_POOL_SIZE", "1")
    conn = C.get_pg_client()
    try:
        next_day = date(2026, 10, 6)
        # Use the repository's actual audit shape; temp tables stay on the one
        # pooled connection, so no other test or existing database is changed.
        schema = (ROOT / "src/store/schema.sql").read_text()
        audit_ddl = re.search(r"CREATE TABLE IF NOT EXISTS cvm_ingest_log \(.*?\n\);",
                              schema, re.S).group(0)
        with conn.cursor() as cur:
            cur.execute(audit_ddl.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE"))
            cur.execute("CREATE UNIQUE INDEX credit_test_audit_run ON cvm_ingest_log(run_id)")
            cur.execute("CREATE TEMP TABLE b3_cotahist (trade_date date, tpmerc text, "
                        "CONSTRAINT uq_credit_test_session UNIQUE(trade_date, tpmerc))")
        C.upsert_rows(conn, "b3_cotahist", [{"trade_date": day, "tpmerc": "010"}
                                         for day in (DAY, next_day)],
                      conflict_columns="trade_date,tpmerc")
        fetcher = MagicMock(base_url="https://arquivos.b3.com.br")
        cdb_row = text_without_debentures().splitlines()[-1].replace("05/10/2026", "06/10/2026")
        fetcher.fetch_table = AsyncMock(return_value=text() + cdb_row + "\n")
        with patch.object(C, "yesterday", return_value=next_day):
            assert await C.B3CreditIngestor(conn, fetcher).ingest(DAY, next_day) == 36
        with conn.cursor() as cur:
            cur.execute("SELECT run_id, status, rows_upserted FROM cvm_ingest_log "
                        "WHERE doc_type = 'credit_consolidated' LIMIT 2")
            audits = cur.fetchall()
            assert len(audits) == 1 and audits[0][1:] == ("ok", 36)
            capture_id = audits[0][0]
            cur.execute("SELECT status, expected_dates, delivered_dates, debenture_gap_dates "
                        "FROM b3_credit_capture "
                        "WHERE capture_id = %s", (capture_id,))
            span = [DAY.isoformat(), next_day.isoformat()]
            assert cur.fetchone() == ("complete", span, span, [next_day.isoformat()])
            # The file lives in pieces; the view rebuilds exactly what B3 sent.
            cur.execute("SELECT c.raw_csv IS NULL, f.raw_csv, f.payload_sha256 "
                        "FROM b3_credit_capture c JOIN b3_credit_capture_full f "
                        "USING (capture_id) WHERE capture_id = %s", (capture_id,))
            inline_is_null, raw, digest = cur.fetchone()
            assert inline_is_null and raw == fetcher.fetch_table.return_value
            assert P.sha256_text(raw) == digest
            cur.execute("SELECT count(*) FROM fact_credit_market_full WHERE capture_id = %s",
                        (capture_id,))
            assert cur.fetchone()[0] == 36
    finally:
        conn.closeall()

async def test_failed_export_recovers_without_losing_unknown_edge_dates(capture):
    ing, _ = capture
    start, end = date(2026, 10, 2), date(2026, 10, 6)
    ing.ingest = AsyncMock(side_effect=[B3BdiFetchError('timeout'), 9, 18])
    with patch.object(C, 'known_sessions', return_value=[start, date(2026, 10, 5)]):
        assert await ing.ingest_resilient(start, end) == 27
    assert [call.args for call in ing.ingest.await_args_list] == [
        (start, end), (start, date(2026, 10, 4)), (date(2026, 10, 5), end),
    ]


async def test_recovery_failure_retains_acknowledged_child_count(capture):
    ing, _ = capture
    ing.ingest = AsyncMock(side_effect=[B3BdiFetchError('timeout'), 9,
                                        C.ingest_log.PartialIngestError('write failed', rows=3)])
    with patch.object(C, 'known_sessions', return_value=[date(2026, 10, 1), DAY]):
        with pytest.raises(C.ingest_log.PartialIngestError) as exc:
            await ing.ingest_resilient(date(2026, 10, 1), DAY)
    assert exc.value.rows == 12


@pytest.mark.parametrize('error', [B3BdiParseError('layout'),
                                   C.ingest_log.PartialIngestError('missing day'),
                                   RuntimeError('database')])
async def test_semantic_and_database_failure_never_retry_network(capture, error):
    ing, _ = capture
    ing.ingest = AsyncMock(side_effect=error)
    with pytest.raises(type(error)):
        await ing.ingest_resilient(date(2026, 10, 1), DAY)
    assert ing.ingest.await_count == 1


async def test_export_failure_with_only_one_known_session_does_not_recurse(capture):
    ing, _ = capture
    ing.ingest = AsyncMock(side_effect=B3BdiFetchError('timeout'))
    with pytest.raises(B3BdiFetchError):
        await ing.ingest_resilient(DAY, DAY)
    assert ing.ingest.await_count == 1


async def test_unreadable_csv_line_still_saves_the_raw_file_first(capture):
    ing, calls = capture
    raw = text().replace("EMISSOR TESTE", '"' + "X" * 200_000 + '"', 1)
    ing.fetcher.fetch_table.return_value = raw
    with pytest.raises(Exception):
        await ing.ingest(DAY, DAY)
    first = next(rows[0] for table, rows, _ in calls if table == C.CAPTURE_TABLE)
    assert first["status"] == "captured"
    assert rebuilt(calls, first["capture_id"]) == raw
    assert calls[-1][1][0]["status"] == "error"


async def test_failed_manifest_write_leaves_no_capture_row(capture):
    ing, calls = capture
    writer = C.upsert_rows.side_effect

    def fail(conn, table, rows, **kwargs):
        if table == C.MANIFEST_TABLE:
            raise RuntimeError("manifest write failed")
        return writer(conn, table, rows, **kwargs)

    with patch.object(C, "upsert_rows", side_effect=fail):
        with pytest.raises(RuntimeError):
            await ing.ingest(DAY, DAY)
    assert all(table != C.CAPTURE_TABLE for table, _, _ in calls)
    assert calls[-1][1][0]["status"] == "error"


async def test_recovery_revisits_only_a_stalled_export_after_its_siblings(capture):
    ing, _ = capture
    start, end = date(2026, 10, 5), date(2026, 10, 7)
    middle = date(2026, 10, 6)
    ing.ingest = AsyncMock(side_effect=[B3BdiFetchError("week"), C.B3BdiTransient("stalled"), 9, 18, 27])
    with patch.object(C, "known_sessions", return_value=[start, middle, end]):
        assert await ing.ingest_resilient(start, end) == 54
    assert [call.args for call in ing.ingest.await_args_list] == [
        (start, end), (start, start), (middle, middle), (end, end), (start, start),
    ]


async def test_unrecovered_export_reports_partial_rows_and_failed_day(capture):
    ing, _ = capture
    start, end = date(2026, 10, 5), date(2026, 10, 6)
    error = C.B3BdiTransient("timeout")
    ing.ingest = AsyncMock(side_effect=[error, error, 18, error])
    with patch.object(C, "known_sessions", return_value=[start, end]):
        with pytest.raises(C.ingest_log.PartialIngestError, match="2026-10-05") as exc:
            await ing.ingest_resilient(start, end)
    assert exc.value.rows == 18 and ing.ingest.await_count == 4


async def test_wholesale_export_outage_never_repeats_the_entire_pass(capture):
    ing, _ = capture
    start, end = date(2026, 10, 5), date(2026, 10, 6)
    ing.ingest = AsyncMock(side_effect=C.B3BdiTransient("timeout"))
    with patch.object(C, "known_sessions", return_value=[start, end]):
        with pytest.raises(C.ingest_log.PartialIngestError, match="2026-10-05.*2026-10-06") as exc:
            await ing.ingest_resilient(start, end)
    assert exc.value.rows == 0 and ing.ingest.await_count == 3

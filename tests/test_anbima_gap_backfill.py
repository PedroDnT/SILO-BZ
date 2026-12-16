"""Offline contract of the indicative-price gap back-fill (#1386).

The fixtures are the chart responses four bond price pages loaded on
2026-12-13, unchanged: two old bonds (a debenture and a CRI), a debenture
first priced inside the gap (CSMGD3, whole-history chart) and one with
sessions that have no PU (BHIAA0). No browser and no database.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.fetchers.anbima_chart_fetcher import ChartCapture, is_chart_response
from src.fetchers.anbima_debenture_fetcher import AnbimaPageError
from src.parsers.anbima_chart import PRECISION_NOTE, ROUNDED_NOTE, parse_chart
from src.parsers.anbima_debenture import AnbimaParseError
from src.pipeline import anbima_gap_backfill as G

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/anbima_chart"
NOW = datetime(2026, 12, 13, 3, 0, tzinfo=timezone.utc)
DEB, CRI = G.GAPS["debentures"], G.GAPS["cri_cra"]


def body(code: str, edit=None) -> str:
    data = json.loads((FIXTURES / f"{code}.json").read_text())
    if edit:
        edit(data)
    return json.dumps(data)


def cap(code: str, edit=None) -> ChartCapture:
    url = f"https://example.invalid/{code}/precos"
    return ChartCapture(code, url, f"https://example.invalid/api/{code}/grafico-pu-historico-indicativo?periodo=6",
                        NOW, body(code, edit))


def null_pu(session: str):
    def edit(data):
        for p in data["pus"]:
            if p["data"] == session:
                p["valor_pu_indicativo"] = None
    return edit


def gap_point(data, session="2026-11-10"):
    return next(p for p in data["pus"] if p["data"] == session)


# --- parser ---------------------------------------------------------------

def test_debenture_chart_parses_into_gap_rows_only():
    rows = parse_chart(cap("AALM12"), DEB.start, DEB.end)
    dates = [r["data_referencia"] for r in rows]
    assert dates[0] == date(2026, 10, 27) and dates[-1] == date(2026, 11, 30)
    assert all(DEB.start <= d <= DEB.end for d in dates)
    # 2026-11-02 and 2026-11-20 are holidays: no session, no row.
    assert len(rows) == 23 and date(2026, 11, 2) not in dates and date(2026, 11, 20) not in dates
    by_day = {r["data_referencia"]: r["pu_indicativo_rounded_brl"] for r in rows}
    # The sessions the owner checked on 2026-12-10, as the chart draws them.
    assert by_day[date(2026, 10, 27)] == Decimal("1022.8")
    assert by_day[date(2026, 11, 30)] == Decimal("1036.1")
    # The neighbours already in the 5-session table are not re-written.
    assert date(2026, 10, 26) not in by_day and date(2026, 12, 1) not in by_day
    assert set(rows[0]) == {"codigo", "data_referencia", "pu_indicativo_rounded_brl", "precision_note"}
    assert {r["precision_note"] for r in rows} == {PRECISION_NOTE}


def test_cri_chart_uses_the_longer_cri_cra_gap():
    rows = parse_chart(cap("21D0737500"), CRI.start, CRI.end)
    by_day = {r["data_referencia"]: r["pu_indicativo_rounded_brl"] for r in rows}
    assert min(by_day) == date(2026, 10, 22) and max(by_day) == date(2026, 11, 30)
    assert by_day[date(2026, 10, 22)] == Decimal("880.6")
    assert by_day[date(2026, 11, 30)] == Decimal("894.9")
    assert len(rows) == 26


def test_a_session_without_pu_stays_absent_never_zero():
    rows = parse_chart(cap("AALM12", null_pu("2026-11-10")), DEB.start, DEB.end)
    dates = {r["data_referencia"] for r in rows}
    assert len(rows) == 22 and date(2026, 11, 10) not in dates
    assert all(r["pu_indicativo_rounded_brl"] > 0 for r in rows)


def test_sessions_the_chart_leaves_without_pu_have_no_row():
    rows = parse_chart(cap("BHIAA0"), DEB.start, DEB.end)
    dates = {r["data_referencia"] for r in rows}
    for absent in ("2026-10-30", "2026-11-05", "2026-11-12", "2026-11-30"):
        assert date.fromisoformat(absent) not in dates
    assert len(rows) == 16 and all(r["pu_indicativo_rounded_brl"] == Decimal("0.4") for r in rows)


def test_a_bond_first_priced_inside_the_gap_keeps_its_own_history():
    # Its chart starts on its first available date (2026-10-30), period 0.
    rows = parse_chart(cap("CSMGD3"), DEB.start, DEB.end)
    assert [(r["data_referencia"], r["pu_indicativo_rounded_brl"]) for r in rows] == [
        (date(2026, 11, 27), Decimal("1015.9")), (date(2026, 11, 30), Decimal("1016.5"))]


def test_a_short_chart_on_a_bond_with_older_history_fails():
    def older(data):
        data["datas_disponiveis"]["data_inicio"] = "2025-01-02"
    with pytest.raises(AnbimaParseError, match="not the whole window"):
        parse_chart(cap("CSMGD3", older), DEB.start, DEB.end)


def test_a_chart_that_no_longer_covers_the_gap_fails():
    def slid(data):
        data["datas_filtradas"]["data_inicio"] = "2026-11-02"
    with pytest.raises(AnbimaParseError, match="not the whole window"):
        parse_chart(cap("AALM12", slid), DEB.start, DEB.end)


def set_pu(value, session="2026-11-10"):
    def edit(data):
        gap_point(data, session)["valor_pu_indicativo"] = value
    return edit


def gap_row(rows, session=date(2026, 11, 10)):
    return next(r for r in rows if r["data_referencia"] == session)


@pytest.mark.parametrize("sent, stored", [
    ("554.834111", Decimal("554.8")),
    ("1036.12", Decimal("1036.1")),
    ("1036.16", Decimal("1036.2")),
    # .x5 ties go up, never to the even digit (half-even would give 1036.2).
    ("1036.25", Decimal("1036.3")),
    ("1036.05", Decimal("1036.1")),
    ("999.95", Decimal("1000.0")),
])
def test_a_multi_decimal_pu_is_rounded_half_up_and_says_so(sent, stored):
    rows = parse_chart(cap("AALM12", set_pu(sent)), DEB.start, DEB.end)
    row = gap_row(rows)
    assert row["pu_indicativo_rounded_brl"] == stored
    assert row["precision_note"] == ROUNDED_NOTE
    # The other sessions came with 1 decimal and keep the chart's note.
    assert all(r["precision_note"] == PRECISION_NOTE for r in rows if r is not row)


@pytest.mark.parametrize("sent", ["1036.1", "1036"])
def test_a_one_decimal_pu_keeps_the_chart_note(sent):
    row = gap_row(parse_chart(cap("AALM12", set_pu(sent)), DEB.start, DEB.end))
    assert row["pu_indicativo_rounded_brl"] == Decimal(sent)
    assert row["precision_note"] == PRECISION_NOTE


def test_a_rounded_pu_reaches_the_table_with_its_own_note():
    result, data, _ = run("debentures", {"AALM12": cap("AALM12", set_pu("554.834111"))}, ["AALM12"])
    assert result == 23
    rows = [r for _, rs, _ in data for r in rs]
    row = gap_row(rows)
    assert (row["pu_indicativo_rounded_brl"], row["precision_note"]) == (Decimal("554.8"), ROUNDED_NOTE)
    assert sum(r["precision_note"] == PRECISION_NOTE for r in rows) == 22


@pytest.mark.parametrize("edit, match", [
    (lambda d: d.pop("pus"), "no 'pus'"),
    (lambda d: d.update(periodo=12), "period"),
    (lambda d: gap_point(d).update(valor_pu_indicativo="1.036,1"), "PU"),
    (lambda d: gap_point(d).update(valor_pu_indicativo="0.0"), "not positive"),
    # A tiny PU that would round to 0.0 is refused, never stored as zero.
    (lambda d: gap_point(d).update(valor_pu_indicativo="0.04"), "not positive"),
    (lambda d: gap_point(d).update(valor_pu_indicativo="-554.834111"), "PU"),
    (lambda d: gap_point(d).update(valor_pu_indicativo="554.83a"), "PU"),
    (lambda d: gap_point(d).update(valor_pu_indicativo="5.5e2"), "PU"),
    (lambda d: gap_point(d).update(data="30/11/2026"), "yyyy-mm-dd"),
    (lambda d: d["pus"].append(dict(d["pus"][-1])), "repeats"),
    (lambda d: gap_point(d).pop("valor_pu_indicativo"), "no 'valor_pu_indicativo' field"),
    (lambda d: [p.pop("valor_pu_indicativo") for p in d["pus"]], "no 'valor_pu_indicativo' field"),
])
def test_an_unknown_chart_shape_fails(edit, match):
    with pytest.raises(AnbimaParseError, match=match):
        parse_chart(cap("AALM12", edit), DEB.start, DEB.end)


def test_the_chart_response_is_matched_on_code_and_period():
    api = "https://data-api.example.invalid/web-bff/v1"
    assert is_chart_response(f"{api}/certificado-recebiveis/21D0737500/grafico-pu-historico-indicativo?periodo=6",
                             "21D0737500")
    assert not is_chart_response(f"{api}/debentures/AALM12/grafico-pu-historico-indicativo?periodo=12", "AALM12")
    assert not is_chart_response(f"{api}/debentures/XAALM12/grafico-pu-historico-indicativo?periodo=6", "AALM12")


# --- run path -------------------------------------------------------------

class FakeFetcher:
    def __init__(self, charts):
        self.charts = charts

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def list_codes(self):
        raise AssertionError("not used")

    async def fetch_chart(self, code):
        value = self.charts[code]
        if isinstance(value, Exception):
            raise value
        return value


def run(asset, charts, codes):
    written = []

    def fake_upsert(client, table, rows, conflict_columns=None):
        written.append((table, [dict(r) for r in rows], conflict_columns))
        return len(rows)

    # Only the upsert is mocked: the real start/finish write their audit rows
    # through it, so the test sees every cvm_ingest_log row the run writes.
    with patch.object(G, "upsert_rows", side_effect=fake_upsert):
        job = G.AnbimaGapBackfill(asset, conn=MagicMock(), fetcher_factory=lambda: FakeFetcher(charts))
        try:
            result = asyncio.run(job.run(codes))
        except Exception as exc:  # noqa: BLE001 — returned for the assertion
            result = exc
    logs = [r for t, rows, _ in written if t == "cvm_ingest_log" for r in rows]
    data = [(t, rows, key) for t, rows, key in written if t != "cvm_ingest_log"]
    return result, data, logs


def test_green_run_writes_gap_rows_and_one_ingest_log_row():
    result, data, logs = run("debentures", {"AALM12": cap("AALM12")}, ["AALM12"])
    assert result == 23
    assert {t for t, _, _ in data} == {G.TABLE}
    assert all(key == "asset,codigo,data_referencia" for _, _, key in data)
    rows = [r for _, rs, _ in data for r in rs]
    assert len(rows) == 23 and {r["asset"] for r in rows} == {"debentures"}
    assert all(r["precision_note"] == PRECISION_NOTE and r["payload_sha256"] and r["source_url"]
               and r["chart_url"] and r["observed_at"] == NOW for r in rows)
    assert not any(k.startswith(("taxa", "duration")) for r in rows for k in r)
    # One run: one cvm_ingest_log row (running, then ok, on the same run_id),
    # and every data row cites it.
    assert len({r["run_id"] for r in logs}) == 1
    assert logs[-1]["status"] == "ok" and logs[-1]["rows_upserted"] == 23
    assert (logs[-1]["entity"], logs[-1]["doc_type"]) == ("anbima", "indicative_gap_debentures")
    assert {r["capture_id"] for r in rows} == {logs[-1]["run_id"]}


def test_the_indicative_tables_are_never_written():
    _, data, _ = run("cri_cra", {"21D0737500": cap("21D0737500")}, ["21D0737500"])
    tables = {t for t, _, _ in data}
    assert "anbima_debenture_indicative" not in tables and "anbima_cri_cra_indicative" not in tables
    assert tables == {G.TABLE}


def test_a_failed_bond_ends_the_run_red_with_the_rows_that_landed():
    charts = {"AALM12": cap("AALM12"), "BAD11": AnbimaPageError("no chart"),
              "ODD11": ChartCapture("ODD11", "u", "c", NOW, "not json")}
    result, data, logs = run("debentures", charts, ["AALM12", "BAD11", "ODD11"])
    assert isinstance(result, G.ingest_log.PartialIngestError)
    assert "BAD11 (fetch_error)" in str(result) and "ODD11 (parse_error)" in str(result)
    assert len({r["run_id"] for r in logs}) == 1
    assert logs[-1]["status"] == "error" and logs[-1]["rows_upserted"] == 23
    assert sum(len(rs) for _, rs, _ in data) == 23


def test_unknown_asset_is_refused():
    with pytest.raises(ValueError):
        G.AnbimaGapBackfill("fii", conn=MagicMock())


def test_migration_and_schema_declare_the_private_gap_table():
    mig = (ROOT / "src/store/migrations/105_anbima_indicative_gap_pu.sql").read_text()
    schema = (ROOT / "src/store/schema.sql").read_text()
    for text in (mig, schema):
        assert "CREATE TABLE IF NOT EXISTS anbima_indicative_gap_pu" in text
        assert "CONSTRAINT uq_anbima_indicative_gap_pu UNIQUE (asset, codigo, data_referencia)" in text
        assert "ALTER TABLE anbima_indicative_gap_pu ENABLE ROW LEVEL SECURITY" in text
    assert "GRANT SELECT" not in mig and "taxa" not in mig.split("CREATE TABLE", 1)[1].split(");", 1)[0]

"""Offline checks of the implied-rate pipeline and the holiday parser (#1007)."""

from __future__ import annotations

from contextlib import contextmanager
import inspect
import re
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

from src.credit.implied_rate import Calendar
from src.parsers import anbima_holidays as H
from src.pipeline import credit_implied_pipeline as P
from src.pipeline import ingest_log

HOLS = [date(y, 1, 1) for y in range(2024, 2036)] + [date(y, 12, 25) for y in range(2024, 2036)]
CAL = Calendar(HOLS)
T = date(2026, 1, 2)
V = date(2027, 1, 4)
CAPTURE = "11111111-1111-1111-1111-111111111111"
AGENDA = "22222222-2222-2222-2222-222222222222"
OLD_AGENDA = "33333333-3333-3333-3333-333333333333"
EVENTS = {  # (codigo, agenda capture_id) -> the event rows that capture wrote
    ("TEST11", AGENDA): [("TEST11", V, "Pagamento de juros", V, 12.0),
                         ("TEST11", V, "Vencimento (resgate)", V, 100.0)],
    ("TEST11", OLD_AGENDA): [("TEST11", V, "Pagamento de juros", V, 11.0),
                             ("TEST11", V, "Vencimento (resgate)", V, 100.0)],
}


def agenda_rows(latest):
    """The reader's one statement: each code's latest agenda capture LEFT JOIN the
    event rows of that capture, only when it is parsed. ``latest`` holds
    (codigo, status, capture_id[, rows_parsed]); rows_parsed defaults to the rows held."""
    out = []
    for c, status, cap, *n in latest:
        held = EVENTS.get((c, cap), []) if status == "parsed" else []
        parsed_n = n[0] if n else len(held)
        out += [(c, status, cap, parsed_n, *r[1:]) for r in held] or [
            (c, status, cap, parsed_n, None, None, None, None)]
    return out


class FakeCursor:
    def __init__(self, db): self.db, self.rows = db, []

    def execute(self, sql, params=None):
        for needle, rows in self.db.answers:
            if needle in sql:
                self.rows = rows(params) if callable(rows) else rows
                return
        raise AssertionError(f"unexpected SQL: {sql[:80]}")

    def fetchall(self): return self.rows


class FakeDb:
    def __init__(self, answers): self.answers = answers

    @contextmanager
    def cursor(self): yield FakeCursor(self)


def pre_rows(bd_shift=0):
    return [("PRE", CAL.du(T, T + timedelta(days=cd)) + bd_shift, cd, 10.0) for cd in (30, 90, 365, 800, 1500)]


def answers(trades, pre=None, holidays=None, agenda=None):
    return [
        ("FROM anbima_holiday", [(d,) for d in HOLS] if holidays is None else holidays),
        ("FROM anbima_debenture_capture c",
         agenda_rows([("TEST11", "parsed", AGENDA)] if agenda is None else agenda)),
        ("FROM anbima_debenture d", [("TEST11", "PRE", "prefixado", 12.0, 1000, T, V)]),
        # Answers only the query that reads fact_credit_market_full: a query back
        # on the legacy table alone gets "unexpected SQL" (#1394).
        ("FROM fact_credit_market_full", trades),
        ("series_code = 12", []),
        ("series_code = 433", []),
        ("FROM bacen_expectativas", []),
        ("FROM b3_reference_rate", pre_rows() if pre is None else pre),
    ]


def trade_rows(code="TEST11", pu=1000.0, td=T):
    k = (CAPTURE, code, td, td, "EXTRAGRUPO")
    return [(*k, "avg_price", pu), (*k, "quantity", 10), (*k, "volume_brl", pu * 10), (*k, "trade_count", 2)]


def run(db, **kw):
    upserts = []
    with patch.object(P, "upsert_rows", side_effect=lambda c, t, rows, conflict_columns=None: (
            upserts.append((t, rows, conflict_columns)) or len(rows))):
        ing = P.CreditImpliedIngestor(conn=db)
        out = ing._run(T, T, kw.get("codes"), kw.get("refresh", False))
    return out, upserts


def test_a_priced_trade_becomes_one_calculated_row_with_its_inputs():
    out, ups = run(FakeDb(answers(trade_rows(pu=1000.0))))
    (table, rows, key), = ups
    assert table == "b3_credit_implied_rate"
    assert key == "codigo,trade_date,settlement_date,trade_classification,method_version"
    r, = rows
    assert (r["codigo"], r["method_version"], r["is_calculated"], r["rate_basis"]) == ("TEST11", "v1", True, "pre_aa")
    assert r["implied_rate_pct"] == pytest.approx(12.0, abs=1e-8)  # par PU at the contract rate
    assert r["b3_capture_id"] == CAPTURE and r["pu_brl"] == 1000.0 and r["quantity"] == 10
    assert r["trade_count"] == 2 and r["flows_used"] == 1
    assert r["inputs"]["curve_date"] == "2026-01-02" and "residual_brl" in r["solver"]
    assert out.status == "ok" and out.rows == 1 and "1 priced" in out.error


def test_trades_are_read_from_both_fact_tables_by_the_latest_capture():
    # Captures since migration 103 store their facts in fact_credit_observation,
    # reached through fact_credit_market_full; the legacy table alone has none
    # of them (#1388, #1394). The legacy name is a prefix of the view's name.
    sql = P.LATEST_TRADES_SQL
    assert re.search(r"\bFROM fact_credit_market_full f\b", sql)
    assert not re.search(r"\bfact_credit_market\b(?!_full)", sql)
    assert "fact_credit_observation" not in sql  # through the view, never half of it
    assert "l.capture_id = f.capture_id AND l.trade_date = f.trade_date" in sql


def test_the_latest_capture_of_a_trade_date_has_a_deterministic_tie_break():
    # Two complete captures observed at the same instant resolve to the highest
    # capture_id, the order of vw_fre_debt_terms_ticker, never to either at random (#1403).
    sql = " ".join(P.LATEST_TRADES_SQL.split())
    assert "WHERE c.status = 'complete'" in sql
    assert "SELECT DISTINCT ON (trade_date) trade_date, capture_id FROM cap " \
           "ORDER BY trade_date, observed_at DESC, capture_id DESC )" in sql


def test_reasons_are_counted_and_unpriced_trades_write_no_row():
    rows = trade_rows() + trade_rows(code="OTHER1", pu=500.0)
    out, ups = run(FakeDb(answers(rows)), codes=["TEST11", "OTHER1"])
    assert len(ups[0][1]) == 1
    assert "no_schedule=1" in out.error and "1 priced" in out.error


def test_the_reader_takes_the_latest_agenda_capture_and_orders_its_events():
    bond = P.CreditImpliedIngestor(conn=FakeDb(answers([])))._bonds(None)["TEST11"]
    assert [e.percentual_taxa_pct for e in bond.events] == [12.0, 100.0]  # not the older capture's 11
    sql = inspect.getsource(P.CreditImpliedIngestor._bonds)
    # One statement: the capture and its events come from one snapshot.
    assert "LEFT JOIN anbima_debenture_event e" in sql
    assert "e.capture_id = l.capture_id" in sql and "l.status = 'parsed'" in sql
    assert "ORDER BY c.codigo, c.observed_at DESC, c.capture_id DESC" in sql
    assert "ORDER BY l.codigo, e.data_evento, e.evento, e.percentual_taxa_pct" in sql


def test_a_partial_read_of_the_latest_capture_is_refused():
    # The capture says 3 rows, 2 are held under its id (a new capture still writing,
    # or a row lost): the remaining schedule must not be priced.
    with pytest.raises(ingest_log.PartialIngestError) as e:
        run(FakeDb(answers(trade_rows(), agenda=[("TEST11", "parsed", AGENDA, 3)])))
    assert "agenda_partial=1" in str(e.value)


def test_the_agenda_reason_is_counted_even_when_the_curve_is_missing():
    with pytest.raises(ingest_log.PartialIngestError) as e:
        run(FakeDb(answers(trade_rows(), pre=[], agenda=[("TEST11", "not_published", OLD_AGENDA)])))
    assert "agenda_not_published=1" in str(e.value) and "curve_missing" not in str(e.value)


@pytest.mark.parametrize("status", ["not_published", "no_data", "fetch_error", "parse_error"])
def test_a_code_whose_latest_agenda_capture_failed_is_skipped_with_its_reason(status, caplog):
    # The older capture's events are still stored; they must not price the trade (#1415).
    with pytest.raises(ingest_log.PartialIngestError) as e, caplog.at_level("WARNING"):
        run(FakeDb(answers(trade_rows(), agenda=[("TEST11", status, OLD_AGENDA)])))
    assert f"agenda_{status}=1" in str(e.value) and "0 priced" in str(e.value)
    assert f"TEST11 not priced, latest agenda capture {OLD_AGENDA} is {status}" in caplog.text


def test_a_code_whose_only_agenda_capture_failed_is_read_and_skipped_by_default():
    # No event row was ever stored; the code is still read, so its trades are counted
    # under the capture's status, not dropped from a run without --codes.
    sql = inspect.getsource(P.CreditImpliedIngestor._bonds)
    assert "OR EXISTS (SELECT 1 FROM anbima_debenture_capture a" in sql
    with pytest.raises(ingest_log.PartialIngestError) as e:
        run(FakeDb(answers(trade_rows(), agenda=[("TEST11", "fetch_error", "44444444-4444-4444-4444-444444444444")])))
    assert "agenda_fetch_error=1" in str(e.value)


def test_a_code_with_events_but_no_agenda_capture_is_skipped():
    with pytest.raises(ingest_log.PartialIngestError) as e:
        run(FakeDb(answers(trade_rows(), agenda=[])))
    assert "agenda_capture_missing=1" in str(e.value)


def test_a_skipped_code_does_not_stop_the_others():
    db = FakeDb(answers(trade_rows() + trade_rows(code="OTHER1"), agenda=[
        ("TEST11", "parsed", AGENDA), ("OTHER1", "not_published", OLD_AGENDA)]))
    db.answers[2] = ("FROM anbima_debenture d", [("TEST11", "PRE", "prefixado", 12.0, 1000, T, V),
                                                 ("OTHER1", "PRE", "prefixado", 12.0, 1000, T, V)])
    out, ups = run(db)
    assert [r["codigo"] for r in ups[0][1]] == ["TEST11"]
    assert "agenda_not_published=1" in out.error and "1 priced" in out.error


def test_nothing_priced_fails_the_run():
    with pytest.raises(ingest_log.PartialIngestError) as e:
        run(FakeDb(answers(trade_rows(pu=0.0))))
    assert "pu_invalid=1" in str(e.value)


def test_a_holiday_list_that_disagrees_with_b3_fails_the_trade_date():
    with pytest.raises(ingest_log.PartialIngestError) as e:
        run(FakeDb(answers(trade_rows(), pre=pre_rows(bd_shift=1))))
    assert "calendar_mismatch=1" in str(e.value)


def test_a_missing_curve_is_counted_not_guessed():
    with pytest.raises(ingest_log.PartialIngestError) as e:
        run(FakeDb(answers(trade_rows(), pre=[])))
    assert "curve_missing=1" in str(e.value)


def test_an_empty_holiday_table_is_filled_from_ANBIMA_before_pricing():
    fetched = [{"holiday_date": d, "name": "x", "source_url": H.SOURCE_URL} for d in HOLS]
    with patch.object(P, "fetch_holidays", return_value=fetched):
        out, ups = run(FakeDb(answers(trade_rows(), holidays=[])))
    assert ups[0][0] == "anbima_holiday" and ups[0][2] == "holiday_date"
    assert all("observed_at" in r for r in ups[0][1])
    assert ups[1][0] == "b3_credit_implied_rate"


def test_holiday_parser_reads_dates_and_stops_at_the_footnotes():
    rows = [("Data", "Dia da Semana", "Feriado"),
            (datetime(2026, 1, 1), "quinta-feira", "Confraternização Universal"),
            (datetime(2079, 4, 21), "sexta-feira", "Paixão de Cristo"),
            (datetime(2079, 4, 21), "sexta-feira", "Tiradentes"),
            ("Notas:", None, None), (datetime(2099, 1, 1), "x", "after the notes")]
    out = H.parse_holidays(rows)
    assert [r["holiday_date"] for r in out] == [date(2026, 1, 1), date(2079, 4, 21)]
    assert out[1]["name"] == "Paixão de Cristo / Tiradentes"


def test_holiday_parser_refuses_a_changed_sheet():
    with pytest.raises(H.HolidayParseError):
        H.parse_holidays([("Dia", "x", "y"), (datetime(2026, 1, 1), "x", "y")])
    with pytest.raises(H.HolidayParseError):
        H.parse_holidays([("Data", "x", "y")])

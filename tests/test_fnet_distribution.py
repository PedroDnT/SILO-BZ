"""FNET distribution notices (#1433; design #1420).

The five bodies in fixtures/fnet/distribution are real FNET downloads
(``downloadDocumento?id=…``, fetched 2026-12-13) with one change: the filer's
contact name and phone (``ResponsavelInformacao``, ``TelefoneContato``) are
replaced by ``(redacted)``. The register metadata in ``REGISTER`` is the
production ``fnet_document`` row of each, read 2026-12-13:

* 1383928 (v1, AP, status IC) and 1384145 (v2, RE, AC): one FII notice filed
  twice on 13/11/2026; v2 corrects the ticker only.
* 1368155: a FIDC partial amortization.
* 1381583: an FII paying on its quota and on a subscription receipt
  (``BRSNMER03M13``, ticker SNME13).
* 1383641: an FII listing one ISIN under three tickers, same event.

HTTP and the database are mocked.
"""

from __future__ import annotations

import hashlib
from contextlib import ExitStack
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest

from src.fetchers.fnet_fetcher import FnetFetchError
from src.parsers import fnet_distribution as fdp
from src.pipeline import fnet_distribution as pipe

ROOT = Path(__file__).resolve().parents[1]
BODIES = Path(__file__).parent / "fixtures" / "fnet" / "distribution"
TIPO = "Rendimentos e Amortizações"

REGISTER: Dict[int, Dict[str, Any]] = {
    1383928: {"tipo_documento": TIPO, "reference_raw": "13/11/2026", "versao": 1, "status": "IC"},
    1384145: {"tipo_documento": TIPO, "reference_raw": "13/11/2026", "versao": 2, "status": "AC"},
    1368155: {"tipo_documento": TIPO, "reference_raw": "04/11/2026", "versao": 1, "status": "AC"},
    1381583: {"tipo_documento": TIPO, "reference_raw": "13/11/2026", "versao": 1, "status": "AC"},
    1383641: {"tipo_documento": TIPO, "reference_raw": "13/11/2026", "versao": 1, "status": "AC"},
}


def _raw(fnet_id: int) -> bytes:
    return (BODIES / f"{fnet_id}.xml").read_bytes()


def _parsed(fnet_id: int, links=()) -> fdp.ParsedNotice:
    return fdp.parse_notice(_raw(fnet_id), "text/xml; charset=UTF-8", links)


def _rows(fnet_id: int) -> List[dict]:
    return pipe.event_rows(fnet_id, _parsed(fnet_id))


def _doc(proventos: str, cnpj: str = "35689670000141", informed: str = "2026-11-13") -> bytes:
    return (f'<?xml version="1.0" encoding="UTF-8"?><DadosEconomicoFinanceiros><DadosGerais>'
            f"<CNPJFundo>{cnpj}</CNPJFundo><DataInformacao>{informed}</DataInformacao></DadosGerais>"
            f"<InformeRendimentos>{proventos}</InformeRendimentos></DadosEconomicoFinanceiros>").encode()


def _prov(isin="BRRCFFCTF006", ticker="RCFF11", body=None, kind="Rendimento", attrs=""):
    body = body if body is not None else (
        "<DataBase>2026-11-13</DataBase><ValorProvento>0.1526</ValorProvento>"
        "<DataPagamento>2026-11-23</DataPagamento><PeriodoReferencia>Outubro-2026</PeriodoReferencia>")
    return (f"<Provento><CodISIN>{isin}</CodISIN><CodNegociacao>{ticker}</CodNegociacao>"
            f"<{kind}{attrs}>{body}</{kind}></Provento>")


# ---------------------------------------------------------------------------
# The parser on real bodies
# ---------------------------------------------------------------------------

def test_an_fii_notice_lands_one_rendimento_as_printed():
    p = _parsed(1384145)
    assert p.ok and p.root_element == "DadosEconomicoFinanceiros" and p.dropped == []
    assert (p.declared_cnpj_raw, p.declared_cnpj, p.informed_on) == (
        "35689670000141", "35689670000141", date(2026, 11, 13))
    (r,) = _rows(1384145)
    assert r == {
        "fnet_id": 1384145, "cnpj": "35689670000141", "isin": "BRRCFFCTF006", "ticker": "RCFF11",
        "event_kind": "rendimento", "amortization_type": None, "base_date": date(2026, 11, 13),
        "payment_date": date(2026, 11, 23), "value_per_quota": Decimal("0.1526"), "ir_exempt": True,
        "period_raw": "Outubro-2026", "informed_on": date(2026, 11, 13),
        "parser_version": fdp.PARSER_VERSION,
    }


def test_a_fidc_amortization_is_stored_with_its_type_and_no_ir_flag():
    (r,) = _rows(1368155)
    assert (r["cnpj"], r["isin"], r["ticker"], r["event_kind"], r["amortization_type"]) == (
        "59450268000178", "BRCAUTCTF002", "CAUT11", "amortizacao", "Parcial")
    assert r["value_per_quota"] == Decimal("1.28017478")  # unrounded, 8 places
    assert (r["base_date"], r["payment_date"]) == (date(2026, 11, 9), date(2026, 11, 16))
    assert r["ir_exempt"] is None            # RendimentoIsentoIR is not printed on an amortization
    assert r["period_raw"] == "Novembro"     # as printed, stripped; never parsed into a date


def test_a_subscription_receipt_is_stored_under_its_own_isin_beside_the_quota():
    rows = {r["isin"]: r for r in _rows(1381583)}
    assert sorted(rows) == ["BRSNMECTF000", "BRSNMER03M13"]
    assert rows["BRSNMER03M13"]["ticker"] == "SNME13"  # the ISIN as printed, never derived from the ticker
    assert {r["value_per_quota"] for r in rows.values()} == {Decimal("0.1")}


def test_one_isin_under_three_tickers_is_one_row_with_no_ticker():
    p = _parsed(1383641)
    assert p.ok
    (r,) = pipe.event_rows(1383641, p)
    assert (r["isin"], r["ticker"], r["value_per_quota"]) == ("BR0G12CTF009", None, Decimal("0.1"))
    raw = _raw(1383641)
    assert all(t in raw for t in (b"5140623FII", b"5140624FII", b"5140625FII"))  # the body keeps them


# ---------------------------------------------------------------------------
# The effective version: the chain key
# ---------------------------------------------------------------------------

def _all_rows() -> List[dict]:
    return [r for i in REGISTER for r in _rows(i)]


def test_the_restated_version_is_the_effective_one_by_the_chain_key():
    eff = fdp.effective_events(_all_rows(), REGISTER)
    by_cnpj = {}
    for r in eff:
        by_cnpj.setdefault(r["cnpj"], []).append(r)
    (patria,) = by_cnpj["35689670000141"]
    assert (patria["fnet_id"], patria["ticker"]) == (1384145, "RCFF11")  # v2, not v1's NSLU11
    assert len(eff) == 5  # 1384145, 1368155, 1381583 x2, 1383641
    assert 1383928 not in {r["fnet_id"] for r in eff}


def test_the_rank_is_by_version_not_by_a_stale_status():
    # The register re-crawls only the last 3 days: v1 can still read AC after v2 exists.
    stale = {**REGISTER, 1383928: {**REGISTER[1383928], "status": "AC"}}
    eff = fdp.effective_events(_rows(1383928) + _rows(1384145), stale)
    assert [r["fnet_id"] for r in eff] == [1384145]


def test_a_cancelled_version_never_counts():
    cancelled = {**REGISTER, 1384145: {**REGISTER[1384145], "status": "CC"}}
    eff = fdp.effective_events(_rows(1383928) + _rows(1384145), cancelled)
    assert [(r["fnet_id"], r["ticker"]) for r in eff] == [(1383928, "NSLU11")]
    both = {**cancelled, 1383928: {**REGISTER[1383928], "status": "CC"}}
    assert fdp.effective_events(_rows(1383928) + _rows(1384145), both) == []


def test_a_tie_on_version_takes_the_greatest_fnet_id_and_chains_stay_apart():
    tie = {**REGISTER, 1383928: {**REGISTER[1383928], "versao": 2}}
    assert [r["fnet_id"] for r in fdp.effective_events(_rows(1383928) + _rows(1384145), tie)] == [1384145]
    other_day = {**REGISTER, 1383928: {**REGISTER[1383928], "reference_raw": "12/11/2026"}}
    eff = fdp.effective_events(_rows(1383928) + _rows(1384145), other_day)
    assert sorted(r["fnet_id"] for r in eff) == [1383928, 1384145]  # a later-day re-filing does not pair


def test_unknown_register_rows_and_missing_references_are_not_guessed():
    eff = fdp.effective_events(_rows(1384145), {})
    assert eff == []
    no_ref = {1383928: {**REGISTER[1383928], "reference_raw": None},
              1384145: {**REGISTER[1384145], "reference_raw": "  "}}
    eff = fdp.effective_events(_rows(1383928) + _rows(1384145), no_ref)
    assert sorted(r["fnet_id"] for r in eff) == [1383928, 1384145]


# ---------------------------------------------------------------------------
# Nothing invented
# ---------------------------------------------------------------------------

def test_missing_optional_fields_stay_null():
    body = "<DataBase>2026-11-13</DataBase><ValorProvento>0.25</ValorProvento><DataPagamento>a definir</DataPagamento>"
    p = fdp.parse_notice(_doc(_prov(body=body)))
    (r,) = p.events
    assert (r["payment_date"], r["ir_exempt"], r["period_raw"]) == (None, None, None)
    assert r["value_per_quota"] == Decimal("0.25")


@pytest.mark.parametrize("prov, why", [
    (_prov(isin="BRRCFF11"), "is not an ISIN"),
    (_prov(isin=""), "is not an ISIN"),
    (_prov(body="<ValorProvento>0.1</ValorProvento>"), "DataBase None"),
    (_prov(body="<DataBase>13/11/2026</DataBase><ValorProvento>0.1</ValorProvento>"), "not an ISO date"),
    (_prov(body="<DataBase>2026-02-30</DataBase><ValorProvento>0.1</ValorProvento>"), "not an ISO date"),
    (_prov(body="<DataBase>2026-11-13</DataBase><ValorProvento>-0.1</ValorProvento>"), "non-negative"),
    (_prov(body="<DataBase>2026-11-13</DataBase><ValorProvento>1.000,50</ValorProvento>"), "non-negative"),
    (_prov(body="<DataBase>2026-11-13</DataBase><ValorProvento>0,25</ValorProvento>"), "non-negative"),
    (_prov(body="<DataBase>2026-11-13</DataBase>"), "ValorProvento None"),
])
def test_an_event_missing_a_required_field_is_dropped_and_counted(prov, why):
    p = fdp.parse_notice(_doc(_prov(isin="BRSNMECTF000") + prov))
    assert p.ok and len(p.events) == 1 and len(p.dropped) == 1 and why in p.dropped[0]
    row = pipe.body_row(1, b"x", "text/xml", None, p)
    assert (row["n_events"], row["n_dropped"]) == (1, 1) and why in row["detail"]


def test_several_events_in_one_provento_are_each_kept():
    two = ("<Provento><CodISIN>BRRCFFCTF006</CodISIN><CodNegociacao>RCFF11</CodNegociacao>"
           "<Rendimento><DataBase>2026-11-13</DataBase><ValorProvento>0.5</ValorProvento></Rendimento>"
           '<Amortizacao tipo="Total"><DataBase>2026-11-13</DataBase><ValorProvento>9.5</ValorProvento></Amortizacao>'
           "<Bonificacao/></Provento>")
    p = fdp.parse_notice(_doc(two))
    assert p.ok and {(e["event_kind"], e["amortization_type"]) for e in p.events} == {
        ("rendimento", None), ("amortizacao", "Total")}
    assert p.dropped == ["Provento #1: unknown element(s) Bonificacao"]


def test_one_key_declared_twice_with_different_values_refuses_the_document():
    a = _prov()
    b = _prov(body="<DataBase>2026-11-13</DataBase><ValorProvento>0.2</ValorProvento>"
                   "<DataPagamento>2026-11-23</DataPagamento><PeriodoReferencia>Outubro-2026</PeriodoReferencia>")
    p = fdp.parse_notice(_doc(a + b))
    assert p.parse_status == fdp.CONFLICTING_EVENTS and p.events == []
    assert "value_per_quota" in p.detail and pipe.event_rows(1, p) == []


@pytest.mark.parametrize("cnpj", ["3568967000014", "356896700001410", "35689670000142", ""])
def test_a_cnpj_that_is_not_a_valid_14_digit_cnpj_stores_no_event(cnpj):
    p = fdp.parse_notice(_doc(_prov(), cnpj=cnpj))
    assert p.parse_status == fdp.INVALID_CNPJ and p.events == []
    assert p.declared_cnpj_raw == (cnpj or None)


def test_a_body_that_contradicts_its_fund_link_stores_no_event():
    p = _parsed(1381583, links=["11111111000191"])
    assert p.parse_status == fdp.DECLARED_MISMATCH and p.events == []
    assert _parsed(1381583, links=["52227760000130"]).ok


@pytest.mark.parametrize("content, ctype, status", [
    (b"%PDF-1.4 ...", "application/pdf", fdp.NOT_XML),
    (b"<DadosEconomicoFinanceiros><unclosed>", "text/xml", fdp.PARSE_ERROR),
    (b'<!DOCTYPE x [<!ENTITY a "b">]><x/>', "text/xml", fdp.PARSE_ERROR),
    (b"<DOC_ARQ/>", "text/xml", fdp.UNSUPPORTED_ROOT),
    (b"<DadosEconomicoFinanceiros><DadosGerais/></DadosEconomicoFinanceiros>", "text/xml",
     fdp.UNSUPPORTED_ROOT),
])
def test_bodies_that_are_not_notices_say_why(content, ctype, status):
    p = fdp.parse_notice(content, ctype)
    assert p.parse_status == status and p.events == []
    row = pipe.body_row(7, content, ctype, None, p)
    assert row["parse_status"] == status and row["n_events"] is None
    assert row["content"] == content  # owner decision 4: the raw body is kept, whatever it is


def test_a_notice_with_no_event_is_no_events_not_zero():
    p = fdp.parse_notice(_doc("<Provento><CodISIN>BRRCFFCTF006</CodISIN></Provento>"))
    assert p.parse_status == fdp.NO_EVENTS and p.events == [] and len(p.dropped) == 1


# ---------------------------------------------------------------------------
# The queue: download, store, re-parse, failures
# ---------------------------------------------------------------------------

class _Cursor:
    def __init__(self, pg: "_Pg"):
        self.pg, self.description, self._rows = pg, None, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql: str, params: Any = None) -> None:
        self.pg.sql.append((sql, params))
        if "FROM fnet_document d" in sql:
            cols = ["fnet_id", "stored_version", "linked_cnpjs"]
            self.description = [(c,) for c in cols]
            self._rows = [tuple(c.get(k) for k in cols) for c in self.pg.queue]
        elif sql.startswith("SELECT content"):
            hit = self.pg.stored.get(params[0])
            self._rows = [hit] if hit else []

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _Pg:
    def __init__(self, queue: List[dict], stored: Optional[Dict[int, tuple]] = None):
        self.queue, self.stored, self.sql = queue, stored or {}, []

    def cursor(self):
        return _Cursor(self)


class _Http:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeFetcher:
    def __init__(self, fail: tuple = ()):
        self.calls: List[int] = []
        self.fail = set(fail)

    def client(self):
        return _Http()

    async def download(self, http, fnet_id):
        self.calls.append(fnet_id)
        if fnet_id in self.fail:
            raise FnetFetchError(f"download id={fnet_id} failed after 5 attempts")
        return _raw(fnet_id), "text/xml;charset=UTF-8", f"{fnet_id}.xml"


def _ingestor(queue, *, stored=None, fail=(), fail_table=None, **kw):
    pg = _Pg(queue, stored)
    captured: Dict[str, List[dict]] = {}

    def fake_upsert(client, table, rows, conflict_columns=None):
        if table == fail_table:
            raise RuntimeError(f"write to {table} failed")
        captured.setdefault(table, []).extend(rows)
        return len(rows)

    fetcher = _FakeFetcher(fail)
    with patch.object(pipe, "get_pg_client", return_value=pg):
        ing = pipe.FnetDistributionIngestor(fetcher=fetcher, **kw)
    stack = ExitStack()
    stack.enter_context(patch.object(pipe, "upsert_rows", side_effect=fake_upsert))
    stack.enter_context(patch.object(pipe, "execute_upsert", side_effect=fake_upsert))
    return ing, pg, fetcher, captured, stack


async def test_a_run_downloads_parses_and_stores_bodies_and_events():
    queue = [{"fnet_id": i, "stored_version": None, "linked_cnpjs": []} for i in REGISTER]
    ing, pg, fetcher, captured, up = _ingestor(queue, max_docs=0)
    with up:
        rows = await ing.update(date(2026, 11, 1), date(2026, 11, 30))
    assert fetcher.calls == list(REGISTER)
    bodies = {b["fnet_id"]: b for b in captured[pipe.BODY_TABLE]}
    assert sorted(bodies) == sorted(REGISTER)
    assert all(b["parse_status"] == "ok" for b in bodies.values())
    assert bodies[1383641]["content"] == _raw(1383641)
    assert bodies[1383641]["sha256"] == hashlib.sha256(_raw(1383641)).hexdigest()
    assert (bodies[1383641]["n_events"], bodies[1383641]["filename"]) == (1, "1383641.xml")
    assert "fetched_at" not in bodies[1383641]  # the first fetch's default stands
    events = captured[pipe.EVENT_TABLE]
    assert len(events) == 6 and {e["fnet_id"] for e in events} == set(REGISTER)
    # events are rewritten whole: each document's rows are cleared first, in
    # one transaction with its body row
    stmts = [s for s, _ in pg.sql if s in ("BEGIN", "COMMIT") or s.startswith("DELETE")]
    assert stmts == ["BEGIN", "DELETE FROM fnet_distribution WHERE fnet_id = %s", "COMMIT"] * 5
    running, finished = captured["cvm_ingest_log"]
    assert (finished["entity"], finished["doc_type"], finished["status"]) == ("fnet", "distribution", "ok")
    assert finished["rows_upserted"] == rows == 11


async def test_an_older_parser_version_is_reparsed_from_the_stored_body_without_a_download():
    queue = [{"fnet_id": 1368155, "stored_version": 0, "linked_cnpjs": []}]
    stored = {1368155: (memoryview(_raw(1368155)), "text/xml", "x.xml")}
    ing, pg, fetcher, captured, up = _ingestor(queue, stored=stored)
    with up:
        await ing.run(date(2026, 11, 1), date(2026, 11, 30))
    assert fetcher.calls == []
    (body,) = captured[pipe.BODY_TABLE]
    assert body["parser_version"] == fdp.PARSER_VERSION and body["content"] == _raw(1368155)
    assert [e["isin"] for e in captured[pipe.EVENT_TABLE]] == ["BRCAUTCTF002"]


async def test_a_failed_download_does_not_stop_the_others_but_fails_the_run():
    queue = [{"fnet_id": i, "stored_version": None, "linked_cnpjs": []} for i in (1384145, 1368155)]
    ing, pg, fetcher, captured, up = _ingestor(queue, fail=(1384145,))
    with up:
        with pytest.raises(pipe.FnetDistributionIncomplete, match="1 document.*1384145") as err:
            await ing.update(date(2026, 11, 1), date(2026, 11, 30))
    assert [b["fnet_id"] for b in captured[pipe.BODY_TABLE]] == [1368155]
    assert err.value.rows == 2
    finished = captured["cvm_ingest_log"][-1]
    assert finished["status"] == "error" and finished["rows_upserted"] == 2


async def test_the_cap_leaves_the_rest_queued_and_a_bad_body_is_still_kept():
    queue = [{"fnet_id": i, "stored_version": None, "linked_cnpjs": ["11111111000191"]}
             for i in (1381583, 1368155, 1384145)]
    ing, pg, fetcher, captured, up = _ingestor(queue, max_docs=1)
    with up:
        outcome = await ing._run(date(2026, 11, 1), date(2026, 11, 30))
    assert fetcher.calls == [1381583]
    (body,) = captured[pipe.BODY_TABLE]
    assert body["parse_status"] == "declared_mismatch" and body["content"] == _raw(1381583)
    assert captured.get(pipe.EVENT_TABLE, []) == []
    assert outcome.status == "ok" and "declared_mismatch 1" in outcome.error


async def test_a_failed_write_rolls_back_the_delete_and_keeps_the_document_queued():
    queue = [{"fnet_id": 1368155, "stored_version": 0, "linked_cnpjs": []}]
    stored = {1368155: (_raw(1368155), "text/xml", "x.xml")}
    ing, pg, fetcher, captured, up = _ingestor(queue, stored=stored, fail_table=pipe.BODY_TABLE)
    with up:
        with pytest.raises(pipe.FnetDistributionIncomplete, match="write to fnet_distribution_body failed") as err:
            await ing.run(date(2026, 11, 1), date(2026, 11, 30))
    stmts = [s for s, _ in pg.sql if s in ("BEGIN", "COMMIT", "ROLLBACK") or s.startswith("DELETE")]
    assert stmts == ["BEGIN", "DELETE FROM fnet_distribution WHERE fnet_id = %s", "ROLLBACK"]
    assert err.value.rows == 0  # nothing counted as stored from a rolled-back write


def test_the_queue_sql_names_the_notice_type_and_the_parser_version():
    pg = _Pg([])
    with patch.object(pipe, "get_pg_client", return_value=pg):
        ing = pipe.FnetDistributionIngestor(fetcher=_FakeFetcher())
    ing.queue(date(2026, 11, 1), date(2026, 11, 30))
    ((sql, params),) = pg.sql
    assert params == {"tipo_documento": TIPO, "start": date(2026, 11, 1), "stop": date(2026, 12, 1),
                      "parser_version": fdp.PARSER_VERSION}
    assert "b.parser_version < %(parser_version)s" in sql
    # a landed body whose later cnpjFundo link names another CNPJ is re-queued on any delivery day
    assert "l.filter_value = b.declared_cnpj" in sql and sql.index("OR (b.parse_status = 'ok'") > sql.index("%(stop)s")


async def test_a_link_that_arrives_later_and_contradicts_the_body_removes_its_events():
    queue = [{"fnet_id": 1381583, "stored_version": fdp.PARSER_VERSION, "linked_cnpjs": ["11111111000191"]}]
    stored = {1381583: (_raw(1381583), "text/xml", "x.xml")}
    ing, pg, fetcher, captured, up = _ingestor(queue, stored=stored)
    with up:
        await ing.run(date(2027, 1, 1), date(2027, 1, 7))
    assert fetcher.calls == []
    (body,) = captured[pipe.BODY_TABLE]
    assert body["parse_status"] == "declared_mismatch" and "11111111000191" in body["detail"]
    assert captured.get(pipe.EVENT_TABLE, []) == []
    assert any(s.startswith("DELETE FROM fnet_distribution ") for s, _ in pg.sql)


def test_the_queue_sql_requeues_a_mismatch_once_its_declared_cnpj_is_linked():
    """#1445: a declared_mismatch body is checked again when a later link matches it."""
    sql = pipe._QUEUE_SQL
    branch = sql[sql.index("OR (b.parse_status = 'declared_mismatch'"):]
    assert "l.filter_name = 'cnpjFundo'" in branch and "l.filter_value = b.declared_cnpj" in branch
    assert "NOT EXISTS" not in branch, "re-queued only when a link names the declared CNPJ"
    assert sql.index("OR (b.parse_status = 'declared_mismatch'") > sql.index("%(stop)s"), (
        "any delivery day, like the ok -> mismatch branch")


async def test_a_mismatch_whose_declared_cnpj_is_linked_later_lands_its_events():
    """#1445: a body stored as declared_mismatch lands its events once its CNPJ is linked."""
    declared = _parsed(1381583).declared_cnpj
    assert _parsed(1381583, ["11111111000191"]).parse_status == "declared_mismatch"
    queue = [{"fnet_id": 1381583, "stored_version": fdp.PARSER_VERSION,
              "linked_cnpjs": ["11111111000191", declared]}]
    stored = {1381583: (_raw(1381583), "text/xml", "x.xml")}
    ing, pg, fetcher, captured, up = _ingestor(queue, stored=stored)
    with up:
        await ing.run(date(2027, 1, 1), date(2027, 1, 7))
    assert fetcher.calls == [], "re-parsed from the stored body, no download"
    (body,) = captured[pipe.BODY_TABLE]
    assert body["parse_status"] == "ok" and body["declared_cnpj"] == declared
    assert {e["fnet_id"] for e in captured[pipe.EVENT_TABLE]} == {1381583}
    assert len(captured[pipe.EVENT_TABLE]) == body["n_events"] > 0


def test_the_daily_window_is_seven_delivery_days_today_included():
    """#1445: the default window was end - 7 days inclusive, 8 days."""
    start, end = pipe.daily_window(date(2026, 12, 14))
    assert (start, end) == (date(2026, 12, 8), date(2026, 12, 14))
    assert (end - start).days + 1 == pipe.DEFAULT_LOOKBACK_DAYS == 7


async def test_the_cli_default_window_spans_seven_days(monkeypatch):
    seen = {}

    class _Ing:
        def __init__(self, **kw):
            pass

        async def update(self, start, end):
            seen["window"] = (start, end)
            return 0

    monkeypatch.setattr(pipe, "FnetDistributionIngestor", _Ing)
    await pipe._main(["--to", "2026-12-14"])
    start, end = seen["window"]
    assert (start, end) == (date(2026, 12, 8), date(2026, 12, 14))


# ---------------------------------------------------------------------------
# Schema: the migration and schema.sql agree
# ---------------------------------------------------------------------------

def test_schema_sql_mirrors_migration_107():
    mig = (ROOT / "src/store/migrations/107_fnet_distribution.sql").read_text()
    schema = (ROOT / "src/store/schema.sql").read_text()
    body = mig[mig.index("-- fnet_distribution_body — one row"):]
    assert body in schema
    assert "CONSTRAINT uq_fnet_distribution UNIQUE (fnet_id, isin, event_kind, base_date)" in body
    assert "content            BYTEA        NOT NULL" in body

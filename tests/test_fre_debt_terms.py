"""Offline tests for the FRE debenture rate / indexer extractor (#1212). No model, no DB."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest

from src.parsers import fre_debt_terms as T
from src.parsers.fre_debt_terms import Proposal, gate
from src.pipeline import fre_debt_terms_pipeline as P

TEXT = ("ii. Juros: 100% da variação acumulada da Taxa DI, acrescida de sobretaxa de 0,7800% ao ano. "
        "A 2ª série é atualizada pelo IPCA e paga juros de 6,1500% ao ano.")


def span(text: str, s: str) -> tuple[int, int]:
    i = text.index(s)
    return i, i + len(s)


def prop(cls, text, s, **attrs):
    a, b = span(text, s)
    return Proposal(cls, a, b, attrs)


def test_accepts_grounded_rate_and_indexer():
    g = gate(TEXT, [
        prop("indexador", TEXT, "Taxa DI", serie="1", indexador_norm="DI"),
        prop("taxa", TEXT, "100%", serie="1", tipo="percentual_do_indice", valor="100"),
        prop("taxa", TEXT, "0,7800% ao ano", serie="1", tipo="spread_sobre_indice", valor="0.78"),
        prop("indexador", TEXT, "IPCA", serie="2", indexador_norm="IPCA"),
        prop("taxa", TEXT, "6,1500% ao ano", serie="2", tipo="spread_sobre_indice", valor="6.15"),
    ])
    assert g.dropped == {}
    by = {(r["serie"], r["extraction_class"], r["span_text"]): r for r in g.rows}
    assert by[("1", "indexador", "Taxa DI")]["indexer"] == "DI"
    r = by[("1", "taxa", "0,7800% ao ano")]
    assert r["rate_value"] == Decimal("0.78") and r["rate_kind"] == "spread" and r["rate_unit"] == "a.a."
    assert by[("1", "taxa", "100%")]["rate_unit"] is None
    assert by[("2", "taxa", "6,1500% ao ano")]["rate_value"] == Decimal("6.15")
    assert not any(r["conflict"] for r in g.rows)


def test_span_text_is_the_source_slice():
    g = gate(TEXT, [Proposal("indexador", *span(TEXT, "IPCA"), {"indexador_norm": "IPCA"})])
    assert g.rows[0]["span_text"] == TEXT[g.rows[0]["char_start"]:g.rows[0]["char_end"]]


def test_drops_ungrounded_and_out_of_range():
    g = gate(TEXT, [Proposal("taxa", None, None, {"valor": "0.78"}),
                    Proposal("taxa", 5, 10_000, {"valor": "0.78"})])
    assert g.rows == [] and g.dropped == {"ungrounded": 2}


def test_drops_a_number_the_span_does_not_print():
    g = gate(TEXT, [prop("taxa", TEXT, "0,7800% ao ano", valor="0.87")])
    assert g.rows == [] and g.dropped == {"number_not_in_span": 1}


def test_drops_an_indexer_not_named_in_its_span():
    g = gate(TEXT, [prop("indexador", TEXT, "0,7800% ao ano", indexador_norm="IPCA"),
                    prop("indexador", TEXT, "IPCA", indexador_norm="OUTRO")])
    assert g.rows == [] and g.dropped == {"indexer_not_in_span": 1, "indexer_unknown": 1}


def test_di_word_is_a_word_not_a_substring():
    t = "Juros: 3,00% ao ano, pagos no dia útil."
    g = gate(t, [prop("indexador", t, "dia útil", indexador_norm="DI")])
    assert g.dropped == {"indexer_not_in_span": 1}


def test_drops_caps_swaps_and_penalties():
    t = ("Juros limitados ao que for maior entre (i) NTN-B acrescida de 0,50% ao ano ou (ii) 5,75% ao ano. "
         "Juros: IPCA + 8,4166% a.a. (swap para USD + 7.95% a.a.).")
    g = gate(t, [prop("taxa", t, "5,75% ao ano", valor="5.75"),
                 prop("taxa", t, "7.95% a.a.", valor="7.95")])
    assert g.rows == [] and g.dropped == {"cap_or_swap": 2}
    p = "Juros: CDI + 2,00% a.a. Em caso de atraso, juros de mora de 1% ao mês."
    g = gate(p, [prop("taxa", p, "2,00% a.a.", valor="2.00"), prop("taxa", p, "1% ao mês", valor="1")])
    assert [r["rate_value"] for r in g.rows] == [Decimal("2.00")] and g.dropped == {"penalty": 1}


def test_monthly_unit():
    t = "juros remuneratórios pré-fixados de 2% ao mês, capitalizados mensalmente"
    g = gate(t, [prop("indexador", t, "pré-fixados", indexador_norm="PRE"),
                 prop("taxa", t, "2% ao mês", tipo="taxa_fixa", valor="2")])
    rate = [r for r in g.rows if r["extraction_class"] == "taxa"][0]
    assert rate["rate_unit"] == "a.m." and rate["rate_kind"] == "fixed"


def test_rate_kind_null_when_no_indexer_named_for_the_series():
    # ELET16's FRE row: an IPCA bond whose text names no index.
    t = "Vencimento: 15/09/2034. Remuneração: 6,8770% a.a. calculada nos termos da Escritura de Emissão."
    g = gate(t, [prop("taxa", t, "6,8770% a.a.", tipo="taxa_fixa", valor="6.8770")])
    assert g.rows[0]["rate_value"] == Decimal("6.8770") and g.rows[0]["rate_kind"] is None
    # an indexer of ANOTHER series does not lend its type
    u = "1ª série: IPCA. 2ª série: juros de 9,10% a.a."
    g = gate(u, [prop("indexador", u, "IPCA", serie="1", indexador_norm="IPCA"),
                 prop("taxa", u, "9,10% a.a.", serie="2", tipo="taxa_fixa", valor="9.10")])
    assert [r["rate_kind"] for r in g.rows if r["extraction_class"] == "taxa"] == [None]


def test_two_indexers_in_one_series_flag_conflict():
    t = "Juros prefixados de 6,5769% sobre o valor atualizado pelo IPCA."
    g = gate(t, [prop("indexador", t, "prefixados", serie="2", indexador_norm="PRE"),
                 prop("indexador", t, "IPCA", serie="2", indexador_norm="IPCA"),
                 prop("taxa", t, "6,5769%", serie="2", valor="6.5769")])
    assert len(g.rows) == 3 and all(r["conflict"] for r in g.rows)


def test_brazilian_numbers():
    assert T.numbers_in("R$ 1.000,50 e 3,9182% e 7.95%") == {Decimal("1000.50"), Decimal("3.9182"), Decimal("7.95")}
    assert T.parse_value("6,4876") == Decimal("6.4876") and T.parse_value(None) is None


def test_serie_labels():
    assert T.norm_serie("nao_informada") is None
    assert T.norm_serie("Única") == "unica"
    assert T.norm_serie("2ª série") == "2"


# -- pipeline -------------------------------------------------------------------

class FakeCursor:
    def __init__(self, rows):
        self.rows, self.sql, self.params, self.rowcount = rows, None, None, 0
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.sql, self.params = sql, params
        self.executed.append((sql, params))

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return None


class FakeConn:
    def __init__(self, rows):
        self.cur = FakeCursor(rows)

    def cursor(self):
        return self.cur


SRC = [("02558115000121", date(2025, 1, 1), 3, "DOC1", "h1", TEXT),
       ("02558115000121", date(2025, 1, 1), 3, "DOC1", "h2", "Juros: 8,50% a.a.")]


def fake_extractor(text):
    if text == TEXT:
        return [prop("indexador", TEXT, "IPCA", serie="2", indexador_norm="IPCA"),
                prop("taxa", TEXT, "6,1500% ao ano", serie="2", tipo="spread_sobre_indice", valor="6.15")]
    raise RuntimeError("model down")


def test_pipeline_stores_accepted_records_runs_and_reports_failures():
    calls = []

    def up(cur, table, rows, conflict_columns=None):
        if rows:
            calls.append((table, rows, conflict_columns))
        return len(rows)

    conn = FakeConn(SRC)
    with patch.object(P, "execute_upsert", up):
        out = P.FreDebtTermsExtractor(conn=conn, extractor=fake_extractor, model_id="m").run()
    first_params = conn.cur.executed[0][1]
    assert first_params["pv"] == T.PROMPT_VERSION and first_params["force"] is False
    data = [c for c in calls if c[0] == P.TABLE]
    runs = [c for c in calls if c[0] == P.RUN_TABLE]
    assert len(data) == 1 and len(data[0][1]) == 2 and data[0][2] == P.CONFLICT
    row = data[0][1][0]
    assert row["id_documento"] == "DOC1" and row["row_hash"] == "h1" and row["model_id"] == "m"
    # the failed row is not marked as read, so the next run retries it
    assert len(runs) == 1 and runs[0][1][0]["row_hash"] == "h1" and runs[0][1][0]["accepted"] == 2
    assert out.status == "error" and out.rows == 2 and "1 model calls failed" in out.error


def test_pipeline_dry_run_writes_nothing():
    with patch.object(P, "execute_upsert") as up:
        out = P.FreDebtTermsExtractor(conn=FakeConn(SRC[:1]), extractor=fake_extractor).run(dry_run=True)
    up.assert_not_called()
    assert out.status == "ok" and out.rows == 0


def test_pending_sql_reads_latest_debentures_only():
    sql = P.PENDING_SQL
    assert "DISTINCT ON (cnpj_cia)" in sql and "ILIKE 'deb%%'" in sql and "cvm_fre_debt_terms_run" in sql


def test_rate_over_bond_yield_keeps_value_without_type():
    text = ("Remuneração: atualizado pelo IPCA. Juros: taxa interna de retorno do Tesouro IPCA+ "
            "(NTN-B) com vencimento em 2030, acrescida de spread de 6,1385% ao ano.")
    g = T.gate(text, [prop("indexador", text, "IPCA", indexador_norm="IPCA"),
                      prop("taxa", text, "6,1385% ao ano", tipo="spread_sobre_indice", valor="6.1385")])
    rate = [r for r in g.rows if r["extraction_class"] == "taxa"][0]
    assert rate["rate_value"] == Decimal("6.1385") and rate["rate_kind"] is None


def test_force_with_cnpj_list_replaces_earlier_reading():
    calls = []

    def up(cur, table, rows, conflict_columns=None):
        if rows:
            calls.append(table)
        return len(rows)

    class Cur(FakeCursor):
        def execute(self, sql, params=None):
            super().execute(sql, params)
            if sql == P.REPLACE_SQL:
                self.rowcount = 3

    conn = FakeConn(SRC[:1])
    conn.cur = Cur(SRC[:1])
    with patch.object(P, "execute_upsert", up):
        out = P.FreDebtTermsExtractor(conn=conn, extractor=fake_extractor).run(
            cnpj="02558115000121, 61695227000193", force=True)
    assert conn.cur.executed[0][1]["cnpjs"] == ["02558115000121", "61695227000193"]
    deletes = [e for e in conn.cur.executed if e[0] == P.REPLACE_SQL]
    assert len(deletes) == 1 and deletes[0][1] == ("DOC1", "h1", T.PROMPT_VERSION)
    # delete, spans and run row in one transaction guarded by advisory lock
    sqls = [e[0] for e in conn.cur.executed]
    assert sqls[1:] == ["BEGIN", P.LOCK_SQL, P.REPLACE_SQL, "COMMIT"]
    assert calls == [P.TABLE, P.RUN_TABLE]
    assert "replaced 3" in out.error and out.status == "ok"


def test_force_keeps_earlier_reading_when_the_store_fails():
    calls = []

    def up(cur, table, rows, conflict_columns=None):
        calls.append(table)
        if table == P.RUN_TABLE:
            raise RuntimeError("db down")
        return len(rows)

    conn = FakeConn(SRC[:1])
    with patch.object(P, "execute_upsert", up), pytest.raises(RuntimeError):
        P.FreDebtTermsExtractor(conn=conn, extractor=fake_extractor).run(force=True)
    sqls = [e[0] for e in conn.cur.executed]
    assert calls == [P.TABLE, P.RUN_TABLE]
    assert sqls[1:] == ["BEGIN", P.LOCK_SQL, P.REPLACE_SQL, "ROLLBACK"] and "COMMIT" not in sqls


def test_row_write_order_and_race_loss():
    calls = []

    def up(cur, table, rows, conflict_columns=None):
        if rows:
            calls.append(table)
        return len(rows)

    conn = FakeConn(SRC[:1])
    with patch.object(P, "execute_upsert", up):
        out = P.FreDebtTermsExtractor(conn=conn, extractor=fake_extractor).run()
    sqls = [e[0] for e in conn.cur.executed]
    assert sqls[1:] == ["BEGIN", P.LOCK_SQL, P.DONE_SQL, P.REPLACE_SQL, "COMMIT"]
    assert conn.cur.executed[2][1] == ("DOC1", "h1")
    assert calls == [P.TABLE, P.RUN_TABLE] and out.status == "ok"

    class Done(FakeCursor):
        def fetchone(self):
            return (1,)

    raced_conn = FakeConn(SRC[:1])
    raced_conn.cur = Done(SRC[:1])
    written = []
    with patch.object(P, "execute_upsert", lambda c, t, d, conflict_columns=None: written.append(t)):
        out = P.FreDebtTermsExtractor(conn=raced_conn, extractor=fake_extractor).run()
    sqls = [e[0] for e in raced_conn.cur.executed]
    assert sqls[1:] == ["BEGIN", P.LOCK_SQL, P.DONE_SQL, "COMMIT"] and written == []
    assert "read by another run 1" in out.error and out.rows == 0


def test_dry_run_exits_non_zero_on_error():
    from src.pipeline import ingest_log

    class Ex:
        def __init__(self, **kw):
            pass

        def run(self, **kw):
            assert kw["dry_run"] is True
            return ingest_log.Outcome(0, "error", "1 model calls failed")

    with patch.object(P, "FreDebtTermsExtractor", Ex), pytest.raises(SystemExit) as e:
        P.main(["--dry-run"])
    assert "ended error" in str(e.value)


def test_unmatched_cnpj_filter_ends_error():
    with patch.object(P, "execute_upsert") as up:
        out = P.FreDebtTermsExtractor(conn=FakeConn([]), extractor=fake_extractor).run(cnpj="00000000000000")
    up.assert_not_called()
    assert out.status == "error" and "selected no pending row" in out.error
    out = P.FreDebtTermsExtractor(conn=FakeConn([]), extractor=fake_extractor).run()
    assert out.status == "ok"


def test_bond_yield_clause_of_another_series_keeps_this_type():
    text = ("1ª Série: taxa interna de retorno da NTN-B 2030 acrescida de 1,10% ao ano. "
            "2ª Série: 100% da Taxa DI acrescida de 1,25% ao ano.")
    g = T.gate(text, [prop("indexador", text, "Taxa DI", serie="2", indexador_norm="DI"),
                      prop("taxa", text, "1,25% ao ano", serie="2", tipo="spread_sobre_indice", valor="1.25"),
                      prop("taxa", text, "1,10% ao ano", serie="1", tipo="spread_sobre_indice", valor="1.10")])
    kinds = {r["serie"]: r["rate_kind"] for r in g.rows if r["extraction_class"] == "taxa"}
    assert kinds == {"2": "spread", "1": None}

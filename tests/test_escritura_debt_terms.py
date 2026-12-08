"""Offline tests for the escritura rate / indexer reader (#1228). No network, no model, no DB.

The PDFs are built here, a few hundred bytes each: one page of text (a text layer)
or one empty page (what a scan without OCR looks like to a text extractor).
"""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import patch

import pytest

from src.parsers import escritura_debt_terms as E
from src.parsers import fre_debt_terms as T
from src.pipeline import escritura_debt_terms_pipeline as P

pytest.importorskip("pypdf")


def make_pdf(lines: list[str]) -> bytes:
    """A one-page PDF whose text layer holds ``lines`` (Latin-1, Helvetica)."""
    ops = ["BT", "/F1 9 Tf", "11 TL", "20 800 Td"]
    for ln in lines:
        esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({esc}) Tj T*")
    ops.append("ET")
    content = "\n".join(ops).encode("latin-1") if lines else b""
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


FILLER = ["CLAUSULA PRIMEIRA - DAS AUTORIZACOES. A presente Escritura e celebrada com base nas "
          "deliberacoes do Conselho de Administracao da Emissora, nos termos do estatuto social."] * 4
CLAUSE = [
    "4.2. Atualizacao Monetaria. O Valor Nominal Unitario das Debentures sera atualizado",
    "monetariamente pela variacao acumulada do IPCA, apurado e divulgado pelo IBGE.",
    "4.3. Remuneracao. Sobre o Valor Nominal Unitario Atualizado incidirao juros remuneratorios",
    "correspondentes a 6,8770% ao ano, base 252 Dias Uteis.",
]
ESCRITURA = make_pdf(FILLER + CLAUSE)
SCAN = make_pdf([])


# -- parser ---------------------------------------------------------------------

def test_pdf_text_reads_the_text_layer():
    text, pages = E.pdf_text(ESCRITURA)
    assert pages == 1 and "6,8770% ao ano" in text and "IPCA" in text
    assert E.has_text(text)


def test_scan_has_no_text():
    text, pages = E.pdf_text(SCAN)
    assert pages == 1 and not E.has_text(text)


def test_not_a_pdf_and_cut_download_raise():
    with pytest.raises(E.NotPdf):
        E.pdf_text(b"PK\x03\x04zipfile")
    with pytest.raises(E.TruncatedPdf):
        E.pdf_text(ESCRITURA[: len(ESCRITURA) // 2])


def test_clause_windows_keep_rate_clauses_only():
    text = "x" * 5000 + " remuneracao do agente fiduciario em reais " + "y" * 5000 + \
        " Remuneração: IPCA + 6,8770% a.a. " + "z" * 5000
    windows, cut = E.clause_windows(text)
    assert not cut and len(windows) == 1
    a, b = windows[0]
    assert "6,8770%" in text[a:b] and "agente fiduciario" not in text[a:b]


def test_clause_windows_cap():
    block = "Remuneração: CDI + 1,00% a.a. " + "w" * (E.WINDOW_AFTER + E.WINDOW_BEFORE + 10)
    windows, cut = E.clause_windows(block * 20)
    assert cut and sum(b - a for a, b in windows) == E.MAX_CLAUSE_CHARS


def test_emissao_from_assunto():
    assert E.emissao_from_assunto("Escritura da 6ª Emissão de Debêntures") == 6
    assert E.emissao_from_assunto("1º Aditamento à Escritura da 12ª Emissão de Debêntures") == 12
    assert E.emissao_from_assunto("Escritura de Emissão de Debêntures") is None
    assert E.emissao_from_assunto("Sexta Emissão") is None
    assert E.emissao_from_assunto("3ª e 4ª Emissões") is None
    assert E.emissao_from_assunto(None) is None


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


LINK = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo={}"
SRC = [
    ("2437", "00001180000126", "1283787", 1, "Escritura da 6ª Emissão de Debêntures", LINK.format(1283787)),
    ("2437", "00001180000126", "1000001", 1, "Escritura da 2ª Emissão", LINK.format(1000001)),
    ("2437", "00001180000126", "1000002", 1, "Aditamento", LINK.format(1000002)),
    ("2437", "00001180000126", "1000003", 1, "Escritura", LINK.format(1000003)),
]
BODIES = {
    LINK.format(1283787): (ESCRITURA, "application/pdf"),
    LINK.format(1000001): (SCAN, "application/pdf"),
    LINK.format(1000002): (b"PK\x03\x04", "application/zip"),
}


def downloader(url):
    if url in BODIES:
        return BODIES[url]
    raise P.DownloadError("cut download: 10 of 900 bytes")


def extractor(window):
    """What a model would propose, with offsets in the window it was given."""
    out = []
    for cls, s, attrs in [("indexador", "IPCA", {"serie": "unica", "indexador_norm": "IPCA"}),
                          ("taxa", "6,8770% ao ano", {"serie": "unica", "tipo": "spread_sobre_indice",
                                                      "valor": "6.8770"}),
                          ("taxa", "7,0000% ao ano", {"valor": "7"})]:  # not in the text: ungrounded
        i = window.find(s)
        out.append(T.Proposal(cls, i if i >= 0 else None, i + len(s) if i >= 0 else None, attrs))
    return out


def run(rows, **kw):
    calls = []

    def up(cur, table, data, conflict_columns=None):
        if data:
            calls.append((table, data, conflict_columns))
        return len(data)

    conn = FakeConn(rows)
    with patch.object(P, "execute_upsert", up):
        out = P.EscrituraDebtTermsExtractor(conn=conn, extractor=extractor, downloader=downloader,
                                            model_id="m").run(**kw)
    return out, calls, conn


def test_pipeline_stores_grounded_rows_keyed_on_the_protocol():
    out, calls, conn = run(SRC)
    first = conn.cur.executed[0][1]
    assert first["categoria"] == E.CATEGORY and first["pv"] == P.PROMPT_VERSION
    data = [c for c in calls if c[0] == P.TABLE]
    runs = {c[1][0]["protocolo"]: c[1][0] for c in calls if c[0] == P.RUN_TABLE}
    assert len(data) == 1 and data[0][2] == P.CONFLICT
    rows = {r["extraction_class"]: r for r in data[0][1]}
    text, _ = E.pdf_text(ESCRITURA)
    rate = rows["taxa"]
    assert rate["protocolo"] == "1283787" and rate["versao"] == 1 and rate["emissao"] == 6
    assert rate["rate_value"] == Decimal("6.8770") and rate["rate_kind"] == "spread"
    # offsets index the whole extracted text, not the window the model saw
    assert text[rate["char_start"]:rate["char_end"]] == rate["span_text"] == "6,8770% ao ano"
    assert rows["indexador"]["indexer"] == "IPCA"
    r = runs["1283787"]
    assert r["status"] == "read" and r["accepted"] == 2 and r["proposed"] == 3
    assert r["dropped"] == '{"ungrounded": 1}' and r["text_sha256"] and r["clause_chars"] > 0
    # a scan is logged and skipped, never guessed; a zip is recorded as not a PDF
    assert runs["1000001"]["status"] == "no_text" and runs["1000001"]["proposed"] == 0
    assert runs["1000002"]["status"] == "not_pdf" and runs["1000002"]["emissao"] is None
    # a cut download is not marked read (retried next run) and ends the run error
    assert "1000003" not in runs
    assert out.status == "error" and out.rows == 2 and "1 filings failed: 1000003v1" in out.error


def test_pipeline_no_clause_skips_the_model():
    body = make_pdf(FILLER * 2)
    BODIES[LINK.format(1000004)] = (body, "application/pdf")
    try:
        def boom(_):
            raise AssertionError("model called")
        conn = FakeConn([("2437", None, "1000004", 1, None, LINK.format(1000004))])
        with patch.object(P, "execute_upsert", lambda c, t, d, conflict_columns=None: len(d)) as _:
            out = P.EscrituraDebtTermsExtractor(conn=conn, extractor=boom, downloader=downloader).run()
    finally:
        del BODIES[LINK.format(1000004)]
    assert out.status == "ok" and '"no_clause": 1' in out.error


def test_pipeline_dry_run_writes_nothing():
    with patch.object(P, "execute_upsert") as up:
        out = P.EscrituraDebtTermsExtractor(conn=FakeConn(SRC[:2]), extractor=extractor,
                                            downloader=downloader).run(dry_run=True, limit=2)
    up.assert_not_called()
    assert out.status == "ok" and out.rows == 0


@pytest.mark.parametrize(("serie", "other_kind"), [(None, None), ("1", "spread")])
def test_rate_type_only_borrows_cross_window_evidence_for_a_named_series(capsys, serie, other_kind):
    body = make_pdf(CLAUSE + FILLER * 24 + ["Remuneracao: 8,5000% ao ano."])

    def propose(window):
        proposals = []
        for cls, span, attributes in (
            ("indexador", "IPCA", {"indexador_norm": "IPCA"}),
            ("taxa", "6,8770% ao ano", {"valor": "6.8770", "tipo": "spread_sobre_indice"}),
            ("taxa", "8,5000% ao ano", {"valor": "8.5000", "tipo": "spread_sobre_indice"}),
        ):
            if span in window:
                start = window.index(span)
                proposals.append(T.Proposal(cls, start, start + len(span), {**attributes, "serie": serie}))
        return proposals

    out = P.EscrituraDebtTermsExtractor(
        conn=FakeConn(SRC[:1]), extractor=propose, downloader=lambda _: (body, "application/pdf")
    ).run(dry_run=True)

    rows = json.loads(capsys.readouterr().out)["accepted"]
    text, _ = E.pdf_text(body)
    assert out.status == "ok"
    assert [(row["span_text"], row["serie"], row["rate_kind"]) for row in rows] == [
        ("IPCA", serie, None),
        ("6,8770% ao ano", serie, "spread"),
        ("8,5000% ao ano", serie, other_kind),
    ]
    assert all(text[row["char_start"]:row["char_end"]] == row["span_text"] for row in rows)


@pytest.mark.parametrize(("serie", "conflict"), [(None, False), ("1", True)])
def test_indexer_conflict_across_windows_requires_a_shared_named_series(serie, conflict):
    result = T.gate("IPCA\n\nCDI", [
        T.Proposal("indexador", 0, 4, {"indexador_norm": "IPCA", "serie": serie}, window_start=0),
        T.Proposal("indexador", 6, 9, {"indexador_norm": "DI", "serie": serie}, window_start=6),
    ])

    assert [(row["indexer"], row["conflict"]) for row in result.rows] == [
        ("IPCA", conflict),
        ("DI", conflict),
    ]


def test_filters_limit_and_force_replace():
    out, calls, conn = run(SRC[:1], cnpj="00001180000126", protocolo="1283787, 1291974", limit=5, force=True)
    params = conn.cur.executed[0][1]
    assert params["cnpjs"] == ["00001180000126"] and params["protocolos"] == ["1283787", "1291974"]
    assert params["limit"] == 5 and params["force"] is True
    sqls = [e[0] for e in conn.cur.executed]
    deletes = [e for e in conn.cur.executed if e[0] == P.REPLACE_SQL]
    assert len(deletes) == 1 and deletes[0][1] == ("1283787", 1, P.PROMPT_VERSION)
    # delete, spans and run row in one transaction
    assert sqls[1:] == ["BEGIN", P.LOCK_SQL, P.REPLACE_SQL, "COMMIT"]
    assert [c[0] for c in calls] == [P.TABLE, P.RUN_TABLE]


@pytest.mark.parametrize("flag", ["cnpj", "protocolo"])
@pytest.mark.parametrize("value", ["", " , , "])
def test_explicit_empty_cli_filter_fails_before_selection_or_download(capsys, flag, value):
    conn = FakeConn(SRC[:1])
    with (
        patch.object(P, "get_pg_client", return_value=conn),
        patch.object(P.DebtTermsRunner, "resolve_extractor", return_value=extractor),
        patch.object(P, "rad_downloader", return_value=downloader) as make_downloader,
        pytest.raises(SystemExit, match="ended error"),
    ):
        P.main([f"--{flag}", value, "--dry-run"])

    assert f"--{flag} must contain at least one" in capsys.readouterr().out
    assert conn.cur.executed == []
    make_downloader.assert_not_called()


def test_downloader_refuses_a_link_off_rad():
    with pytest.raises(P.DownloadError):
        P.rad_downloader()("https://example.com/escritura.pdf")


def test_pending_sql_reads_escrituras_not_yet_read():
    sql = P.PENDING_SQL
    assert "cia_event" in sql and "categoria = %(categoria)s" in sql
    assert "cia_escritura_debt_terms_run" in sql and "LIMIT %(limit)s" in sql
    assert E.CATEGORY == "Escrituras e aditamentos de debêntures"


# -- review round 1 (#1280) -----------------------------------------------------

def mock_client(routes):
    import httpx

    def handler(request):
        return routes[str(request.url)]()

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_downloader_follows_redirects_on_rad_only():
    import httpx
    start = LINK.format(1)
    hop = "https://www.rad.cvm.gov.br/ENET/doc.pdf"
    get = P.rad_downloader(client=mock_client({
        start: lambda: httpx.Response(302, headers={"location": "/ENET/doc.pdf"}),
        hop: lambda: httpx.Response(200, content=ESCRITURA, headers={"content-type": "application/pdf"}),
    }))
    body, ctype = get(start)
    assert body == ESCRITURA and ctype == "application/pdf"


def test_downloader_refuses_an_off_host_redirect():
    import httpx
    start = LINK.format(2)
    calls = []

    def evil():
        calls.append(1)
        return httpx.Response(200, content=ESCRITURA)

    get = P.rad_downloader(client=mock_client({
        start: lambda: httpx.Response(302, headers={"location": "https://evil.example/x.pdf"}),
        "https://evil.example/x.pdf": evil,
    }))
    with pytest.raises(P.OffHost):
        get(start)
    assert calls == []  # the off-host hop is never requested


def test_force_keeps_earlier_reading_when_reread_is_not_a_pdf():
    out, calls, conn = run([SRC[2]], force=True)  # 1000002 answers a zip
    assert calls == []  # no terms, no run row written
    assert not [e for e in conn.cur.executed if e[0] == P.REPLACE_SQL]
    assert out.status == "ok" and "force kept 1" in out.error


def test_short_text_with_a_rate_clause_is_read_not_no_text():
    body = make_pdf(CLAUSE)  # under MIN_TEXT_CHARS of non-blank text
    assert not E.has_text(E.pdf_text(body)[0])
    BODIES[LINK.format(1000005)] = (body, "application/pdf")
    try:
        out, calls, _ = run([("2437", None, "1000005", 1, None, LINK.format(1000005))])
    finally:
        del BODIES[LINK.format(1000005)]
    runs = [c[1][0] for c in calls if c[0] == P.RUN_TABLE]
    assert runs[0]["status"] == "read" and runs[0]["accepted"] == 2


def test_dry_run_exits_non_zero_on_error():
    from src.pipeline import ingest_log

    class Ex:
        def __init__(self, **kw):
            pass

        def run(self, **kw):
            assert kw["dry_run"] is True
            return ingest_log.Outcome(0, "error", "1 filings failed")

    with patch.object(P, "EscrituraDebtTermsExtractor", Ex), pytest.raises(SystemExit) as e:
        P.main(["--dry-run"])
    assert "ended error" in str(e.value)


# -- review round 2 (#1280) -----------------------------------------------------

def test_a_failed_run_row_write_rolls_back_the_spans_and_the_delete():
    calls = []

    def up(cur, table, data, conflict_columns=None):
        calls.append(table)
        if table == P.RUN_TABLE:
            raise RuntimeError("db down")
        return len(data)

    conn = FakeConn(SRC[:1])
    with patch.object(P, "execute_upsert", up), pytest.raises(RuntimeError):
        P.EscrituraDebtTermsExtractor(conn=conn, extractor=extractor, downloader=downloader).run(force=True)
    sqls = [e[0] for e in conn.cur.executed]
    assert calls == [P.TABLE, P.RUN_TABLE]
    assert sqls[1:] == ["BEGIN", P.LOCK_SQL, P.REPLACE_SQL, "ROLLBACK"] and "COMMIT" not in sqls


def test_pg_transaction_commits_or_rolls_back():
    from src.store import pg_client

    ok = FakeConn([])
    with pg_client.transaction(ok) as cur:
        cur.execute("SELECT 1")
    assert [e[0] for e in ok.cur.executed] == ["BEGIN", "SELECT 1", "COMMIT"]
    bad = FakeConn([])
    with pytest.raises(ValueError):
        with pg_client.transaction(bad) as cur:
            raise ValueError("x")
    assert [e[0] for e in bad.cur.executed] == ["BEGIN", "ROLLBACK"]
    assert pg_client.execute_upsert(bad.cur, P.TABLE, []) == 0


def test_clause_headings_wrapped_across_lines():
    for heading in ("Atualização\nMonetária", "juros   remunera-\ntórios", "Remune-\nração\n"):
        text = "x" * 4000 + " " + heading + " IPCA + 6,8770% a.a. " + "y" * 4000
        windows, _ = E.clause_windows(text)
        assert len(windows) == 1, heading
        a, b = windows[0]
        assert "6,8770%" in text[a:b]


# -- review round 3 (#1280) -----------------------------------------------------

def test_http_rad_link_is_fetched_over_https():
    import httpx
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=ESCRITURA, headers={"content-type": "application/pdf"})

    get = P.rad_downloader(client=httpx.Client(transport=httpx.MockTransport(handler)))
    get("http://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=9")
    assert seen == ["https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=9"]
    with pytest.raises(P.OffHost):
        get("http://rad.cvm.gov.br.evil.example/x.pdf")


def test_redirect_to_http_is_refused():
    import httpx
    start = LINK.format(3)
    plain = "http://www.rad.cvm.gov.br/ENET/doc.pdf"
    calls = []

    def downgraded():
        calls.append(1)
        return httpx.Response(200, content=ESCRITURA)

    get = P.rad_downloader(client=mock_client({
        start: lambda: httpx.Response(302, headers={"location": plain}),
        plain: downgraded,
    }))
    with pytest.raises(P.OffHost):
        get(start)
    assert calls == []


def test_protocolo_matches_the_link_number_too():
    sql = P.PENDING_SQL
    assert "e.protocolo = ANY(%(protocolos)s::text[])" in sql
    assert "numProtocolo=([0-9]+)" in sql


def test_a_filter_that_selects_nothing_ends_error():
    out, calls, _ = run([], protocolo="1283787")
    assert out.status == "error" and "selected no pending filing" in out.error and calls == []
    out, _, _ = run([])
    assert out.status == "ok"


def test_filing_write_order_and_a_run_that_lost_the_race():
    out, calls, conn = run(SRC[:1])
    sqls = [e[0] for e in conn.cur.executed]
    assert sqls[1:] == ["BEGIN", P.LOCK_SQL, P.DONE_SQL, P.REPLACE_SQL, "COMMIT"]
    assert conn.cur.executed[2][1] == ("1283787", 1)
    assert [c[0] for c in calls] == [P.TABLE, P.RUN_TABLE]

    class Done(FakeCursor):
        def fetchone(self):
            return (1,)

    conn = FakeConn(SRC[:1])
    conn.cur = Done(SRC[:1])
    written = []
    with patch.object(P, "execute_upsert", lambda c, t, d, conflict_columns=None: written.append(t)):
        out = P.EscrituraDebtTermsExtractor(conn=conn, extractor=extractor, downloader=downloader).run()
    sqls = [e[0] for e in conn.cur.executed]
    assert sqls[1:] == ["BEGIN", P.LOCK_SQL, P.DONE_SQL, "COMMIT"] and written == []
    assert "read by another run 1" in out.error and out.rows == 0

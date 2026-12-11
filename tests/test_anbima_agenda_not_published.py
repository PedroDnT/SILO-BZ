"""Offline contracts for #1411: an agenda page the source does not publish, and
two events on one date and name with different rates.

The "not found" text is the one the agenda tab of CEAP17 rendered on
2026-12-11, under its rendered asset header; the code and issuer here are
synthetic. The TPEN11 pair has the shape that page showed (two 'Pagamento de
juros' rows on 2024-03-15, rates 5,0000 % and 6,5333 %). No browser and no
database are used.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.fetchers import anbima_debenture_fetcher as F
from src.fetchers.anbima_debenture_fetcher import AnbimaPageError, PageCapture
from src.parsers import anbima_debenture as P
from src.pipeline import anbima_debenture_pipeline as A

NOW = datetime(2026, 12, 11, 18, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]

# The agenda tab of a rendered asset whose agenda page does not exist.
NOT_FOUND_AGENDA = """TEST11
LEI 12.431
Emissor
EMISSORA TESTE S.A.
Setor
Energia Elétrica
Comparar debênture
CARACTERÍSTICAS
DOCUMENTOS
PREÇOS
AGENDA DE EVENTOS
Página não encontrada

Essa página não existe ou o endereço digitado está incorreto.

Ir para a página inicial"""
# A CRI/CRA header carries breadcrumbs above the code.
NOT_FOUND_CRI_AGENDA = """HOME
TÍTULOS PRIVADOS
DETALHES DO ATIVO
TST0000001
CRA
ISIN
BRTESTCRA001
CARACTERÍSTICAS
DOCUMENTOS
PREÇOS
AGENDA DE EVENTOS
Página não encontrada

Essa página não existe ou o endereço digitado está incorreto.

Ir para a página inicial"""
# What a code the site does not know shows: no asset header at all.
NOT_FOUND_BARE = """Página não encontrada

Essa página não existe ou o endereço digitado está incorreto.

Ir para a página inicial"""

AGENDA_HEADERS = ["Data do evento", "Data de liquidação", "Evento", "Percentual / Taxa",
                  "Valor pago", "Status"]
TPEN11_PAIR = [
    ["15/03/2024", "15/03/2024", "Pagamento de juros", "5,0000 %", "R$ 67,463070", "LIQUIDADO"],
    ["15/03/2024", "15/03/2024", "Pagamento de juros", "6,5333 %", "R$ 39,789727", "LIQUIDADO"],
]


def agenda(rows, code="TEST11"):
    return PageCapture(code, "agenda", f"https://example.test/{code}/agenda", NOW, "Agenda",
                       [{"headers": AGENDA_HEADERS, "rows": rows}], total_rows=len(rows))


def not_published(code="TEST11", text=NOT_FOUND_AGENDA):
    return PageCapture(code, "agenda", f"https://example.test/{code}/agenda", NOW, text, [],
                       not_published=True)


# ── the fetcher ──────────────────────────────────────────────────────────────
class AgendaTab:
    def __init__(self, text):
        self.text, self.urls = text, []

    async def goto(self, url, **kw):
        self.urls.append(url)

    async def wait_for_selector(self, selector, **kw):
        assert "Página não encontrada" in selector  # never waits 45 s for a counter
        return None

    async def query_selector(self, selector):
        return None

    async def inner_text(self, selector):
        return self.text

    async def evaluate(self, js):
        return []

    async def close(self):
        return None


class Browser:
    def __init__(self, tab):
        self.tab = tab

    async def new_page(self):
        return self.tab


async def _no_sleep(_):
    return None


def fetch_agenda(text, code="TEST11", base_url=F.BASE_URL):
    f = F.AnbimaDebentureFetcher(base_url=base_url)
    tab = AgendaTab(text)
    f._browser = Browser(tab)
    with patch("asyncio.sleep", _no_sleep):
        return asyncio.run(f.fetch(code, "agenda")), tab


@pytest.mark.parametrize("text,code,base", [
    (NOT_FOUND_AGENDA, "TEST11", F.BASE_URL),
    (NOT_FOUND_CRI_AGENDA, "TST0000001", F.CRI_CRA_BASE_URL),
])
def test_not_found_agenda_under_the_asset_header_is_not_published_at_once(text, code, base):
    cap, tab = fetch_agenda(text, code, base)
    assert cap.not_published and cap.page == "agenda" and cap.tables == []
    assert cap.total_rows is None and len(cap.sha256) == 64
    assert len(tab.urls) == 1  # no retry


def test_not_found_without_the_asset_header_stays_a_failure():
    f = F.AnbimaDebentureFetcher(max_retries=2)
    tab = AgendaTab(NOT_FOUND_BARE)
    f._browser = Browser(tab)
    with patch("asyncio.sleep", _no_sleep), pytest.raises(AnbimaPageError, match="without the asset header"):
        asyncio.run(f.fetch("TEST11", "agenda"))
    assert len(tab.urls) == 3


def test_header_check_needs_the_code_above_the_not_found_line():
    assert F.agenda_not_published(NOT_FOUND_AGENDA, "TEST11")
    assert F.agenda_not_published(NOT_FOUND_CRI_AGENDA, "TST0000001")
    assert not F.agenda_not_published(NOT_FOUND_AGENDA, "OTHER11")
    assert not F.agenda_not_published(NOT_FOUND_BARE, "TEST11")
    assert not F.agenda_not_published(NOT_FOUND_BARE + "\nTEST11", "TEST11")
    assert not F.agenda_not_published("TEST11\nNenhum evento", "TEST11")


# ── the parser ───────────────────────────────────────────────────────────────
def test_two_events_on_one_date_with_different_rates_both_parse():
    rows = P.parse_agenda(agenda(TPEN11_PAIR))
    assert [(r["data_evento"], r["evento"], r["percentual_taxa_pct"], r["valor_pago_brl"]) for r in rows] == [
        (date(2024, 3, 15), "Pagamento de juros", Decimal("5.0000"), Decimal("67.463070")),
        (date(2024, 3, 15), "Pagamento de juros", Decimal("6.5333"), Decimal("39.789727")),
    ]


def test_same_rate_twice_on_one_key_still_raises():
    with pytest.raises(P.AnbimaParseError, match="duplicate"):
        P.parse_agenda(agenda([TPEN11_PAIR[0], TPEN11_PAIR[0]]))


def test_agenda_row_without_a_rate_raises_instead_of_a_null_key():
    row = ["15/07/2026", "15/07/2026", "Pagamento de juros", "-", "-", "PREVISTO"]
    with pytest.raises(P.AnbimaParseError, match="without a rate"):
        P.parse_agenda(agenda([row]))


# ── the pipeline ─────────────────────────────────────────────────────────────
class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def fetch(self, code, page):
        value = self.pages[(code, page)]
        if isinstance(value, Exception):
            raise value
        return value


def run(pages, codes, page_names=("agenda",), asset="debentures"):
    written = []

    def fake_upsert(client, table, rows, conflict_columns=None):
        written.append((table, [dict(r) for r in rows], conflict_columns))
        return len(rows)

    with patch.object(A, "upsert_rows", side_effect=fake_upsert), \
         patch.object(A.ingest_log, "start"), patch.object(A.ingest_log, "finish") as finish:
        ing = A.AnbimaDebentureIngestor(conn=MagicMock(), asset=asset,
                                        fetcher_factory=lambda: FakeFetcher(pages))
        try:
            result = asyncio.run(ing.ingest(codes, page_names))
        except Exception as exc:  # noqa: BLE001 — returned for the assertion
            result = exc
    return result, written, finish.call_args.kwargs


def captures(written):
    return [r[0] for t, r, _ in written if t.endswith("_capture")]


def test_not_published_agenda_writes_evidence_no_rows_and_stays_green():
    result, written, log = run({("TEST11", "agenda"): not_published()}, ["TEST11"])
    assert result == 0 and log["status"] == "ok"
    [c] = captures(written)
    assert c["status"] == "not_published" and c["rows_parsed"] == 0
    assert len(c["payload_sha256"]) == 64 and c["error"] is None and c["raw_text"] is None
    assert [t for t, _, _ in written] == [A.CAPTURE_TABLE]  # no event row, not even an empty upsert


def codes(n):
    return [f"TST{i:03d}" for i in range(n)]


def test_not_published_at_the_limit_is_green():
    cs = codes(A.NOT_PUBLISHED_LIMIT)
    result, _, log = run({(c, "agenda"): not_published(c, NOT_FOUND_AGENDA.replace("TEST11", c)) for c in cs}, cs)
    assert result == 0 and log["status"] == "ok"


def test_not_published_above_the_limit_turns_the_run_red():
    cs = codes(A.NOT_PUBLISHED_LIMIT + 1)
    result, written, log = run({(c, "agenda"): not_published(c) for c in cs}, cs)
    assert isinstance(result, A.ingest_log.PartialIngestError)
    assert log["status"] == "error" and "above the limit" in str(result)
    assert {c["status"] for c in captures(written)} == {"not_published"}


@pytest.mark.parametrize("page", ["caracteristicas", "precos"])
def test_not_found_characteristics_or_price_page_stays_red(page):
    pages = {("TEST11", page): AnbimaPageError("'text=CNPJ' never rendered")}
    result, written, log = run(pages, ["TEST11"], page_names=(page,))
    assert isinstance(result, A.ingest_log.PartialIngestError) and log["status"] == "error"
    assert captures(written)[0]["status"] == "fetch_error"


def test_a_not_published_capture_on_another_page_is_never_honoured():
    cap = PageCapture("TEST11", "precos", "https://example.test/precos", NOW, NOT_FOUND_AGENDA, [],
                      not_published=True)
    result, written, log = run({("TEST11", "precos"): cap}, ["TEST11"], page_names=("precos",))
    assert isinstance(result, A.ingest_log.PartialIngestError)
    [c] = captures(written)
    assert c["status"] == "fetch_error" and c["error"] and c["payload_sha256"] is None


@pytest.mark.parametrize("asset,table", [("debentures", "anbima_debenture_event"),
                                         ("cri_cra", "anbima_cri_cra_event")])
def test_both_rows_of_the_pair_reach_the_upsert_on_the_wider_key(asset, table):
    result, written, log = run({("TEST11", "agenda"): agenda(TPEN11_PAIR)}, ["TEST11"], asset=asset)
    assert result == 2 and log["status"] == "ok"
    [(_, rows, key)] = [w for w in written if w[0] == table]
    assert key == "codigo,data_evento,evento,percentual_taxa_pct" == A.EVENT_KEY
    assert sorted(r["percentual_taxa_pct"] for r in rows) == [Decimal("5.0000"), Decimal("6.5333")]


def test_agenda_row_without_a_rate_is_a_parse_error_in_the_run():
    row = ["15/07/2026", "15/07/2026", "Pagamento de juros", "-", "-", "PREVISTO"]
    result, written, log = run({("TEST11", "agenda"): agenda([row])}, ["TEST11"])
    assert isinstance(result, A.ingest_log.PartialIngestError) and log["rows"] == 0
    [c] = captures(written)
    assert c["status"] == "parse_error" and "without a rate" in c["error"]


def test_dry_run_reports_a_not_published_agenda():
    pages = {("TEST11", "agenda"): not_published()}
    with patch.object(A, "fetcher_for", return_value=lambda: FakeFetcher(pages)):
        out = asyncio.run(A.dry_run(["TEST11"], ["agenda"]))
    assert out["TEST11"]["agenda"]["status"] == "not_published" and out["TEST11"]["agenda"]["rows"] == 0


# ── the schema ───────────────────────────────────────────────────────────────
def test_migration_and_schema_declare_not_published_and_the_wider_event_key():
    mig = (ROOT / "src/store/migrations/104_anbima_not_published_event_rate_key.sql").read_text()
    schema = (ROOT / "src/store/schema.sql").read_text()
    for t in ("anbima_debenture", "anbima_cri_cra"):
        assert f"CONSTRAINT uq_{t}_event UNIQUE (codigo, data_evento, evento, percentual_taxa_pct)" in schema
        assert f"'{t}_event'" in mig and f"'{t}_capture'" in mig
    assert schema.count("'parsed', 'no_data', 'not_published', 'fetch_error', 'parse_error'") == 2
    assert schema.count("status IN ('parsed', 'no_data', 'not_published') AND payload_sha256 IS NOT NULL") == 2
    assert schema.count("percentual_taxa_pct NUMERIC NOT NULL") == 2
    assert "SET NOT NULL" in mig and "UNIQUE (codigo, data_evento, evento, percentual_taxa_pct)" in mig
    assert mig.strip().startswith("--") and "BEGIN;" in mig and mig.rstrip().endswith("COMMIT;")
    assert "GRANT" not in mig

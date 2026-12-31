"""Offline ANBIMA debenture contracts (#1006).

Page labels and table headers are the ones data.anbima.com.br rendered on
2026-10-21; every value is synthetic. No browser and no database are used.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import urlparse

import pytest

from src.fetchers.anbima_debenture_fetcher import AnbimaPageError, PageCapture
from src.parsers import anbima_cri_cra as C
from src.parsers import anbima_debenture as P
from src.parsers.anbima_listing import Listed
from src.pipeline import anbima_debenture_pipeline as A
from src.store import pg_client

NOW = datetime(2026, 10, 21, 22, 0, tzinfo=timezone.utc)
MIGRATIONS = Path(__file__).resolve().parents[1] / "src/store/migrations"

CARACTERISTICAS = """HOME
DEBÊNTURES
DETALHES DO ATIVO
TEST11
LEI 12.431
Emissor
EMISSORA TESTE S.A.
Setor
Energia Elétrica
1ª Série

CONDIÇÕES GERAIS DA SÉRIE

Remuneração
IPCA + 6,5000%
Data de início da rentabilidade
13/02/2026
Expressão do papel
252 dias
Quantidade da série na data de emissão
1.000
Volume da série na data de emissão
R$ 1.000.000,00
VNE (Valor nominal na emissão)
R$ 1.000,00
VNA (Valor nominal atual)
R$ 1.036,781970
Quantidade em mercado na B3
900
Estoque em mercado na B3
R$ 950.000,000000
Data da emissão
15/01/2026
Data de vencimento
15/01/2038
Próxima repactuação
-
Prazo da emissão
12 anos
Resgate antecipado
Não
ISIN
BRTESTDBS001
Data do próximo evento na agenda
15/01/2027

INCENTIVO

Lei 12.431
Sim
Artigo
2º

12ª Emissão

EMISSOR

Empresa
EMISSORA TESTE S.A.
Setor
Energia Elétrica
CNPJ
27.541.839/0001-93

CONDIÇÕES GERAIS DA EMISSÃO

Volume da emissão
R$ 2.000.000,00
Quantidade da emissão
2.000
Quantidade em mercado na B3
1.800

AGENTES CONTRATADOS

Coordenador líder
BANCO COORDENADOR S.A.
27.541.839/0001-93
Agente fiduciário
FIDUCIARIO TESTE DTVM
11.444.777/0001-61
Banco mandatário
BANCO MANDATARIO S/A

GARANTIAS

Garantia
Quirografária
TEST11
"""

AGENDA_HEADERS = ["Data do evento", "Data de liquidação", "Evento", "Percentual / Taxa",
                  "Valor pago", "Status"]
RATE_HEADERS = ["Data", "Intervalo indic. mín.", "Intervalo indic. máx.", "Taxa de compra",
                "Taxa de venda", "Taxa indicativa", "Desvio padrão", "Duration (dias úteis)",
                "% PU Par", "PU Indicativo", "% REUNE", "Referência NTN-B"]
COMPACT_RATE_HEADERS = ["Data de referência", "PU Indicativo", "Taxa indicativa", "Duration",
                        "REUNE", "Referência NTN-B"]
HIST_HEADERS = ["Data de referência", "VNA", "PU PAR", "PU do evento"]
HIST = {"headers": HIST_HEADERS, "rows": [["21/10/2026", "R$ 1.000,000000", "R$ 1.025,1", "-"]]}


def cap(page, text="", tables=(), total=None, code="TEST11"):
    return PageCapture(code, page, f"https://data.anbima.com.br/debentures/{code}/{page}",
                       NOW, text, list(tables), total_rows=total)


def agenda(rows, total=None):
    return cap("agenda", "Agenda", [{"headers": AGENDA_HEADERS, "rows": rows}],
               total=len(rows) if total is None else total)


def rates(rows):
    return cap("precos", "Preços", [{"headers": RATE_HEADERS, "rows": rows}, HIST])


def compact_rates(rows, headers=COMPACT_RATE_HEADERS):
    return cap("precos", "Preços", [{"headers": headers, "rows": rows}, HIST])


RATE_ROW = ["20/10/2026", "7,91", "8,06", "8,2307", "-", "7,9891", "0,07", "1.775", "91,01",
            "R$ 959,554419", "50%", "15/05/2035"]
COMPACT_RATE_ROW = ["22/10/2026", "R$ 1.031,234567", "0,4813", "478", "-", "-"]


# ── remuneration text ────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,index,form,rate", [
    ("IPCA + 6,5700%", "IPCA", "spread", "6.5700"),
    ("DI + 0,4900%", "DI", "spread", "0.4900"),
    ("114,6500% DI", "DI", "percentual", "114.6500"),
    ("Pré-Fixado 14,3549%", "PRE", "prefixado", "14.3549"),
    ("IGPM + 6,0000%", "IGPM", "spread", "6.0000"),
])
def test_remuneracao_splits_indexer_and_rate(text, index, form, rate):
    out = P.parse_remuneracao(text)
    assert out == {"remuneracao": text, "indexador": index, "forma_remuneracao": form,
                   "taxa_remuneracao_pct": Decimal(rate)}


def test_unknown_remuneracao_keeps_text_and_guesses_nothing():
    out = P.parse_remuneracao("Outros - ver escritura")
    assert out["remuneracao"] == "Outros - ver escritura"
    assert out["indexador"] is out["forma_remuneracao"] is out["taxa_remuneracao_pct"] is None


# ── characteristics ──────────────────────────────────────────────────────────
def test_characteristics_read_each_block_by_label():
    row = P.parse_caracteristicas(cap("caracteristicas", CARACTERISTICAS))
    assert row["codigo"] == "TEST11" and row["isin"] == "BRTESTDBS001"
    assert row["emissor"] == "EMISSORA TESTE S.A." and row["emissor_cnpj"] == "27541839000193"
    assert (row["indexador"], row["taxa_remuneracao_pct"]) == ("IPCA", Decimal("6.5000"))
    assert row["data_emissao"] == date(2026, 1, 15) and row["data_vencimento"] == date(2038, 1, 15)
    assert row["vna_brl"] == Decimal("1036.781970")
    # "Quantidade em mercado na B3" repeats: the series block wins, never the issue's.
    assert row["quantidade_mercado_b3"] == Decimal("900")
    assert row["quantidade_emissao"] == Decimal("2000")
    assert row["proxima_repactuacao"] is None and row["resgate_antecipado"] is False
    assert row["lei_12431"] is True and row["lei_12431_artigo"] == "2º"
    assert row["agente_fiduciario_cnpj"] == "11444777000161"
    assert row["banco_mandatario"] == "BANCO MANDATARIO S/A" and row["banco_mandatario_cnpj"] is None
    assert (row["serie"], row["emissao"], row["garantia"]) == ("1ª Série", "12ª Emissão", "Quirografária")


def test_characteristics_without_a_required_label_raise():
    text = CARACTERISTICAS.replace("CNPJ\n27.541.839/0001-93\n", "")
    with pytest.raises(P.AnbimaParseError, match="emissor_cnpj"):
        P.parse_caracteristicas(cap("caracteristicas", text))


def test_invalid_issuer_cnpj_is_never_stored():
    text = CARACTERISTICAS.replace("CNPJ\n27.541.839/0001-93", "CNPJ\n11.222.333/0001-82")
    with pytest.raises(P.AnbimaParseError, match="invalid CNPJ"):
        P.parse_caracteristicas(cap("caracteristicas", text))


# ── agenda ───────────────────────────────────────────────────────────────────
def test_agenda_rows_as_published():
    rows = P.parse_agenda(agenda([
        ["15/07/2026", "15/07/2026", "Pagamento de juros", "6,5700 %", "R$ 26,883418", "LIQUIDADO"],
        ["15/01/2035", "15/01/2035", "Amortizacao", "25,0000 %", "-", "PREVISTO"],
        ["15/01/2035", "15/01/2035", "Pagamento de juros", "6,5700 %", "-", "PREVISTO"],
    ]))
    assert len(rows) == 3
    assert rows[0]["valor_pago_brl"] == Decimal("26.883418")
    assert rows[1]["percentual_taxa_pct"] == Decimal("25.0000") and rows[1]["valor_pago_brl"] is None


def test_agenda_columns_are_found_by_header_not_position():
    row = ["15/07/2026", "15/07/2026", "Pagamento de juros", "6,5700 %", "R$ 1,00", "LIQUIDADO"]
    rev = cap("agenda", "", [{"headers": AGENDA_HEADERS[::-1], "rows": [row[::-1]]}], total=1)
    assert P.parse_agenda(rev) == P.parse_agenda(agenda([row]))


def test_agenda_short_of_anbima_count_raises():
    row = ["15/07/2026", "15/07/2026", "Pagamento de juros", "6,5700 %", "-", "PREVISTO"]
    with pytest.raises(P.AnbimaParseError, match="ANBIMA shows 28"):
        P.parse_agenda(agenda([row], total=28))


def test_duplicate_agenda_key_raises_instead_of_overwriting():
    row = ["15/07/2026", "15/07/2026", "Pagamento de juros", "6,5700 %", "-", "PREVISTO"]
    with pytest.raises(P.AnbimaParseError, match="duplicate"):
        P.parse_agenda(agenda([row, row]))


# ── indicative prices ────────────────────────────────────────────────────────
def test_rates_as_published_and_dash_is_null():
    (row,) = P.parse_precos(rates([RATE_ROW]))
    assert row["data_referencia"] == date(2026, 10, 20)
    assert row["taxa_indicativa_pct"] == Decimal("7.9891")
    assert row["taxa_venda_pct"] is None  # '-' on the page, never filled
    assert row["duration_du"] == Decimal("1775") and row["pct_reune"] == Decimal("50")
    assert row["pu_indicativo_brl"] == Decimal("959.554419")
    assert row["referencia_ntnb"] == date(2035, 5, 15)


def test_bond_without_indicative_prices_yields_no_rows():
    assert P.parse_precos(cap("precos", "", [HIST])) == []


def test_price_page_without_any_table_raises():
    with pytest.raises(P.AnbimaParseError):
        P.parse_precos(cap("precos", "", []))


def test_changed_rate_header_raises():
    headers = [h if h != "Taxa de compra" else "Taxa de compra (%)" for h in RATE_HEADERS]
    page = cap("precos", "", [{"headers": headers, "rows": [RATE_ROW]}, HIST])
    with pytest.raises(P.AnbimaParseError, match="taxa de compra"):
        P.parse_precos(page)


def test_bad_number_raises():
    bad = RATE_ROW.copy()
    bad[5] = "n/d"
    with pytest.raises(P.AnbimaParseError, match="not a number"):
        P.parse_precos(rates([bad]))


def test_compact_rates_carry_only_the_published_fields():
    [row] = P.parse_precos(compact_rates([COMPACT_RATE_ROW]))
    assert row == {
        "codigo": "TEST11",
        "data_referencia": date(2026, 10, 22),
        "pu_indicativo_brl": Decimal("1031.234567"),
        "taxa_indicativa_pct": Decimal("0.4813"),
        "duration_du": Decimal("478"),
        "pct_reune": None,
        "referencia_ntnb": None,
    }
    with pytest.raises(P.AnbimaParseError):
        C.parse_precos(compact_rates([COMPACT_RATE_ROW]))


@pytest.mark.parametrize("headers", [
    COMPACT_RATE_HEADERS[:-1],
    [*COMPACT_RATE_HEADERS, "REUNE"],
    [*COMPACT_RATE_HEADERS, "Coluna desconhecida"],
])
def test_compact_rates_require_known_unambiguous_headers(headers):
    with pytest.raises(P.AnbimaParseError):
        P.parse_precos(compact_rates([COMPACT_RATE_ROW], headers))


@pytest.mark.parametrize("rows, message", [
    ([["31/02/2026", *COMPACT_RATE_ROW[1:]]], "not a dd/mm/yyyy date"),
    ([COMPACT_RATE_ROW, COMPACT_RATE_ROW], "duplicate rate dates"),
    ([COMPACT_RATE_ROW[:-1]], "compact rate row"),
])
def test_compact_rates_reject_malformed_rows(rows, message):
    with pytest.raises(P.AnbimaParseError, match=message):
        P.parse_precos(compact_rates(rows))


# ── pipeline ─────────────────────────────────────────────────────────────────
class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def list_codes(self):
        return [Listed("TEST11", True)]

    async def fetch(self, code, page):
        value = self.pages[(code, page)]
        if isinstance(value, Exception):
            raise value
        return value


def run(pages, codes=("TEST11",), page_names=A.PAGES):
    written = []

    def fake_upsert(client, table, rows, conflict_columns=None):
        written.append((table, [dict(r) for r in rows], conflict_columns))
        return len(rows)

    with patch.object(A, "upsert_rows", side_effect=fake_upsert), \
         patch.object(A.ingest_log, "start"), patch.object(A.ingest_log, "finish") as finish:
        ing = A.AnbimaDebentureIngestor(conn=MagicMock(), fetcher_factory=lambda: FakeFetcher(pages))
        import asyncio
        try:
            result = asyncio.run(ing.ingest(codes, page_names))
        except Exception as exc:  # noqa: BLE001 — returned for the assertion
            result = exc
    return result, written, finish.call_args.kwargs


def good_pages():
    return {
        ("TEST11", "caracteristicas"): cap("caracteristicas", CARACTERISTICAS),
        ("TEST11", "agenda"): agenda([["15/07/2026", "15/07/2026", "Pagamento de juros",
                                       "6,5700 %", "-", "PREVISTO"]]),
        ("TEST11", "precos"): rates([RATE_ROW]),
    }


@pytest.mark.parametrize("codes, pages, key", [
    (None, ("precos",), "debentures"),
    (None, A.PAGES, "full_debentures"),
    (None, ("agenda", "precos"), "subset_debentures"),
    (["TEST11"], ("precos",), "subset_debentures"),
])
def test_a_weekly_or_single_code_capture_cannot_clear_a_failed_price_scan(codes, pages, key):
    import asyncio
    ing = A.AnbimaDebentureIngestor(conn=MagicMock(), fetcher_factory=lambda: FakeFetcher(good_pages()))
    with patch.object(A, "upsert_rows", return_value=1), patch.object(A.ingest_log, "start") as start, \
            patch.object(A.ingest_log, "finish") as finish:
        assert asyncio.run(ing.ingest(codes, pages)) == len(pages)
    assert start.call_count == finish.call_count == 1
    assert start.call_args.args[2:4] == ("anbima", key)
    assert finish.call_args.args[2:4] == ("anbima", key)


def test_green_run_writes_evidence_before_data_and_one_log_row():
    result, written, log = run(good_pages())
    assert result == 3 and log["status"] == "ok" and log["rows"] == 3
    tables = [t for t, _, _ in written]
    for data_table in ("anbima_debenture", "anbima_debenture_event", "anbima_debenture_indicative"):
        assert tables.index(A.CAPTURE_TABLE) < tables.index(data_table)
    captures = [r[0] for t, r, _ in written if t == A.CAPTURE_TABLE]
    assert {c["status"] for c in captures} == {"parsed"}
    assert all("compact_prices" not in c for c in captures)
    assert all(c["raw_text"] is None and len(c["payload_sha256"]) == 64 for c in captures)
    run_ids = {c["capture_id"] for c in captures}
    data_ids = {r["capture_id"] for t, rows, _ in written if t != A.CAPTURE_TABLE for r in rows}
    assert len(run_ids) == 1 and data_ids == run_ids


def test_parse_failure_keeps_raw_text_and_turns_the_run_red():
    pages = good_pages()
    pages[("TEST11", "caracteristicas")] = cap("caracteristicas", "a changed layout")
    result, written, log = run(pages)
    assert isinstance(result, A.ingest_log.PartialIngestError)
    assert log["status"] == "error" and log["rows"] == 2
    bad = next(r[0] for t, r, _ in written if t == A.CAPTURE_TABLE and r[0]["page"] == "caracteristicas")
    assert bad["status"] == "parse_error" and bad["raw_text"] == "a changed layout" and bad["error"]
    assert "anbima_debenture" not in [t for t, _, _ in written]


def test_fetch_failure_is_recorded_and_never_empty_success():
    pages = good_pages()
    pages[("TEST11", "precos")] = AnbimaPageError("never rendered")
    result, written, log = run(pages)
    assert isinstance(result, A.ingest_log.PartialIngestError)
    assert log["status"] == "error"
    bad = next(r[0] for t, r, _ in written if t == A.CAPTURE_TABLE and r[0]["page"] == "precos")
    assert bad["status"] == "fetch_error" and "never rendered" in bad["error"]


def test_bond_without_rates_is_no_data_not_failure():
    pages = good_pages()
    pages[("TEST11", "precos")] = cap("precos", "", [HIST])
    result, written, log = run(pages)
    assert result == 2 and log["status"] == "ok"
    st = {r[0]["page"]: r[0]["status"] for t, r, _ in written if t == A.CAPTURE_TABLE}
    assert st["precos"] == "no_data"


@pytest.mark.parametrize("affected", [0, 1])
def test_compact_prices_use_the_guarded_upsert_after_writing_capture(affected):
    pages = {("TEST11", "precos"): compact_rates([COMPACT_RATE_ROW])}
    with patch.object(A, "upsert_compact_debenture_prices", return_value=affected) as guarded:
        result, written, log = run(pages, codes=None, page_names=("precos",))
    assert result == affected and log["status"] == "ok" and log["rows"] == affected
    [(table, [capture], _)] = written
    assert table == A.CAPTURE_TABLE and capture["status"] == "parsed"
    assert capture["compact_prices"] is True and capture["rows_parsed"] == 1
    [row] = guarded.call_args.args[1]
    assert row["capture_id"] == capture["capture_id"]
    assert row["observed_at"] == capture["observed_at"]
    assert "taxa_compra_pct" not in row


def test_compact_upsert_guards_the_entire_existing_observation():
    [row] = P.parse_precos(compact_rates([COMPACT_RATE_ROW]))
    row.update(capture_id="10000000-0000-4000-8000-000000000001", observed_at=NOW)
    client = MagicMock()
    client.cursor.return_value.__enter__.return_value.rowcount = 0
    with patch.object(pg_client.psycopg2.extras, "execute_values") as write:
        assert pg_client.upsert_compact_debenture_prices(client, [row]) == 0
    sql = " ".join(write.call_args.args[1].split())
    update, guard = sql.split(" WHERE ", 1)
    assert "ON CONFLICT (codigo,data_referencia) DO UPDATE" in update
    assert "capture_id=EXCLUDED.capture_id" in update
    assert "receipt.capture_id = anbima_debenture_indicative.capture_id" in guard
    assert "receipt.codigo = anbima_debenture_indicative.codigo" in guard
    assert "receipt.page = 'precos' AND receipt.status = 'parsed' AND receipt.compact_prices" in guard
    assert "anbima_debenture_indicative.observed_at <= EXCLUDED.observed_at" in guard


def test_real_compact_upserts_use_receipt_and_count_actual_writes(monkeypatch):
    url = os.getenv("SILO_TEST_DEBENTURE_DATABASE_URL")
    if not url:
        pytest.skip("requires a disposable loopback Postgres database")
    destination = urlparse(url)
    assert destination.hostname in {"localhost", "127.0.0.1", "::1"}
    assert destination.path == "/silo_debenture_test" and not destination.query
    monkeypatch.setenv("POSTGRES_URL", url)
    monkeypatch.setenv("CVM_UPSERT_CHUNK_SIZE", "1")
    client = pg_client.get_pg_client()
    try:
        _check_compact_receipts_in_postgres(client)
    finally:
        client.closeall()


def _check_compact_receipts_in_postgres(client):
    capture_table, indicative = A.CAPTURE_TABLE, "anbima_debenture_indicative"
    key = "codigo,data_referencia"
    first = date(2026, 10, 21)
    second = date(2026, 10, 22)

    def receipt(capture_id, **fields):
        rec = {"capture_id": capture_id, "codigo": "TEST11", "page": "precos", "observed_at": NOW,
               "source_url": "https://example.test/prices", "status": "parsed", "payload_sha256": "a" * 64,
               **fields}
        pg_client.upsert_rows(client, capture_table, [rec], "capture_id,codigo,page")

    def quote(day, capture_id, time=NOW, value="1032"):
        [row] = P.parse_precos(compact_rates([COMPACT_RATE_ROW]))
        row.update(data_referencia=day, capture_id=capture_id, observed_at=time, pu_indicativo_brl=Decimal(value))
        return row

    old_id = "10000000-0000-4000-8000-000000000001"
    compact_id = "10000000-0000-4000-8000-000000000002"
    revision_id = "10000000-0000-4000-8000-000000000003"
    with client.cursor() as cur:
        cur.execute("SELECT to_regclass('public.anbima_debenture_capture')")
        assert cur.fetchone() == (None,)
        cur.execute((MIGRATIONS / "80_anbima_debentures.sql").read_text())
    receipt(old_id)
    # A detailed price receipt can have all six additional fields NULL.
    [detailed] = P.parse_precos(rates([
        ["21/10/2026", "-", "-", "-", "-", "0,4813", "-", "478", "-", "R$ 1.031", "-", "-"],
    ]))
    detailed.update(capture_id=old_id, observed_at=NOW)
    assert pg_client.upsert_rows(client, indicative, [detailed], key) == 1
    with client.cursor() as cur:
        for _ in range(2):
            cur.execute((MIGRATIONS / "100_anbima_debenture_compact_prices.sql").read_text())

    receipt(old_id, codigo="TEST22", compact_prices=True)
    receipt(old_id, page="agenda", compact_prices=True)
    receipt(compact_id, compact_prices=True)
    receipt(revision_id, compact_prices=True)
    batch = [quote(first, compact_id), quote(second, compact_id)]
    assert pg_client.upsert_compact_debenture_prices(client, batch) == 1
    assert pg_client.upsert_compact_debenture_prices(client, batch) == 0
    revised = quote(second, revision_id, NOW + timedelta(minutes=1), "1033")
    assert pg_client.upsert_compact_debenture_prices(client, [revised]) == 1
    assert pg_client.upsert_compact_debenture_prices(client, batch) == 0

    with client.cursor() as cur:
        cur.execute(f"SELECT data_referencia, capture_id::text, pu_indicativo_brl FROM {indicative} ORDER BY 1")
        assert cur.fetchall() == [(first, old_id, Decimal("1031")), (second, revision_id, Decimal("1033"))]

    # A new 11-column observation can replace a prior six-column observation.
    # But a subsequent six-column read must not combine old extra values with
    # a new receipt. A full observation remains protected even when a reduced
    # observation is newer, and stale reduced captures cannot replace newer ones.
    rich_id = "10000000-0000-4000-8000-000000000004"
    narrow_id = "10000000-0000-4000-8000-000000000005"
    receipt(rich_id, compact_prices=True)
    receipt(narrow_id, compact_prices=True)
    rich_cells = NO_PAR_ROW.copy()
    rich_cells[1] = "7,25"
    [rich] = P.parse_precos(no_par([rich_cells]))
    rich.update(data_referencia=second, capture_id=rich_id,
                observed_at=NOW + timedelta(minutes=2))
    assert pg_client.upsert_compact_debenture_prices(client, [rich]) == 1
    narrow = quote(second, narrow_id, NOW + timedelta(minutes=3), "1234")
    assert pg_client.upsert_compact_debenture_prices(client, [narrow]) == 0
    assert pg_client.upsert_compact_debenture_prices(client, [revised]) == 0
    assert pg_client.upsert_compact_debenture_prices(client, [rich]) == 0
    with client.cursor() as cur:
        cur.execute(f"SELECT capture_id::text, observed_at, intervalo_min_pct "
                    f"FROM {indicative} WHERE codigo=%s AND data_referencia=%s",
                    ("TEST11", second))
        assert cur.fetchone() == (rich_id, rich["observed_at"], Decimal("7.25"))


def test_listed_price_missing_from_price_page_is_an_audited_error():
    pages = {("TEST11", "precos"): cap("precos", "", [HIST])}
    result, written, log = run(pages, codes=None, page_names=("precos",))
    assert isinstance(result, A.ingest_log.PartialIngestError)
    assert log["status"] == "error" and log["rows"] == 0
    _, entries, _ = written[0]
    assert entries[0]["status"] == "parse_error"
    assert "listing showed an indicative PU" in entries[0]["error"]


@pytest.mark.parametrize("text", ["", " , ", "CG-1"])
def test_codes_are_checked(text):
    with pytest.raises(ValueError):
        A.parse_codes(text)


def test_migration_and_schema_declare_the_four_private_tables():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    mig = (root / "src/store/migrations/80_anbima_debentures.sql").read_text()
    schema = (root / "src/store/schema.sql").read_text()
    for name in ("uq_anbima_debenture_capture", "uq_anbima_debenture ", "uq_anbima_debenture_event",
                 "uq_anbima_debenture_indicative"):
        assert name in mig and name in schema
    assert "GRANT SELECT" not in mig


# ── 2026-12-23 incident regressions ──────────────────────────────────────────
# Synthetic prices, actual incident header shape: 11 columns, no % PU Par.
NO_PAR_HEADERS = [h for h in RATE_HEADERS if h != "% PU Par"]
NO_PAR_ROW = ["22/12/2026", "-", "-", "-", "-", "-", "-", "-",
              "R$ 39,123456", "40%", "-"]


def no_par(rows, headers=NO_PAR_HEADERS):
    return cap("precos", "Preços", [{"headers": headers, "rows": rows}, HIST])


def test_no_par_layout_preserves_published_values_and_dated_nulls():
    blank = ["21/12/2026", *(["-"] * 10)]
    rows = P.parse_precos(no_par([NO_PAR_ROW, blank]))
    assert len(rows) == 2
    assert rows[0]["pu_indicativo_brl"] == Decimal("39.123456")
    assert rows[0]["pct_reune"] == Decimal("40")
    assert rows[0]["taxa_indicativa_pct"] is None
    assert rows[1]["data_referencia"] == date(2026, 12, 21)
    assert rows[1]["pu_indicativo_brl"] is None
    assert all("pct_pu_par" not in row for row in rows)
    assert P.parse_precos(no_par([NO_PAR_ROW[::-1]], NO_PAR_HEADERS[::-1])) == rows[:1]
    with pytest.raises(P.AnbimaParseError):
        C.parse_precos(no_par([NO_PAR_ROW]))


@pytest.mark.parametrize("headers", [
    NO_PAR_HEADERS[:-1],
    [*NO_PAR_HEADERS, "Coluna desconhecida"],
    [*NO_PAR_HEADERS, "Taxa indicativa"],
])
def test_no_par_layout_does_not_accept_unrecognized_or_duplicate_headers(headers):
    with pytest.raises(P.AnbimaParseError):
        P.parse_precos(no_par([NO_PAR_ROW], headers))


@pytest.mark.parametrize("rows", [
    [NO_PAR_ROW[:-1]],
    [NO_PAR_ROW + ["-"]],
    [NO_PAR_ROW, NO_PAR_ROW],
    [["31/02/2026", *NO_PAR_ROW[1:]]],
])
def test_no_par_layout_rejects_malformed_or_duplicate_rows(rows):
    with pytest.raises(P.AnbimaParseError):
        P.parse_precos(no_par(rows))


def test_no_par_layout_uses_guarded_write_and_its_own_receipt():
    with patch.object(A, "upsert_compact_debenture_prices", return_value=1) as guarded:
        result, written, log = run({("TEST11", "precos"): no_par([NO_PAR_ROW])},
                                   codes=None, page_names=("precos",))
    assert result == 1 and log["status"] == "ok"
    [(table, [receipt], _)] = written
    assert table == A.CAPTURE_TABLE and receipt["compact_prices"] is True
    [row] = guarded.call_args.args[1]
    assert row["capture_id"] == receipt["capture_id"]
    assert row["observed_at"] == receipt["observed_at"]
    assert "pct_pu_par" not in row
    assert row["intervalo_min_pct"] is None


@pytest.mark.parametrize("capture,omits", [
    (compact_rates([COMPACT_RATE_ROW]), ("intervalo_min_pct", "intervalo_max_pct",
                                        "taxa_compra_pct", "taxa_venda_pct",
                                        "desvio_padrao", "pct_pu_par")),
    (no_par([NO_PAR_ROW]), ("pct_pu_par",)),
])
def test_reduced_upsert_guards_omitted_fields_across_layouts(capture, omits):
    [row] = P.parse_precos(capture)
    row.update(capture_id="10000000-0000-4000-8000-000000000001", observed_at=NOW)
    client = MagicMock()
    client.cursor.return_value.__enter__.return_value.rowcount = 0
    with patch.object(pg_client.psycopg2.extras, "execute_values") as write:
        pg_client.upsert_compact_debenture_prices(client, [row])
    sql = " ".join(write.call_args.args[1].split())
    for col in omits:
        assert f"anbima_debenture_indicative.{col} IS NULL" in sql
        assert f"{col}=EXCLUDED.{col}" not in sql
    assert "receipt.compact_prices" in sql
    assert "anbima_debenture_indicative.observed_at <= EXCLUDED.observed_at" in sql


def test_listed_price_page_with_only_published_dashes_remains_error():
    blank = ["22/12/2026", *(["-"] * 10)]
    result, written, log = run({("TEST11", "precos"): no_par([blank])},
                               codes=None, page_names=("precos",))
    assert isinstance(result, A.ingest_log.PartialIngestError)
    assert log["status"] == "error" and log["rows"] == 0
    [(table, [receipt], _)] = written
    assert table == A.CAPTURE_TABLE and receipt["status"] == "parse_error"


@pytest.mark.parametrize("table", [
    {"headers": [""] * 12, "rows": [[""] * 12] * 5},
    {"headers": HIST_HEADERS, "rows": [[""] * 4] * 5},
    {"headers": RATE_HEADERS, "rows": []},
])
def test_skeleton_is_never_no_data_even_for_manual_capture(table):
    capture = cap("precos", "skeleton", [table])
    result, written, log = run({("TEST11", "precos"): capture}, page_names=("precos",))
    assert isinstance(result, A.ingest_log.PartialIngestError)
    assert log["status"] == "error" and log["rows"] == 0
    [(name, [receipt], _)] = written
    assert name == A.CAPTURE_TABLE and receipt["status"] == "parse_error"
    assert receipt["raw_text"] == "skeleton"


@pytest.mark.parametrize("code", ["ESAM14", "ESCEA3", "ESCEA5"])
def test_loading_skeleton_is_retried_then_uses_real_observation(code):
    import asyncio
    from unittest.mock import AsyncMock
    from src.fetchers.anbima_debenture_fetcher import AnbimaDebentureFetcher
    skeleton = cap("precos", "skeleton", [{"headers": [""] * 12,
                                            "rows": [[""] * 12] * 5}], code=code)
    rendered = cap("precos", "rendered", rates([RATE_ROW]).tables, code=code)
    rendered.observed_at = NOW + timedelta(seconds=12)
    fetcher = AnbimaDebentureFetcher(max_retries=2)
    with patch.object(fetcher, "_fetch_once", new=AsyncMock(side_effect=[skeleton, rendered])) as read, \
         patch("src.fetchers.anbima_debenture_fetcher.asyncio.sleep", new=AsyncMock()):
        got = asyncio.run(fetcher.fetch(code, "precos"))
    assert read.await_count == 2
    assert got is rendered and got.observed_at > skeleton.observed_at
    assert len(P.parse_precos(got)) == 1


def test_exhausted_skeleton_retries_keep_last_raw_evidence():
    import asyncio
    from unittest.mock import AsyncMock
    from src.fetchers.anbima_debenture_fetcher import AnbimaDebentureFetcher
    captures = [cap("precos", f"skeleton {i}", [{"headers": [""], "rows": [[""]]}])
                for i in range(3)]
    fetcher = AnbimaDebentureFetcher(max_retries=2)
    with patch.object(fetcher, "_fetch_once", new=AsyncMock(side_effect=captures)) as read, \
         patch("src.fetchers.anbima_debenture_fetcher.asyncio.sleep", new=AsyncMock()):
        got = asyncio.run(fetcher.fetch("TEST11", "precos"))
    assert read.await_count == 3 and got is captures[-1]
    result, written, log = run({("TEST11", "precos"): got}, codes=None, page_names=("precos",))
    assert isinstance(result, A.ingest_log.PartialIngestError) and log["status"] == "error"
    [(table, [receipt], _)] = written
    assert table == A.CAPTURE_TABLE and receipt["raw_text"] == "skeleton 2"


def test_historical_only_page_does_not_retry_or_invent_prices():
    import asyncio
    from unittest.mock import AsyncMock
    from src.fetchers.anbima_debenture_fetcher import AnbimaDebentureFetcher
    capture = cap("precos", "no indicative quote", [HIST])
    fetcher = AnbimaDebentureFetcher(max_retries=2)
    with patch.object(fetcher, "_fetch_once", new=AsyncMock(return_value=capture)) as read:
        got = asyncio.run(fetcher.fetch("TEST11", "precos"))
    assert read.await_count == 1
    assert P.parse_precos(got) == []


def test_listed_but_explicitly_unpriced_is_retried_and_audited_even_after_a_timeout():
    import asyncio
    from unittest.mock import AsyncMock
    from src.fetchers.anbima_debenture_fetcher import AnbimaDebentureFetcher
    text = "TEST11\nPU Indicativo\nEste ativo não é precificado pela ANBIMA, portanto, ...\nPU Histórico"
    observed = cap("precos", text, [HIST])
    fetcher = AnbimaDebentureFetcher(max_retries=2)
    with patch.object(fetcher, "_fetch_once", new=AsyncMock(side_effect=[
        observed, AnbimaPageError("timeout"), AnbimaPageError("timeout")
    ])) as read, patch("src.fetchers.anbima_debenture_fetcher.asyncio.sleep", new=AsyncMock()):
        got = asyncio.run(fetcher.fetch("TEST11", "precos"))
    assert read.await_count == 3 and got is observed
    result, written, log = run({("TEST11", "precos"): got}, codes=None, page_names=("precos",))
    assert isinstance(result, A.ingest_log.PartialIngestError)
    assert log["status"] == "error" and log["rows"] == 0
    [(table, [receipt], _)] = written
    assert table == A.CAPTURE_TABLE and receipt["status"] == "parse_error"
    assert receipt["payload_sha256"] == observed.sha256 and receipt["raw_text"] == text
    assert "explicitly says unpriced" in receipt["error"]


def test_unpriced_detail_can_recover_a_later_published_rate():
    import asyncio
    from unittest.mock import AsyncMock
    from src.fetchers.anbima_debenture_fetcher import AnbimaDebentureFetcher
    text = "TEST11\nPU Indicativo\nEste ativo não é precificado pela ANBIMA, portanto, ..."
    observed = cap("precos", text, [HIST])
    published = rates([RATE_ROW])
    fetcher = AnbimaDebentureFetcher(max_retries=2)
    with patch.object(fetcher, "_fetch_once", new=AsyncMock(side_effect=[observed, published])), \
            patch("src.fetchers.anbima_debenture_fetcher.asyncio.sleep", new=AsyncMock()):
        got = asyncio.run(fetcher.fetch("TEST11", "precos"))
    assert got is published
    assert P.parse_precos(got)[0]["pu_indicativo_brl"] is not None

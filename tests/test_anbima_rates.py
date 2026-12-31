"""The dated ANBIMA publication may resolve a CRI/CRA price contradiction (#1532)."""

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.fetchers import anbima_debenture_fetcher as F
from src.parsers import anbima_cri_cra as C
from src.parsers.anbima_listing import Listed
from src.pipeline import anbima_debenture_pipeline as A

NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
CODE = "25X1234567"
PRICE = "R$ 1.234,56780001"
COLUMNS = ("Data de Referência|Risco de Crédito|Emissor|Série|Emissão|Código|Vencimento|"
           "Índice / Correção|Taxa Compra|Taxa Venda|Taxa Indicativa|Desvio Padrão|"
           "PU|% PU Par / % VNE|Duration|Referência NTNB|% Reune")
DENIAL = CODE + "\nEste ativo não é precificado pela ANBIMA"
DAYS = [28, 24, 23, 22, 21]


def document(days=DAYS):
    def row(tag, values):
        return "<tr>" + "".join(f"<{tag}>{s}</{tag}>" for s in values.split("|")) + "</tr>"

    def quote(day):
        price = "1234,56780001" if day == 28 else "1010,231"
        return row("td", f"{day:02d}/12/2026|Empresa|Emissor|2ª|127ª|{CODE}|13/10/2033|IPCA|"
                         f"|8,004|8,033|0,1|{price}|93,39|1510,04|15/05/2035|5%")

    data = "".join(quote(day) for day in days)
    return ('<table><tr><td>announcement</td></tr></table><table class="custom-anbi-ui-table">'
            f'<thead>{row("th", COLUMNS)}</thead><tbody>{data}</tbody></table>')


def rates(text):
    return F.PageCapture(CODE, "precos", "https://example.invalid/rates", NOW, text)


def test_published_rates_are_keyed_by_code_and_date():
    other = document([28]).split("<tbody>")[1].split("</tbody>")[0]
    other = other.replace(CODE, "OTHER12345").replace("1234,56780001", "9,00")
    table = document().replace("</tbody>", other + "</tbody>")
    rows = C.parse_published_rates(rates(table), PRICE)
    assert [r["data_referencia"] for r in rows] == [date(2026, 12, d) for d in DAYS]
    assert rows[0] == dict(codigo=CODE, data_referencia=date(2026, 12, 28), taxa_compra_pct=None,
                           taxa_venda_pct=Decimal("8.004"), taxa_indicativa_pct=Decimal("8.033"),
                           desvio_padrao=Decimal("0.1"), pu_indicativo_brl=Decimal("1234.56780001"),
                           pct_pu_par=Decimal("93.39"), duration_du=Decimal("1510.04"),
                           referencia_ntnb=date(2035, 5, 15), pct_reune=Decimal("5"))
    assert rows[1]["pu_indicativo_brl"] == Decimal("1010.231")


@pytest.mark.parametrize("bad", [
    document().replace(CODE, "OTHER12345"), document().replace(CODE, "OTHER12345", 1),
    document().replace("1234,56780001", "1234,56780002"),
    document().replace("1234,56780001", ""), document().replace("1234,56780001", "1234.56780001"),
    document().replace("1234,56780001", "NaN"), document().replace("Taxa Compra", "Taxa Venda"),
    document().replace("Taxa Compra", "Taxa"),
    document().replace("<td>5%</td>", ""), document().replace("28/12", "31/12"),
    document().replace("28/12", "31/11"), document([28, 24, 23, 22, 22]),
    document([11, 10, 9, 8, 7]).replace("1010,231", "1234,56780001"),
    document() + document(), "<html>Service unavailable</html>",
    document().replace("21/12/2026", "21/12/2025"), document().replace("8,004", "8.004"),
])
def test_damaged_stale_or_contradictory_publication_fails(bad):
    with pytest.raises(C.AnbimaParseError):
        C.parse_published_rates(rates(bad), PRICE)


@pytest.mark.parametrize("pu", ["", "-", "1234.56780001", "R$ 1.234,56780002", "NaN"])
def test_bad_or_different_listing_cannot_supply_the_pu(pu):
    with pytest.raises(C.AnbimaParseError):
        C.parse_published_rates(rates(document()), pu)


def run_scan(publication, *, denial=DENIAL, codes=None, asset="cri_cra", tables=None):
    fake = MagicMock()
    fake.__aenter__.return_value = fake
    fake.list_codes = AsyncMock(return_value=[Listed(CODE, True, PRICE)])
    fake.fetch = AsyncMock(return_value=F.PageCapture(CODE, "precos", "detail", NOW, denial, tables or []))
    fake.fetch_cri_cra_rates = AsyncMock(side_effect=[publication])
    writes = []

    def save(conn, table, data, *args, **kwargs):
        writes.append((table, data))
        return len(data)

    with patch.object(A, "upsert_rows", side_effect=save), patch.object(A.ingest_log, "start"), \
            patch.object(A.ingest_log, "finish") as finish:
        ing = A.AnbimaDebentureIngestor(conn=MagicMock(), fetcher_factory=lambda: fake, asset=asset)
        try:
            count = asyncio.run(ing.ingest(codes, ["precos"]))
        except A.ingest_log.PartialIngestError as exc:
            count = exc.rows
    return count, fake, writes, finish.call_args.kwargs


def test_conflict_uses_the_actual_evidence_url_time_and_digest_before_writing_prices():
    pub = rates(document())
    pub.observed_at = NOW.replace(minute=10)
    n, fake, writes, log = run_scan(pub)
    assert n == 5 and log["status"] == "ok"
    fake.fetch_cri_cra_rates.assert_awaited_once_with(CODE)
    (table, [receipt]), (dest, values) = writes
    assert table == "anbima_cri_cra_capture" and dest == "anbima_cri_cra_indicative"
    assert receipt["source_url"] == pub.url and receipt["payload_sha256"] == pub.sha256
    assert receipt["observed_at"] == pub.observed_at and receipt["status"] == "parsed"
    assert receipt["rows_parsed"] == len(values) == 5
    assert all(x["capture_id"] == receipt["capture_id"] and x["observed_at"] == pub.observed_at
               for x in values)


@pytest.mark.parametrize("pub", [rates(""), rates(document().replace(CODE, "OTHER12345")),
                                 F.AnbimaPageError("HTTP 503")])
def test_no_agreement_preserves_the_original_failure(pub):
    n, _, writes, log = run_scan(pub)
    assert n == 0 and log["status"] == "error"
    [(_, [receipt])] = writes
    assert receipt["raw_text"] == DENIAL and receipt["source_url"] == "detail"
    assert receipt["status"] == "parse_error" and "unpriced" in receipt["error"]


@pytest.mark.parametrize("kwargs", [{"asset": "debentures"}, {"codes": [CODE]}, {"denial": "loading"}])
def test_only_a_listed_cri_cra_with_explicit_denial_can_use_the_publication(kwargs):
    n, fake, _, log = run_scan(rates(document()), **kwargs)
    assert n == 0 and log["status"] == "error"
    fake.fetch_cri_cra_rates.assert_not_called()


def test_published_detail_uses_the_normal_path_even_if_a_card_differs():
    detail = {"headers": list(C.RATES), "rows": [
        ["28/12/2026", "-", "8,0459", "8,5394", "-", "1510,04", "93,39", "1000,12", "-", "-"],
    ]}
    n, fake, writes, log = run_scan(rates(document()), denial="detail", tables=[detail])
    assert n == 1 and log["status"] == "ok"
    fake.fetch_cri_cra_rates.assert_not_called()
    assert writes[0][1][0]["source_url"] == "detail"
    assert writes[1][1][0]["pu_indicativo_brl"] == Decimal("1000.12")


async def test_concurrent_conflicts_share_one_publication_with_a_bounded_retry():
    client = AsyncMock()
    req = httpx.Request("GET", F.CRI_CRA_RATES_URL)
    client.get.side_effect = [httpx.Response(503, request=req), httpx.Response(200, text=document(), request=req)]
    fetcher = F.AnbimaDebentureFetcher(max_retries=1)
    with patch.object(httpx, "AsyncClient") as factory, patch("asyncio.sleep", new=AsyncMock()):
        factory.return_value.__aenter__.return_value = client
        a, b = await asyncio.gather(fetcher.fetch_cri_cra_rates(CODE), fetcher.fetch_cri_cra_rates("ANOTHER"))
    assert client.get.await_count == 2
    assert (a.codigo, b.codigo) == (CODE, "ANOTHER")
    assert a.url == b.url == F.CRI_CRA_RATES_URL
    assert a.text == b.text == document() and a.observed_at == b.observed_at


@pytest.mark.parametrize("failure, attempts", [
    (404, 1), (500, 2), (httpx.ReadTimeout("timeout"), 2), (httpx.DecodingError("truncated"), 2),
])
async def test_publication_unavailable_never_becomes_no_data(failure, attempts):
    client = AsyncMock()
    if isinstance(failure, int):
        client.get.return_value = httpx.Response(failure, request=httpx.Request("GET", F.CRI_CRA_RATES_URL))
    else:
        client.get.side_effect = failure
    fetcher = F.AnbimaDebentureFetcher(max_retries=1)
    with patch.object(httpx, "AsyncClient") as factory, patch("asyncio.sleep", new=AsyncMock()):
        factory.return_value.__aenter__.return_value = client
        with pytest.raises(F.AnbimaPageError):
            await fetcher.fetch_cri_cra_rates(CODE)
    assert client.get.await_count == attempts

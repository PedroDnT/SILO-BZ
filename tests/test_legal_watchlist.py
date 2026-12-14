"""Offline contracts for exact judicial discovery and the private adapter."""

import json
from datetime import date

import httpx
import pytest

from src.fetchers.datajud import DataJudClient, DataJudError
from src.fetchers.rj.djen import DjenClient, DjenError
from src.parsers.legal import process_court, process_number
from src.pipeline.ingest_djen_watchlist import collect, notice_row

DAY = date(2026, 11, 30)
CNPJ = "10406511000161"


def _process(origin: str = "826") -> str:
    sequence = "1000001"
    tail = f"2026{origin}0001"
    check = 98 - int(sequence + tail + "00") % 97
    return f"{sequence}{check:02}{tail}"


def _raw(text: str = "<p>CNPJ 10.406.511/0001-61</p>") -> dict:
    return {
        "numero_processo": _process(),
        "siglaTribunal": "TJSP",
        "data_disponibilizacao": DAY.isoformat(),
        "hash": "testCommunication",
        "codigoClasse": "12134",
        "nomeClasse": "Tutela Cautelar Antecedente",
        "texto": text,
        "destinatarios": [{"nome": "Synthetic Person"}],
    }


@pytest.mark.parametrize(
    ("origin", "court"),
    [("826", "TJSP"), ("819", "TJRJ"), ("813", "TJMG"), ("403", "TRF3"), ("502", "TRT2")],
)
def test_routes_the_five_number_origins(origin, court):
    source = _process(origin)
    formatted = f"{source[:7]}-{source[7:9]}.{source[9:13]}.{source[13]}.{source[14:16]}.{source[16:]}"
    assert process_number(formatted) == source
    assert process_court(source) == court
    with pytest.raises(ValueError, match="check digits"):
        process_number(source[:-1] + "2")


def test_notice_preserves_the_printed_cnpj_and_metadata_but_drops_party_body():
    row = notice_row(_raw(), "TJSP", DAY, cnpj=CNPJ, process=None)
    assert row["matched_cnpj"] == CNPJ
    assert row["class_code"] == 12134
    assert row["source_url"].endswith("/testCommunication/certidao")
    assert "texto" not in row["raw"]
    assert "destinatarios" not in row["raw"]
    assert "defendant" not in row


def test_no_partial_identifier_or_unsupported_class_can_create_match():
    assert notice_row(_raw(f"<p>9{CNPJ}0</p>"), "TJSP", DAY, cnpj=CNPJ, process=None) is None
    unrelated = dict(_raw(), codigoClasse="156")
    assert notice_row(unrelated, "TJSP", DAY, cnpj=CNPJ, process=None) is None
    assert notice_row(_raw(), "TJSP", DAY, cnpj=None, process=_process("819")) is None
    with pytest.raises(ValueError, match="notice metadata"):
        notice_row(dict(_raw(), hash=""), "TJSP", DAY, cnpj=CNPJ, process=None)


def test_djen_exact_process_filter_uses_existing_relay_contract():
    def answer(request):
        assert request.url.params["numeroProcesso"] == _process()
        assert request.url.params["siglaTribunal"] == "TJSP"
        assert "texto" not in request.url.params
        assert request.headers["x-relay-token"] == "test"
        return httpx.Response(200, json={"count": 1, "items": [_raw()]})

    client = DjenClient(
        proxy="", relay_url="https://relay.example", relay_token="test",
        transport=httpx.MockTransport(answer), sleep=lambda _: None,
    )
    try:
        assert client.raw_day("TJSP", DAY, process=_process()) == [_raw()]
    finally:
        client.close()


@pytest.mark.parametrize("conflicting", [False, True])
def test_djen_deduplicates_two_search_forms_and_refuses_conflicting_rows(conflicting):
    def answer(request):
        query = request.url.params
        notices = []
        if query["siglaTribunal"] == "TJSP":
            raw = _raw()
            if conflicting and query["texto"] == CNPJ:
                raw["nomeClasse"] = "Changed source title"
            notices.append(raw)
        return httpx.Response(200, json={"count": len(notices), "items": notices})

    client = DjenClient(proxy="", relay_url="", relay_token="",
                        transport=httpx.MockTransport(answer), sleep=lambda _: None)
    try:
        if conflicting:
            with pytest.raises(DjenError, match="conflicting metadata"):
                collect(client, DAY, DAY, [CNPJ], [])
        else:
            rows, invalid = collect(client, DAY, DAY, [CNPJ], [])
            assert len(rows) == 1
            assert invalid == 0
    finally:
        client.close()


def _datajud_payload() -> dict:
    return {
        "timed_out": False,
        "_shards": {"failed": 0},
        "hits": {
            "total": {"value": 1, "relation": "eq"},
            "hits": [{
                "_id": "testCourtRecord",
                "_source": {
                    "numeroProcesso": _process(),
                    "tribunal": "TJSP",
                    "classe": {"codigo": 12134, "nome": "Tutela Cautelar Antecedente"},
                    "dataAjuizamento": "20261130000000",
                    "assuntos": [],
                    "orgaoJulgador": {"codigo": 101, "nome": "Test court"},
                    "movimentos": [{"codigo": 848, "nome": "Trânsito em julgado",
                                    "dataHora": "2026-11-30T12:00:00Z"}],
                },
            }],
        },
    }


def test_datajud_requires_authorization_and_rejects_a_partial_shard_result():
    with pytest.raises(DataJudError, match="authorization"):
        DataJudClient("test", research_authorized=False)
    response = _datajud_payload()
    response["hits"]["total"]["value"] = 2
    client = DataJudClient(
        "test", research_authorized=True,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=response)),
    )
    try:
        with pytest.raises(DataJudError, match="partial"):
            client.process(_process())
    finally:
        client.close()


def test_datajud_routes_exact_lookup_and_preserves_source_ids():
    def answer(request):
        assert request.url.host == "api-publica.datajud.cnj.jus.br"
        assert request.url.path == "/api_publica_tjsp/_search"
        assert request.headers["Authorization"] == "APIKey test"
        body = json.loads(request.content)
        assert body["query"] == {"match": {"numeroProcesso": _process()}}
        assert "partes" not in body["_source"]
        return httpx.Response(200, json=_datajud_payload())

    client = DataJudClient("test", research_authorized=True, transport=httpx.MockTransport(answer))
    try:
        rows, invalid = client.process(_process())
    finally:
        client.close()
    assert invalid == 0
    assert rows[0]["datajud_id"] == "testCourtRecord"
    assert rows[0]["filed_at"] == "2026-11-30"
    assert rows[0]["movements"][0]["codigo"] == 848

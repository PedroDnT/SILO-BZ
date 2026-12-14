import json
from unittest.mock import AsyncMock

import pytest

from src.fetchers.fnet_fetcher import FnetFetcher
from src.pipeline import filing_certificate_sources as sources

ISIN = "BRRBRACIR168"
CODE = "25L3104624"
CATALOG = {"results": [{"text": f"Certificate {ISIN}", "id": 456}], "more": False}


def fixture_graph(tmp_path, status="matched"):
    target = "certificate:02773542000122:ABC"
    cert = {"kind": "certificate", "certificate": "ABC", "issuer_cnpj": "02773542000122"}
    key = "cetip:" + CODE
    graph = {
        "format": "filing-source-graph/1", "nodes": {key: {"registry_status": status}, target: cert},
        "edges": [{"from": key, "relation": "identified_in_registry", "to": target,
                   "evidence": {**cert, "isin": ISIN, "cetip": CODE}}],
    }
    return sources.store_content(tmp_path, json.dumps(graph).encode(), ".json")


def test_reject_mutated_and_unmatched_graphs(tmp_path):
    path = fixture_graph(tmp_path, "ambiguous")
    with pytest.raises(ValueError, match="matched"):
        sources.graph_certificate(path, CODE)
    with path.open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError, match="SHA"):
        sources.graph_certificate(path, CODE)


@pytest.mark.parametrize("raw,status", [
    ({"results": [{"id": 1, "text": "x" + ISIN}], "more": False}, "catalog_not_found"),
    ({"results": [], "more": True}, "catalog_incomplete"),
    ({"results": CATALOG["results"] * 2, "more": False}, "catalog_ambiguous"),
])
def test_catalog_abstains(raw, status):
    assert sources.catalog_status(raw, ISIN) == (status, None)


@pytest.mark.asyncio
async def test_discover_and_archive_only_registered_bodies(tmp_path, monkeypatch):
    graph = fixture_graph(tmp_path)
    mock = FnetFetcher(min_interval=0)
    catalog = AsyncMock(return_value=CATALOG)
    monkeypatch.setattr(sources, "fetch_catalog", catalog)
    raw = {"id": 123, "dataEntrega": "22/09/2026 15:49", "versao": 1, "tipoDocumento": "AGE"}
    search = AsyncMock(return_value=[raw])
    download = AsyncMock(return_value=(b"%PDF-test\n%%EOF", "application/pdf", None))
    monkeypatch.setattr(mock, "search", search)
    monkeypatch.setattr(mock, "download", download)
    path, ok = await sources.discover(graph, CODE, tmp_path, mock, [123])
    info = json.loads(path.read_bytes())
    assert ok and info["status"] == "listed"
    search.assert_awaited_with(certificados=True, tipo_fundo=5, id_fundo=456)
    assert info["catalog_query"]["params"]["term"] == ISIN
    doc, = info["documents"]
    assert doc["raw"] == raw and doc["delivered_at"] == "2026-09-22T15:49:00-03:00"
    assert info["edges"][0]["relation"] == "listed_for_certificate"
    assert (tmp_path / info["capture_manifest"]["path"]).is_file()

    path, ok = await sources.discover(graph, CODE, tmp_path, mock, [124])
    assert not ok and json.loads(path.read_bytes())["missing_ids"] == [124] and download.await_count == 1
    download.return_value = (b"<xml/>", "application/xml", None)
    path, ok = await sources.discover(graph, CODE, tmp_path, mock, [123])
    assert not ok and json.loads(path.read_bytes())["status"] == "capture_incomplete"
    search.return_value = [{**raw, "versao": 0}]
    path, ok = await sources.discover(graph, CODE, tmp_path, mock)
    info = json.loads(path.read_bytes())
    assert not ok and info["edges"] == [] and info["rejected"] == 1
    search.return_value = [{**raw, "idFundo": 789}]
    path, ok = await sources.discover(graph, CODE, tmp_path, mock)
    assert not ok and json.loads(path.read_bytes())["conflicting_ids"] == [123]
    search.return_value = []
    path, ok = await sources.discover(graph, CODE, tmp_path, mock)
    assert ok and json.loads(path.read_bytes())["status"] == "known_empty"
    path, ok = await sources.discover(graph, CODE, tmp_path, mock, [123])
    assert not ok and json.loads(path.read_bytes())["status"] == "capture_ids_outside_register"
    catalog.return_value = {"results": [], "more": False}
    path, ok = await sources.discover(graph, CODE, tmp_path, mock)
    assert not ok and json.loads(path.read_bytes())["status"] == "catalog_not_found"

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.pipeline import filing_source_graph as graph


def batch(tmp_path):
    body = b"original test document"
    (tmp_path / "body.pdf").write_bytes(body)
    entry = {"fnet_id": 42, "status": "captured", "pdf_path": "body.pdf",
             "source_url": "https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=42",
             "sha256": hashlib.sha256(body).hexdigest(), "observed_at": "2026-10-27T01:00:00+00:00",
             "delivered_at": "2026-10-23T18:00:00-03:00", "register": {"cnpj_filters": []}}
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"documents": [entry, {"fnet_id": 43, "status": "download_error"}]}))
    return path.rename(tmp_path / (hashlib.sha256(path.read_bytes()).hexdigest() + ".json"))


def test_graph_only_connects_exact_rows_and_keeps_review_separate(tmp_path, monkeypatch):
    source = batch(tmp_path)
    code = "25L3104624"
    page = {"page": 1, "text_sha256": "page digest", "status": "has_text",
            "mentions": [{"code": code, "kind": "cetip_mention", "quote": code, "line": 2}],
            "review_candidates": [{"quote": "waiver", "line_start": 1, "line_end": 1}]}
    monkeypatch.setattr(graph, "extract_filing_pages", lambda body: {"parser_version": "test", "pages": [page]})
    row = {"issuer_cnpj": "02773542000122", "certificate": "BRRBRACIR168"}
    registry = SimpleNamespace(records_scanned=1, archive_sha256="digest", source_url="archive",
                               lookup=lambda code: {"status": "matched", "evidence": [row]})
    monkeypatch.setattr(graph, "load_cri_registry", lambda path, codes: registry)
    role = {"counterparty_cnpj": row["issuer_cnpj"], "instrument_code": row["certificate"],
            "edge_type": "underlying_debtor", "cnpj": "39493510000183", "archive_sha256": "digest"}
    def filed_parties(path, pairs, *, expected_archive):
        assert expected_archive == ("digest", "archive")
        assert pairs == {(row["issuer_cnpj"], row["certificate"])}
        return [role], 0
    monkeypatch.setattr(graph, "load_party_evidence", filed_parties)
    first = graph.build_graph(source, Path("archive"))
    assert first == graph.build_graph(source, Path("archive"))
    result = graph.lookup(first, code)
    assert result["appearances"][0]["pdf_sha256"] == hashlib.sha256(b"original test document").hexdigest()
    assert result["appearances"][0]["observed_at"] == "2026-10-27T01:00:00+00:00"
    assert result["registry"] == [row]
    assert result["filed_corporate_roles"] == [{
        "from": "certificate:02773542000122:BRRBRACIR168", "to": "cnpj:39493510000183",
        "relation": "underlying_debtor", "evidence": role,
    }]
    assert [x["relation"] for x in result["appearances"]] == ["cetip_mention"]
    assert len(first["review"]) == 1
    assert set(first["review"][0]) == {"page_id", "evidence"}
    assert all(e["from"] in first["nodes"] and e["to"] in first["nodes"] for e in first["edges"])
    assert [r["status"] for r in first["coverage"]] == ["processed", "download_error"]


def test_exact_establishments_and_unknown_links_survive_without_implied_roles(tmp_path, monkeypatch):
    capture = json.loads(batch(tmp_path).read_text())
    entry = capture["documents"][0]
    # Two branches of one corporate root share the same display label.
    funds = ["00000000000191", "00000000000272"]
    entry["register"] = {"cnpj_filters": funds, "raw": {"descricaoFundo": "Shared label"}}
    code = "22B0338247"
    page = {"page": 4, "text_sha256": "digest", "status": "has_text", "review_candidates": [],
            "mentions": [{"code": code, "kind": "cetip_mention", "quote": code, "line": 7}]}
    monkeypatch.setattr(graph, "extract_filing_pages", lambda body: {"parser_version": "fixture", "pages": [page]})
    registry = SimpleNamespace(records_scanned=2, archive_sha256="digest", source_url="archive",
                               lookup=lambda code: {"status": "unresolved"})
    monkeypatch.setattr(graph, "load_cri_registry", lambda path, codes: registry)
    monkeypatch.setattr(graph, "load_party_evidence", lambda path, pairs, **kw: ([], 0))

    def read():
        manifest = graph.store_content(tmp_path, json.dumps(capture).encode(), ".json")
        return graph.build_graph(manifest, Path("archive"))

    for _ in range(2):
        built = read()
        assert {e["to"] for e in built["edges"] if e["relation"] == "returned_for_fund_filter"} == {
            "cnpj:" + fund for fund in funds}
        assert sorted(r["status"] for r in built["coverage"]) == ["download_error", "processed"]
        result = graph.lookup(built, code)
        assert not result["filed_corporate_roles"] and not result["registry"]
        assert result["identifier"]["registry_status"] == "unresolved"
        assert [a["page"] for a in result["appearances"]] == [4]
        capture["documents"].reverse()
        funds.reverse()

    built["edges"] = [e for e in built["edges"] if e["relation"] != "has_page"]
    with pytest.raises(ValueError, match="filing"):
        graph.lookup(built, code)
    funds.append("12.ABC.345/01DE-35")
    with pytest.raises(ValueError, match="invalid fund filter"):
        read()
    entry["pdf_path"] = "missing.pdf"
    assert [r["status"] for r in read()["coverage"]] == ["parse_failed", "download_error"]


@pytest.mark.parametrize("field,value", [("sha256", "wrong"), ("pdf_path", "../outside.pdf"),
                                         ("source_url", "https://example.org"),
                                         ("delivered_at", "2026-10-23T18:00:00")])
def test_rejects_changed_bytes_path_and_unbound_metadata(tmp_path, field, value):
    entry = json.loads(batch(tmp_path).read_text())["documents"][0]
    entry[field] = value
    with pytest.raises(ValueError):
        graph.read_filing(entry, tmp_path)


def test_rejects_metadata_modified_after_capture(tmp_path):
    manifest = batch(tmp_path)
    capture = json.loads(manifest.read_bytes())
    capture["documents"][0]["delivered_at"] = "1999-01-01T12:00:00-03:00"
    manifest.write_text(json.dumps(capture))
    with pytest.raises(ValueError, match="content address mismatch"):
        graph.build_graph(manifest, Path("unused"))


def test_lookup_cli_rejects_tampered_graph(tmp_path, monkeypatch):
    original = graph.store_content(tmp_path, b'{"format":"filing-source-graph/1"}', ".json")
    original.write_bytes(b'{"nodes":{},"edges":[]}')
    monkeypatch.setattr("sys.argv", ["graph", "lookup", "--graph", str(original), "--code", "25L3104624"])
    with pytest.raises(ValueError, match="SHA-256"):
        graph.main()


def test_graph_output_obeys_reader_byte_limit(tmp_path, monkeypatch):
    value = {"quote": "ação"}
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    monkeypatch.setattr(graph, "MAX_GRAPH_BYTES", len(encoded))
    assert graph.read_graph_bytes(graph.store_content(tmp_path, graph.encode_graph(value), ".json")) == encoded
    monkeypatch.setattr(graph, "MAX_GRAPH_BYTES", len(encoded) - 1)
    with pytest.raises(ValueError, match="graph exceeds size limit"):
        graph.encode_graph(value)

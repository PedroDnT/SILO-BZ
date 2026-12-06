import pytest

from src.parsers import benchmark_holdings as reader


def w(x, y, t, width=None):
    return reader.W(x, y, x + (width or len(t) * 4), y + 8, t, "pdf")


def table():
    return reader.PageWords(
        400,
        500,
        [
            w(0, 10, "Ativo"),
            w(80, 10, "Código"),
            w(108, 10, "IF"),
            w(160, 10, "Valor"),
            w(220, 10, "%"),
            w(228, 10, "PL"),
            w(290, 10, "Indexador"),
            w(355, 10, "Taxa"),
            w(0, 25, "CRA Alfa"),
            w(78, 25, "CRA024008C2"),
            w(155, 25, "12,4"),
            w(220, 25, "6,9%"),
            w(290, 25, "CDI"),
            w(355, 25, "16,0%"),
            w(0, 40, "Empresa-B"),
            w(158, 40, "3,4"),
            w(220, 40, "2,7%"),
            w(355, 40, "8%"),
            w(0, 55, "TOTAL"),
            w(220, 55, "9,6%"),
            w(0, 70, "Future"),
            w(220, 70, "20%"),
        ],
    )


def test_native_cell_geometry_and_independent_name_review():
    hits, review = reader.read_geometry(table(), 17)
    assert [(r["identifier"], r["name"], r["nav_pct"]) for r in hits] == [
        ("CRA024008C2", "CRA Alfa", "6.9"),
        (None, "Empresa-B", "2.7"),
    ]
    assert review[0]["reason"] == "no filed identifier"
    assert hits[0]["evidence"]["header_bbox"] == [220, 10, 236, 18]
    assert hits[0]["evidence"]["weight_bbox"] == [220, 25, 236, 33]
    assert all(r["page"] == 17 for r in hits)


def test_ambiguous_missing_dislocated_or_divergent_denominator():
    t = table()
    t.words.append(w(244, 25, "4,0%"))
    assert [r["name"] for r in reader.read_geometry(t, 1)[0]] == ["Empresa-B"]
    for word in t.words:
        if word.t == "PL":
            word.t = "CRI"
    assert reader.read_geometry(t, 1) == ([], [])


def test_routing_and_seeded_audit_are_reproducible(tmp_path, monkeypatch):
    digest = "ab" * 32
    pages = [
        {"page": i, "route": "skipped", "baseline": [], "holdings": [], "review": []}
        for i in range(1, 81)
    ]
    monkeypatch.setattr(
        reader, "manifest_docs", lambda file: [{"id": 1, "sha256": digest}]
    )
    monkeypatch.setattr(reader, "native", lambda doc, cache: (pages, False))
    monkeypatch.setattr(reader, "extractor_version", lambda: "test")
    path = tmp_path / "batch"
    path.write_text("[]")
    out = tmp_path / "results"
    previous = None
    for _ in range(2):
        reader.benchmark(path, out, tmp_path / "cache", seed=3)
        seen = (out / "skipped-audit.json").read_text()
        assert len(reader.json.loads(seen)) == 4
        if previous is not None:
            assert seen == previous
        previous = seen


def test_ocr_requires_detected_table_and_unique_weight_cell():
    source = table().words
    result = {
        "overall_ocr_res": {
            "rec_texts": [w.t for w in source],
            "rec_boxes": [[w.x0, w.y0, w.x1, w.y1] for w in source],
            "rec_scores": [0.99] * len(source),
        },
        "layout_det_res": {
            "boxes": [{"label": "table", "coordinate": [0, 0, 400, 80]}]
        },
        "table_res_list": [{"cell_box_list": [[215, 20, 250, 35], [215, 36, 250, 50]]}],
    }
    rows, tables, cells = reader._model_holdings(result, 200, 250, 400, 500, 1)
    assert (len(rows), tables, cells) == (2, 1, 2)
    assert rows[0]["evidence"]["weight_bbox"] == [110, 12.5, 118, 16.5]
    result["table_res_list"] = []
    assert not reader._model_holdings(result, 200, 250, 400, 500, 1)[0]


def test_cache_checks_pdf_identity(tmp_path):
    p = tmp_path / "doc.pdf"
    p.write_bytes(b"old")
    with pytest.raises(ValueError, match="hash mismatch"):
        reader.native({"path": str(p), "sha256": "wrong"}, tmp_path / "cache")


def test_full_arm_keeps_skipped_page_discoveries_in_the_audit(tmp_path, monkeypatch):
    from scripts import benchmark_filing_ocr_routes as full

    digest = "ac" * 32
    doc = {"id": 1, "sha256": digest}
    manifest = tmp_path / "manifest.json"
    manifest.write_text("[]")
    seed = 81
    corpus = [
        {"page": 1, "route": "sparse", "holdings": [], "review": []},
        {
            "page": 2,
            "route": "skipped",
            "skipped_audit": True,
            "holdings": [],
            "review": [],
        },
        {"page": 3, "route": "skipped", "holdings": [], "review": []},
    ]

    def native(_path, out, _cache, **kwargs):
        reader._dump(out / "page-evidence.json", {"1": corpus})
        reader._jsonl(out / "routed.jsonl", [{"id": 1, "holdings": []}])
        return {"failed": {}}

    def ocr(selected, *args):
        for _, _, p in selected:
            p["ocr"] = {"status": "processed", "seconds": 1}
            p["holdings"] = [
                {
                    "page": p["page"],
                    "identifier": None,
                    "name": "Asset",
                    "nav_pct": "2.3",
                    "quote": "Asset 2,3%",
                }
            ]

    monkeypatch.setattr(full, "benchmark", native)
    monkeypatch.setattr(full, "manifest_docs", lambda path: [doc])
    monkeypatch.setattr(full, "run_ocr", ocr)
    out = tmp_path / "full"
    summary = full.run(manifest, out, tmp_path, "python", False, seed)
    assert summary["selected_by_route"] == {"skipped": 1, "sparse": 1}
    assert summary["audit_rows"] == summary["selective_rows"] == 1
    assert (
        reader.json.loads((out / "routed.jsonl").read_text())["holdings"][0]["page"]
        == 1
    )

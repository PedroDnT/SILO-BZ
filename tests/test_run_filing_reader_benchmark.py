import json
from argparse import Namespace
from pathlib import Path

import pytest

from src.pipeline import run_filing_reader_benchmark as bench


def test_numbered_agenda_is_literal_across_page_breaks():
    pages = {1: "3. ORDEM DO DIA\n(i) Liberar reserva\nse houver caixa", 2: "suficiente.\n(ii) Adiar o prazo\n",
             3: "4. DELIBERAÇÕES\n(i) aprovado\n(ii) adiado\n5. ENCERRAMENTO\n"}
    items = bench.motions(pages)
    assert len(items) == 2
    first = items[0]["fields"]["motion"]
    assert [s["page"] for s in first] == [1, 2]
    assert first[1]["quote"] == "suficiente."
    assert all(s["quote"] in pages[s["page"]] for item in items for s in item["fields"]["motion"])


def test_report_audit_is_deterministic_and_disjoint():
    pages = {i: ("Carteira" if i == 2 else "Apêndice") for i in range(1, 16)}
    source, skipped = bench.report_route(pages, 3, [8])
    assert source == [1, 2, 3, 7, 8, 9]
    assert len(skipped) == 1 and not set(source) & set(skipped)
    assert bench.report_route(dict(reversed(list(pages.items()))), 3, [8]) == (source, skipped)


def test_offline_freezes_without_credentials_or_reference_files(tmp_path, monkeypatch):
    rows = [{"id": fid, "type": kind, "path": str(tmp_path / f"{fid}.pdf"), "sha256": bench.hashed(str(fid)),
             "group": kind, "source_url": f"url/{fid}", "delivered_at": "2026-11-24T12:00:00-03:00"}
            for fid, kind in [(1, "report"), (2, "assembly")]]
    for row in rows:
        Path(row["path"]).write_bytes(str(row["id"]).encode())
    corpus = tmp_path / "source.json"
    corpus.write_text(json.dumps(rows))
    semantic = tmp_path / "routes.json"
    semantic.write_text(json.dumps({"model_revision": "abc", "documents": {rows[0]["sha256"]: [2]}}))
    monkeypatch.setattr(bench, "native", lambda path: {1: "a", 2: "b"})
    monkeypatch.setattr(bench.budget, "MeteredOpenAI", lambda *args: pytest.fail("offline used provider"))
    args = Namespace(output=tmp_path / "output", phase="holdout", corpus=corpus, arms="astra_vision,astra_text",
                     per_type=1, offline=True, semantic_routes=semantic)
    bench.run(args)
    plan = json.loads((args.output / "holdout/plan.json").read_bytes())
    assert plan["semantic_config"] == {"model_revision": "abc"}
    assert [r["route"]["semantic_pages"] for r in plan["documents"]] == [[], [2]]
    semantic.write_text(json.dumps({"model_revision": "abc", "documents": {}}))
    with pytest.raises(ValueError, match="missing report"):
        bench.run(args)


def test_budget_preflight_uses_exact_requests_and_blocks_unpriced_post(monkeypatch):
    class Meter:
        def _cached(self, key):
            return None

        def _bound(self, path, payload):
            assert path == "/v1/responses" and payload["model"] == "gpt-6.2-astra"
            return 421

    def call(arm, row, inputs, post):
        post("/v1/responses", {"model": "gpt-6.2-astra", "input": row["type"]})

    monkeypatch.setattr(bench, "infer", call)
    meter = Meter()
    bounds, errors = bench.preflight([{"id": 3, "type": "report"}], {3: ({}, {}, [], {})}, ["astra_text"], meter)
    assert not errors and list(bounds.values()) == [421]
    with pytest.raises(bench.budget.BudgetExceeded):
        bench.PricedPost(meter, bounds)("/v1/responses", {"model": "gpt-6.2-astra", "input": "new"})


def test_forecast_requires_metered_calibration_for_each_applicable_stratum():
    row = {"type": "report", "route": {"text_bytes": 500}}
    with pytest.raises(ValueError, match="missing successful metered"):
        bench.forecast([], [row], ["astra_text"])
    assert bench.forecast([{"arm": "astra_text", "type": "report", "exposure": 250, "metered_success": True,
                            "metered_usd": 1}], [row], ["astra_text"]) == 4


def test_preflight_refusal_preserves_attempt_and_retries_in_one_shared_ledger(tmp_path, monkeypatch):
    import sqlite3

    import httpx

    ledger = tmp_path / "one-ledger"
    records = []
    for fid, kind in [(1, "report"), (2, "assembly")]:
        pdf = tmp_path / f"{fid}.pdf"
        pdf.write_text(str(fid))
        records.append({"id": fid, "type": kind, "path": str(pdf), "sha256": bench.hashed(str(fid)),
                        "group": kind, "source_url": f"u{fid}", "delivered_at": "2026-11-23"})
    corpus = tmp_path / "source.json"
    corpus.write_text(json.dumps(records))
    args = Namespace(output=tmp_path / "run", phase="calibration", corpus=corpus, ledger_dir=ledger, arms="astra_text",
                     per_type=1, offline=False, semantic_routes=None)
    monkeypatch.setattr(bench, "native", lambda path: {1: str(path)})
    calls = []
    refused = True

    def respond(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/input_tokens"):
            # One item prices successfully before the other fails authentication.
            code = 401 if refused and "report" in request.content.decode() else 200
            return httpx.Response(code, json={"input_tokens": 12})
        return httpx.Response(200, json={"usage": {"input_tokens": 12, "output_tokens": 1, "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0}}})

    actual_meter = bench.budget.MeteredOpenAI
    with httpx.Client(base_url="https://api.openai.com", transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(bench.budget, "MeteredOpenAI", lambda d, p: actual_meter(d, p, client))

        def invoke(arm, row, inputs, post):
            post(bench.budget.RESPONSES, {
                "model": "gpt-6.2-astra", "input": row["type"], "max_output_tokens": 30,
            })
            return {"status": "ok", "pages": [1], "holdings": [], "resolutions": [], "rejected": []}

        monkeypatch.setattr(bench, "infer", invoke)
        with pytest.raises(bench.budget.BenchmarkUnavailable, match="no inference submitted"):
            bench.run(args)
        phase = args.output / "calibration"
        initial = json.loads((phase / "budget-preflight.json").read_bytes())
        assert "401" in initial["unavailable"]["astra_text/1"]
        assert not initial["all_constructed_requests_priced"] and calls.count("/v1/responses") == 0
        assert len(list((phase / "preflight-attempts").glob("*.json"))) == 1

        refused = False
        bench.run(args)
        bench.run(args)
        assert calls.count("/v1/responses") == 2
        assert len(list((phase / "preflight-attempts").glob("*.json"))) == 3
        assert (phase / "preflight-attempts" / (initial["attempt_sha256"] + ".json")).exists()
        record_path = phase / "receipts.json"
        good = json.loads(record_path.read_bytes())
        assert all(r["incremental_budget_usd"] == 0 and r["metered_success"] for r in good["rows"])
        plan = json.loads((phase / "plan.json").read_bytes())
        hold = actual_meter(ledger, "holdout", client)
        assert bench.evidenced_calibration(phase, plan, ledger, hold) == good["rows"]
        bad_receipts = [
            {**good, "rows": good["rows"][:1]}, {**good, "rows": [good["rows"][0]] * 2},
            {**good, "ledger_directory": "different-directory"}, {**good, "plan_sha256": "0" * 64},
            {**good, "rows": [{**good["rows"][0], "status": "partial"}, good["rows"][1]]},
            {**good, "rows": [{**good["rows"][0], "request_keys": ["0" * 64]}, good["rows"][1]]},
            {**good, "rows": [{**good["rows"][0], "request_keys": good["rows"][1]["request_keys"]}, good["rows"][1]]},
        ]
        for invalid in bad_receipts:
            record_path.write_text(json.dumps(invalid))
            with pytest.raises(ValueError):
                bench.evidenced_calibration(phase, plan, ledger, hold)
        hold.close()
        with sqlite3.connect(ledger / "openai.sqlite3") as db:
            assert db.execute("SELECT count(*) FROM calls WHERE state='ok'").fetchone()[0] == 2
        args.ledger_dir = tmp_path / "different-ledger"
        with pytest.raises(ValueError, match="Existing freeze differs"):
            bench.run(args)


def test_ocr_only_supplements_blank_pages_and_never_promotes_citations(tmp_path, monkeypatch):
    doc = {"id": 10, "type": "assembly", "sha256": bench.hashed("PDF"), "path": "document.pdf"}
    monkeypatch.setattr(bench, "native", lambda path: {1: "Native original.", 2: "\n", 3: ""})
    for name in ("image", "tsv"):
        (tmp_path / name).write_text(name)
    text = "DELIBERAÇÕES\n(i) Prorrogar prazo"
    item = {"status": "text", "text": text, "text_sha256": bench.hashed(text), "pdf_sha256": doc["sha256"], "page": 2}
    for name in ("image", "tsv"):
        item.update({f"{name}_path": name, f"{name}_sha256": bench.hashed(name)})
    snapshot = {"documents": {doc["sha256"]: {"2": item}}, "root": tmp_path, "sha256": bench.hashed("snapshot")}
    native, supplied, anchors, info = bench.route(doc, prose=snapshot)
    assert native == {1: "Native original.", 2: "\n", 3: ""}
    assert supplied == {1: "Native original.", 2: text, 3: ""}
    assert info["blank_pages"] == [2, 3] and info["page_hashes"][2] == bench.hashed("\n")
    assert len(anchors) == 1 and info["prose_ocr_pages"][2]["image_sha256"] == bench.hashed("image")

    cite = {"page": 2, "quote": "Prorrogar prazo", "grounding": "exact_text"}
    native_cite = {"page": 1, "quote": "Native", "grounding": "exact_text"}
    raw = {"status": "ok", "holdings": [], "resolutions": [{"fields": {"motion": [cite], "decision": [native_cite]}}]}
    assert bench.mark_ocr_citations(raw, info) == [2]
    assert raw["status"] == "partial" and cite["grounding"] == "ocr_unverified"
    assert cite["ocr_snapshot_sha256"] == snapshot["sha256"] and cite["reader_grounding"] == "exact_text"
    assert native_cite["grounding"] == "exact_text" and "ocr_snapshot_sha256" not in native_cite

    snapshot["documents"][doc["sha256"]] = {"1": {**item, "page": 1}}
    with pytest.raises(ValueError, match="only supplement a blank native"):
        bench.route(doc, prose=snapshot)
    snapshot["documents"][doc["sha256"]] = {"2": {**item, "text": "altered"}}
    with pytest.raises(ValueError, match="text digest"):
        bench.route(doc, prose=snapshot)
    snapshot["documents"][doc["sha256"]] = {"2": item}
    (tmp_path / "tsv").write_text("altered")
    with pytest.raises(ValueError, match="artifact digest"):
        bench.route(doc, prose=snapshot)


def test_single_document_stratum_is_deterministic_and_frozen(tmp_path, monkeypatch):
    rows = {"id": 0, "sha256": "", "path": "", "type": "report"}
    docs = {i: {**rows, "id": i, "type": "assembly" if i < 4 else "report"} for i in range(1, 7)}
    monkeypatch.setattr(bench, "check_corpus", lambda path: docs)
    mixed = bench.selected(None, 2)
    assert bench.selected(None, 2, "assembly") == [r for r in mixed if r["type"] == "assembly"]
    assert len(bench.selected(None, 0, "report")) == 3

    source = tmp_path / "source.json"
    source.write_text("[]")
    monkeypatch.setattr(bench, "native", lambda _: {1: "example"})
    args = Namespace(output=tmp_path / "run", phase="calibration", corpus=source, arms="astra_text",
                     per_type=2, offline=True, semantic_routes=None, document_type="assembly")
    bench.run(args)
    plan = json.loads((args.output / "calibration/plan.json").read_bytes())
    assert plan["document_type"] == "assembly"
    assert {r["type"] for r in plan["documents"]} == {"assembly"}
    args.phase, args.document_type, args.offline = "holdout", "report", False
    class NoCalls:
        def close(self):
            pass

    monkeypatch.setattr(bench.budget, "MeteredOpenAI", lambda *_: NoCalls())
    with pytest.raises(ValueError, match="stratum"):
        bench.run(args)


def test_visual_cost_diagnostic_checks_output_witness_and_original_provider_citations(tmp_path):
    route = {"total_pages": 2, "prose_ocr_pages": {}}
    image_cite = {"page": 2, "quote": "CRI X", "grounding": "image_unverified", "context": "CRI X"}
    pred = {"id": 15, "sha256": "a" * 64, "status": "partial", "decisions": [], "rejected": [],
            "holdings": [{"fields": {"name": [image_cite]}}]}
    witness = bench.visual_review_receipt(pred, route, [1, 2])
    assert witness["review_fields"] == {"image_unverified": 1, "ocr_unverified": 0}
    assert pred["status"] == "partial" and image_cite["grounding"] == "image_unverified"
    assert bench.visual_review_receipt({**pred, "rejected": [{"location": "cell"}]}, route, [1, 2]) is None
    assert bench.visual_review_receipt(pred, route, [1]) is None
    assert bench.visual_review_receipt({**pred, "holdings": []}, route, [1, 2]) is None
    assert bench.visual_review_receipt({**pred, "status": "failed"}, route, [1, 2]) is None
    invalid = {**pred, "holdings": [{"fields": {"name": [{**image_cite, "grounding": "unrelated_failure"}]}}]}
    assert bench.visual_review_receipt(invalid, route, [1, 2]) is None
    invalid["holdings"][0]["fields"]["name"][0]["grounding"] = "ocr_unverified"
    assert bench.visual_review_receipt(invalid, route, [1, 2]) is None

    doc = {"sha256": pred["sha256"], "route": route}
    raw = {"resolutions": [], "holdings": [{"fields": {"name": [{"page": 2, "quote": "CRI X"}]}}]}
    provider = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(raw)}]}]}
    rec = {"id": 15, "visual_review_calibration": witness}
    (tmp_path / "astra_vision.jsonl").write_text(json.dumps(pred) + "\n")
    bench.verify_visual_review(tmp_path, rec, doc, json.dumps(provider))
    with pytest.raises(TypeError, match="missing visual-review cost receipt"):
        bench.verify_visual_review(tmp_path, {"id": 15}, doc, json.dumps(provider))
    with pytest.raises(ValueError, match="incomplete"):
        bench.verify_visual_review(tmp_path, rec, doc, json.dumps({**provider, "status": "incomplete"}))
    raw["holdings"][0]["fields"]["name"][0]["quote"] = "different row"
    provider["output"][0]["content"][0]["text"] = json.dumps(raw)
    with pytest.raises(ValueError, match="citations differ"):
        bench.verify_visual_review(tmp_path, rec, doc, json.dumps(provider))
    (tmp_path / "astra_vision.jsonl").write_text(json.dumps(invalid) + "\n")
    with pytest.raises(ValueError, match="does not qualify"):
        bench.verify_visual_review(tmp_path, rec, doc, json.dumps(provider))

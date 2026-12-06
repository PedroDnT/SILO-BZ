import json

import pytest

from src.pipeline import benchmark_model_readers as readers


def response(obj):
    return {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(obj, ensure_ascii=False)}
    ]}]}


def test_astra_groups_cross_page_spans_and_keeps_image_claim_unverified():
    pages = {3: "Solicitação única.", 4: "Não houve quórum.", 5: ""}
    calls = []

    def post(path, body):
        calls.append((path, body))
        return response({
            "resolutions": [{"motion_id": "a", "outcome": "unclear", "fields": {
                "motion": [{"page": 3, "quote": "Solicitação única"}],
                "decision": [{"page": 4, "quote": "Não houve quórum"}],
            }}],
            "holdings": [{"fields": {"name": [{"page": 5, "quote": "Fundo Alfa"}]}}],
        })

    result = readers.read_astra(pages, post, images={5: "data:image/png;base64,AAAA"}, mixed=True)
    assert result["status"] == "partial"
    decision = result["resolutions"][0]["fields"]["decision"][0]
    assert decision == {"page": 4, "quote": "Não houve quórum", "grounding": "exact_text", "start": 0, "end": 16}
    assert result["holdings"][0]["fields"]["name"][0]["grounding"] == "image_unverified"
    assert calls[0][0] == "/v1/responses"
    assert calls[0][1]["model"] == "gpt-6.2-astra"
    assert calls[0][1]["text"]["format"]["strict"] is True


def test_unanchored_or_ambiguous_citations_are_recorded():
    out = readers.read_astra({1: "item X ou item X"}, lambda *_: response({
        "resolutions": [{"motion_id": "m", "outcome": "approved", "fields": {
            "motion": [{"page": 1, "quote": "item X", "context": "ou item X"}],
            "decision": [{"page": 1, "quote": "item X"}],
        }}],
    }))
    assert out["status"] == "partial" and not out["resolutions"]
    assert len(out["rejected"]) == 2


def test_decisions_uses_each_anchor_and_marks_refusal_without_a_prediction():
    calls = []
    pages = {1: "Prorrogar prazo. Encerrar emissão."}
    motions = [{"motion_id": str(i), "fields": {"motion": [{"page": 1, "quote": quote}]}}
               for i, quote in enumerate(("Prorrogar prazo", "Encerrar emissão"))]

    def post(path, body):
        calls.append((path, body))
        assert path == "/v1/decisions"
        assert body["questions"][0]["name"] == "disposition"
        choices = {c["value"] for c in body["questions"][0]["choices"]}
        assert {"deferred", "proposed", "unclear"} <= choices
        answer = {"type": "choice", "choice": "unclear"} if len(calls) == 1 else {"type": "refusal"}
        return {"answers": [{"name": "disposition", **answer}]}

    out = readers.read_decisions(pages, motions, post)
    assert len(calls) == 2 and calls[0] != calls[1]
    assert out["status"] == "partial" and len(out["resolutions"]) == 1
    assert out["resolutions"][0]["outcome_basis"] == "classification_only"


def test_incomplete_responses_keep_explicit_status():
    result = readers.read_astra({1: "Pedido."}, lambda *_: {"status": "incomplete", "output": []})
    assert result["status"] == "partial" and result["rejected"] and result["resolutions"] == []


def test_real_langextract_engine_uses_injected_provider_and_groups_across_pages():
    pytest.importorskip("langextract")
    calls = []

    def post(path, body):
        calls.append((path, body))
        assert "Votação adiada" in body["input"]  # Portuguese example
        return response({"extractions": [
            {"motion": "Autorizar resgate", "motion_attributes": {"motion_id": "1"}},
            {"decision": "Rejeitada por unanimidade", "decision_attributes": {"motion_id": "1", "outcome": "rejected"}},
        ]})

    out = readers.read_langextract({2: "Autorizar resgate.", 6: "Rejeitada por unanimidade."}, post)
    assert len(calls) == 1 and calls[0][0] == "/v1/responses"
    assert calls[0][1]["model"] == "gpt-6-luna"
    assert out["status"] == "ok" and out["resolutions"][0]["outcome"] == "rejected"
    assert out["resolutions"][0]["fields"]["motion"][0]["page"] == 2
    assert out["resolutions"][0]["fields"]["decision"][0]["page"] == 6


def test_langextract_bad_provider_output_is_distinct_from_empty_document():
    pytest.importorskip("langextract")
    pages = {1: "Sem deliberação."}
    assert readers.read_langextract(pages, lambda *_: response({"extractions": []}))["status"] == "ok"
    bad = readers.read_langextract(pages, lambda *_: response({"extractions": [{}]}))
    assert bad["status"] == "partial" and bad["rejected"]


def test_transport_budget_errors_propagate_without_model_retry():
    pytest.importorskip("langextract")
    calls = []

    def refuse(path, payload):
        calls.append(path)
        raise RuntimeError("budget exhausted")

    with pytest.raises(RuntimeError, match="budget exhausted"):
        readers.read_langextract({1: "Pedido."}, refuse)
    assert calls == ["/v1/responses"]


@pytest.mark.parametrize("vision", [False, True])
def test_approved_non_declaration_is_separate_from_legal_effect_and_due_date(vision):
    pages = {1: "Dispensar vencimento. Os titulares aprovaram a não declaração do vencimento.",
             2: "Repor a reserva até 21/12/2026."}
    fields = {
        "motion": [{"page": 1, "quote": "Dispensar vencimento"}],
        "decision": [{"page": 1, "quote": "Os titulares aprovaram"}],
        "legal_effect": [{"page": 1, "quote": "a não declaração do vencimento"}],
        "obligation": [{"page": 2, "quote": "Repor a reserva"}],
        "due_date": [{"page": 2, "quote": "21/12/2026"}],
    }

    def post(path, body):
        offered = body["text"]["format"]["schema"]["properties"]["resolutions"]["items"]["properties"]["outcome"]["enum"]
        assert set(offered) == {"approved", "rejected", "proposed", "deferred", "unclear"}
        return response({"resolutions": [{"motion_id": "1", "fields": fields, "outcome": "approved"}]})

    result = readers.read_astra(pages, post, images={1: "data:image/png;base64,AAAA"} if vision else None)
    assert result["status"] == "ok"
    vote, = result["resolutions"]
    assert vote["outcome"] == "approved" and vote["fields"]["legal_effect"][0]["page"] == 1
    assert vote["fields"]["due_date"][0]["page"] == 2


def test_decisions_classifies_vote_retaining_supplied_legal_effect():
    fields = {"motion": [{"page": 1, "quote": "Dispensar vencimento"}],
              "legal_effect": [{"page": 1, "quote": "não declaração do vencimento"}]}

    def post(path, body):
        assert {c["value"] for c in body["questions"][0]["choices"]} == set(readers.OUTCOMES)
        assert "waived" not in readers.OUTCOMES and "declared" not in readers.OUTCOMES
        return {"answers": [{"type": "choice", "name": "disposition", "choice": "approved"}]}

    result = readers.read_decisions({1: "Dispensar vencimento. Aprovaram a não declaração do vencimento."},
                                    [{"motion_id": "1", "fields": fields}], post)
    vote, = result["resolutions"]
    assert vote["outcome"] == "approved" and vote["fields"]["legal_effect"][0]["grounding"] == "exact_text"


def test_langextract_preserves_approved_disposition_and_literal_legal_effect():
    pytest.importorskip("langextract")

    def post(path, body):
        return response({"extractions": [
            {"motion": "Afastar vencimento", "motion_attributes": {"motion_id": "1"}},
            {"decision": "Aprovada", "decision_attributes": {"motion_id": "1", "outcome": "approved"}},
            {"legal_effect": "não será antecipado", "legal_effect_attributes": {"motion_id": "1"}},
        ]})

    result = readers.read_langextract({1: "Afastar vencimento. Aprovada. O vencimento não será antecipado."}, post)
    vote, = result["resolutions"]
    assert result["status"] == "ok" and vote["outcome"] == "approved"
    assert vote["fields"]["legal_effect"][0]["quote"] == "não será antecipado"

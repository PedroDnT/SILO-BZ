import hashlib
import json

import pytest

from src.pipeline.filing_event_proposals import validate_proposals

# Exact pdftotext -layout extract, FNET 1358111 p. 5 lines 49–52.
QUOTE = (
    "         Obras em reta final. Supreme Garden, BIT Barueri e Gafisa Sorocaba somam 20,5% do PL. No\n"
    "Gafisa Sorocaba, a AGT de 22/09 afastou o vencimento antecipado por cross-default de operação de\n"
    "terceiro e levou o Fundo de Reserva para o Fundo de Obra, com recomposição até 21/12/2026. O habite-\n"
    "se da operação segue previsto para o final de outubro de 2026. No mês seguinte, esperamos visualizar"
)


def span(text, quote=QUOTE):
    start = quote.index(text)
    return {"start": start, "end": start + len(text), "text": text}


def inputs(quote=QUOTE):
    doc = "fnet:1358111:test"
    page = doc + ":p5"
    graph = {
        "format": "filing-source-graph/1",
        "nodes": {
            doc: {
                "fnet_id": 1358111,
                "source_url": "https://example.invalid/test",
                "sha256": "test",
                "delivered_at": None,
                "register": {"raw": {"tipoDocumento": "Relatório Gerencial"}},
            },
            page: {"page": 5},
        },
        "edges": [{"relation": "has_page", "from": doc, "to": page}],
        "review": [
            {
                "page_id": page,
                "evidence": {"line_start": 49, "line_end": 52, "quote": quote},
            }
        ],
    }
    data = json.dumps(graph).encode()
    item = {
        "page_id": page,
        "line_start": 49,
        "line_end": 52,
        "outcome": "acceleration_waived",
        "decision_text": span("afastou o vencimento antecipado", quote),
        "subject": span("Gafisa Sorocaba", quote),
        "decision_date": span("22/09", quote),
    }
    return data, {"graph_sha256": hashlib.sha256(data).hexdigest(), "proposals": [item]}


def test_dated_proposals_are_review_only_deduplicated_and_anchored():
    data, batch = inputs()
    item = batch["proposals"][0]
    reserve = {
        **item,
        "outcome": "reserve_replenishment_due",
        "decision_text": span("recomposição até 21/12/2026"),
        "due_date": span("21/12/2026"),
    }
    batch["proposals"] += [reserve, dict(reversed(item.items()))]
    result = validate_proposals(data, batch)
    assert not result["rejected"]
    assert len(result["needs_review"]) == 2
    for record in result["needs_review"]:
        assert record["citation"]["filed_type"] == "Relatório Gerencial"
        assert record["citation"]["quote"] == QUOTE
        assert record["proposal"]["decision_date"]["text"] == "22/09"
        assert "instrument_code" not in record["proposal"]
    batch["proposals"].reverse()
    assert validate_proposals(data, batch) == result


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"line_end": 53}, "no review passage"),
        (
            {"decision_text": {"start": 1, "end": 9, "text": "declarou"}},
            "cited characters",
        ),
        ({"subject": {"start": 0, "end": True, "text": " "}}, "cited characters"),
        (
            {"instrument_code": {"start": 0, "end": 10, "text": "25L3104624"}},
            "cited characters",
        ),
        ({"approved": True}, "unsupported proposal fields"),
        ({"outcome": "paid"}, "unsupported event outcome"),
        ({"outcome": "reserve_replenishment_due"}, "requires a literal due_date"),
    ],
)
def test_untrusted_input_rejected_with_reason(changes, reason):
    data, batch = inputs()
    batch["proposals"][0].update(changes)
    output = validate_proposals(data, batch)
    assert not output["needs_review"]
    assert reason in output["rejected"][0]["reason"]


@pytest.mark.parametrize("issue", ["orphan", "missing_filing", "missing_page", "two_parents",
                                   "other_edition", "other_page", "conflicting_quote"])
def test_bad_provenance_is_rejected_in_either_order(issue):
    data, batch = inputs()
    graph = json.loads(data)
    edge = graph["edges"][0]
    parent, page = edge["from"], edge["to"]
    if issue == "orphan":
        graph["edges"] = []
    elif issue == "missing_filing":
        del graph["nodes"][parent]
    elif issue == "missing_page":
        del graph["nodes"][page]
    elif issue == "other_page":
        graph["nodes"][page]["page"] = 6
    elif issue == "other_edition":
        graph["nodes"][parent]["fnet_id"] += 1
    elif issue == "two_parents":
        other = "fnet:42:other"
        graph["nodes"][other] = {**graph["nodes"][parent], "fnet_id": 42, "sha256": "other"}
        graph["edges"].append({**edge, "from": other})
    else:
        passage = graph["review"][0]
        evidence = {**passage["evidence"], "quote": QUOTE + " disputed"}
        graph["review"].append({**passage, "evidence": evidence})
    for _ in range(2):
        data = json.dumps(graph).encode()
        result = validate_proposals(data, {**batch, "graph_sha256": hashlib.sha256(data).hexdigest()})
        assert result["needs_review"] == []
        assert len(result["rejected"]) == 1 and result["rejected"][0]["reason"]
        graph["edges"].reverse()
        graph["review"].reverse()


def test_graph_identity_is_exact_even_for_same_json():
    data, batch = inputs()
    with pytest.raises(ValueError, match="graph SHA-256"):
        validate_proposals(data + b" ", batch)


@pytest.mark.parametrize(
    ("suffix", "accept"), [(" 25L3104624.", True), (" X25L3104624Y", False)]
)
def test_instrument_mention_in_passage_is_still_only_a_proposal(suffix, accept):
    quote = QUOTE + suffix
    data, batch = inputs(quote)
    batch["proposals"][0]["instrument_code"] = span("25L3104624", quote)
    output = validate_proposals(data, batch)
    assert bool(output["needs_review"]) is accept
    assert bool(output["rejected"]) is not accept


def test_a_literal_anchor_cannot_establish_semantic_polarity():
    data, batch = inputs()
    batch["proposals"][0]["outcome"] = "acceleration_declared"
    output = validate_proposals(data, batch)
    assert output["needs_review"][0]["review_reason"]
    assert set(output) == {"format", "graph_sha256", "needs_review", "rejected"}

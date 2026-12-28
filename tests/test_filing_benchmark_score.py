import hashlib
import json

import pytest

from src.pipeline.filing_benchmark_score import doc_interval, read_records, score

SHA = "c" * 64


def row(page=1, **kwargs):
    return {"page": page, "identifier": "22B0338247", "name": "CRI ABC",
            "nav_pct": "2.00", "quote": "exposição de 2,00%", **kwargs}


def record(holdings, *, fid=1, status="complete", sha=SHA, **kwargs):
    return {"id": fid, "sha256": sha, "status": status, "holdings": holdings, "decisions": [], **kwargs}


def test_strict_physical_page_nav_source_id_and_duplicate_accounting():
    expected = {1: record([row(), row(2, identifier=None, name="  João  S.A. ", nav_pct=None)])}
    got = {1: record([
        row(nav_pct="2,0", name="abbreviated"), row(nav_pct="2"), row(2, identifier=None, name="JOÃO S.A.", nav_pct=None),
        row(1, identifier=None, name="JOÃO S.A.", nav_pct=None),
    ])}
    result = score(expected, got, {}, ["holdings"], {1: ["exposição de 2,00%", "other row"]})["tasks"]["holdings"]
    assert (result["tp"], result["fp"], result["fn"]) == (2, 2, 0)
    assert result["full_positive_documents"] == 0
    assert result["predicted_citation_checks"] == {"found_in_native_page": 3, "not_found_in_native_page": 1}
    assert result["strata"]["cri_labeled_recall"]["tp"] == 1
    assert result["strata"]["strict_including_display_name"]["tp"] == 2


def test_missing_skipped_and_partial_reference_denominators():
    expected = {1: record([row(), row(2)]), 2: record([row()], fid=2, status="partial"),
                3: record([], fid=3)}
    got = {1: record([row()], status="partial"), 2: record([row()], fid=2)}
    result = score(expected, got, {}, ["holdings"])["tasks"]["holdings"]
    assert result["reference_complete_documents"] == 2
    assert result["reference_zero_claim_documents"] == 1
    assert result["correct_empty_documents"] == 0
    assert result["partial_reference_labeled_claims_recovered"] == 1
    assert (result["fn"], result["positive_documents"], result["full_positive_documents"]) == (1, 1, 0)
    assert result["recall"] == .5
    assert doc_interval(0, 0) is None


@pytest.mark.parametrize("prediction", [
    row(nav_pct="0.02"), row(nav_pct="200"), row(page=2), row(identifier="22B0338248"),
])
def test_scale_physical_page_and_exact_identifier_are_independent_of_display_name(prediction):
    expected = {1: record([row()])}
    got = {1: record([prediction])}
    result = score(expected, got, {}, ["holdings"], {1: [row()["quote"]]})["tasks"]["holdings"]
    assert (result["tp"], result["fp"], result["fn"]) == (0, 1, 1)
    assert result["full_positive_documents"] == 0 and result["positive_documents"] == 1


def test_wrong_event_polarity_and_wrong_series_are_distinct():
    events = [
        {"page": 3, "subject": "waiver", "outcome": "approved", "identifier": "22B0338247", "quote": "aprovado"},
        {"page": 3, "subject": "prazo", "outcome": "rejected", "quote": "rejeitado"},
    ]
    expected = {1: record([], decisions=events)}
    got = {1: record([], decisions=[{**events[0], "identifier": "ALTERNATE"}, {**events[1], "outcome": "approved"}])}
    result = score(expected, got, {}, ["decisions"])["tasks"]["decisions"]
    assert (result["tp"], result["fp"], result["fn"]) == (1, 1, 1)
    assert result["strata"]["explicit_series_recall"] == {"tp": 0, "fn": 1, "recall": 0, "reference": 1}


def test_only_matching_document_population_and_bodies_can_be_scored(tmp_path):
    with pytest.raises(ValueError, match="SHA-256"):
        score({1: record([])}, {1: record([], sha="b" * 64)}, {}, ["holdings"])
    with pytest.raises(ValueError, match="every selected"):
        score({1: record([])}, {}, {1: {"sha256": SHA}, 2: {"sha256": SHA}}, ["holdings"])
    path = tmp_path / "dupes.jsonl"
    line = json.dumps(record([], sha=hashlib.sha256(b"a").hexdigest())) + "\n"
    path.write_text(line * 2)
    with pytest.raises(ValueError, match="duplicate"):
        read_records(path)


def test_same_clause_with_rephrased_subject_uses_unique_native_source_and_exact_disposition():
    from src.pipeline.filing_benchmark_score import clause_matches

    first = "a recomposição do fundo de reserva em vinte dias"
    second = "a averbação do contrato no registro de imóveis competente"
    common = "os titulares decidiram pela aprovação de todas as matérias"
    gold = [
        {"subject": "reposição", "outcome": "approved", "quote": f"{first} {common}", "page": 1, "identifier": "A"},
        {"subject": "averbação", "outcome": "approved", "quote": f"{second} {common}", "page": 1},
    ]
    predictions = [
        {"subject": "reserva", "outcome": "approved", "quote": first, "page": 1, "instrument_code": "A"},
        {"subject": "genérico", "outcome": "approved", "quote": common, "page": 1},
        {"subject": "registro", "outcome": "rejected", "quote": second, "page": 1},
        {"subject": "repetição", "outcome": "approved", "quote": first, "page": 1, "instrument_code": "A"},
    ]
    result = clause_matches(gold, predictions, [f"{first} {common} {second} {common}"])
    assert result["reference_with_unique_native_clause"] == 2
    assert result["matched_unique_clause_and_outcome"] == 1
    assert result["matched_unique_clause_outcome_and_series"] == 1
    assert result["predicted"] == 4

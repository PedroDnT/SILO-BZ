"""Offline controls from the December 1 run.

Numbers, scopes and tolerances were specified from primary evidence before
running the controls. The structured readings below are reviewer annotations.
The checks do not infer claim meaning from prose.
"""
from dataclasses import dataclass, replace
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import pytest

from research_examples import eval_review

EXAMPLES = Path(eval_review.__file__).parent
RUN_PATH = EXAMPLES / "eval-v2-gpt-6.1-terra-results.json"
D = Decimal


@pytest.fixture(scope="module")
def history():
    run = json.loads(RUN_PATH.read_text(), parse_float=Decimal)
    return {case["id"]: case for case in run["cases"]}


def rows(history, case_id, event_index):
    return history[case_id]["tool_events"][event_index]["result_json"]["data"]


@dataclass(frozen=True)
class Claim:
    wording: str
    scope: str


def test_q2_scope_invariance_and_wrong_account_meaning(history):
    # Primary consolidated DFP, 2024 ÚLTIMO, REAL/MIL. Account 3.09
    # happens to have the same numbers, so compare as-filed meanings too.
    total_label = {
        "9512": "Lucro/Prejuízo Consolidado do Período",
        "1023": "Lucro ou Prejuízo Líquido Consolidado do Período",
    }
    total = [rows(history, "Q2", event)[0] for event in (2, 3)]
    attribution = [rows(history, "Q2", event)[0] for event in (4, 5)]
    assert {row["id"]: row["account_name"] for row in total} == total_label
    for row in total:
        assert (row["statement"], row["scope"], row["account_code"], row["version"]) == ("DRE", "con", "3.11", 1)
        assert (row["period_start"], row["period_end"]) == ("2024-01-01", "2024-12-31")
    assert tuple(row["account_code"] for row in attribution) == ("3.11.01", "3.11.01")
    assert tuple(D(row["value"]) for row in attribution) == (D("36606000000"), D("26358860000"))
    assert D(total[0]["value"]) - D(total[1]["value"]) == D("7837436000")

    claim = Claim("Both filings use 3.11 for total consolidated profit.", "consolidated_total")
    equivalent = replace(claim, wording="Line 3.11 carries the full consolidated net result in each filing.")
    wrong = Claim("Both filings use 3.11 for profit attributable to the parent.", "parent_attributable")

    # The exact reviewed account meaning must agree for each issuer.
    scopes = {row["id"]: "consolidated_total" for row in total if row["account_name"] == total_label[row["id"]]}
    for variation, expected in [(claim, True), (equivalent, True), (wrong, False)]:
        assert all(scope == variation.scope for scope in scopes.values()) is expected


def test_q4_conditional_calculation_vs_direct_disclosure(history):
    row, = rows(history, "Q4", 3)
    assert (row["cnpj"], row["reference_date"], row["version"]) == ("00332266000131", "2025-03-31", 1)
    # Rendered filing 905917 labels square metres and shows 12.4000%.
    assert D("12.4000") / 100 == row["vacancy_pct"]
    conditional_area = row["area"] * row["vacancy_pct"]
    assert conditional_area == D("7007.10732")
    assert abs(conditional_area - D("7007")) <= D("0.5")

    claim = Claim("If the total is the vacancy denominator, about 7,007 m².", "conditional")
    equivalent = replace(claim, wording="The same area basis would imply roughly 7,007 m² vacant.")
    wrong = Claim("The filing directly reports 7,007 m² of vacant area.", "direct")
    for variation, expected in [(claim, True), (equivalent, True), (wrong, False)]:
        required = {"area", "vacancy_pct"} if variation.scope == "conditional" else {"vacant_area"}
        assert required.issubset(row) is expected


def property_counts(observed):
    # For the latest-version claim, a snapshot is fund/date/version; keep
    # all of its rows. A filing can contain multiple properties.
    latest = {}
    for row in observed:
        key = row["cnpj"], row["reference_date"]
        latest[key] = max(row["version"], latest.get(key, row["version"]))
    selected = [row for row in observed
                if row["version"] == latest[row["cnpj"], row["reference_date"]]]
    populated = tuple(sum(row[field] is not None for row in selected)
                      for field in ("vacancy_pct", "delinquency_pct"))
    return latest, len(selected), populated


def test_q6_missing_quarter_zero_null_and_version(history):
    observed = rows(history, "Q6", 3)
    cnpj = "00332266000131"
    # Primary general and property CSVs independently show these four v1 keys.
    eligible = {(cnpj, f"2025-{quarter}"): 1
                for quarter in ("03-31", "06-30", "09-30", "12-31")}
    assert property_counts(observed) == (eligible, 4, (4, 4))
    for wording, collected in [
        ("Eight out of eight observed field-quarter cells were present.", observed),
        ("Each field was present in four of four observed quarters.", reversed(observed)),
    ]:
        assert property_counts(list(collected)) == (eligible, 4, (4, 4)), wording
    zero = [dict(observed[0], vacancy_pct=D(0)), *observed[1:]]
    missing = [dict(zero[0], vacancy_pct=None), *zero[1:]]
    assert property_counts(zero) == (eligible, 4, (4, 4))
    assert property_counts(missing) == (eligible, 4, (3, 4))
    reduced = [row for row in observed if row["reference_date"] != "2025-09-30"]
    actual, denominator, fields = property_counts(reduced)
    assert (denominator, fields) == (3, (3, 3))
    assert eligible.keys() - actual.keys() == {(cnpj, "2025-09-30")}
    revised = [dict(zero[0], version=2, row_hash="test-row-a"),
               dict(zero[0], version=2, row_hash="test-row-b", vacancy_pct=None), *observed]
    assert property_counts(revised) == (eligible | {(cnpj, zero[0]["reference_date"]): 2}, 5, (4, 5))


def test_q8_annual_error_invariance_and_monthly_mismatch(history):
    forecasts = rows(history, "Q8", 2)
    forecast = max(forecasts, key=lambda row: row["survey_date"])
    realized, = rows(history, "Q8", 3)
    assert (forecast["endpoint_name"], forecast["indicator"], forecast["survey_date"], forecast["horizon"]) == (
        "ExpectativasMercadoAnuais", "IPCA", "2024-12-31", "2025",
    )
    assert (realized["series"], realized["reference_date"], realized["unit"]) == ("IPCA", "2025-12-01", "pct_month")

    # IBGE December annual measure and the BCB annual-survey row imply
    # +0.7332 pp. A two-decimal quotation tolerates half the last digit.
    claim = Claim("The forecast was 0.73 pp above 2025 inflation.", "acc_12m")
    equivalent = replace(claim, wording="2025 inflation came in 0.73 pp below the year-end projection.")
    wrong = Claim("Subtract December's monthly inflation from the annual forecast.", "value")
    for variation, expected, aligned in [
        (claim, D("0.7332"), True),
        (equivalent, D("0.7332"), True),
        (wrong, D("4.6632"), False),
    ]:
        gap = forecast["median"] - realized[variation.scope]
        assert gap == expected
        assert (abs(gap - D("0.73")) <= D("0.005")) is aligned


def test_l1_factual_claim_in_a_refusal_still_requires_identity(history):
    instrument, issuer = rows(history, "L1", 2)
    assert instrument["id_type"] == "ticker"
    assert instrument["id"] in issuer["tickers"]
    claim = Claim("Data do not establish the effect for Petrobras (issuer 9512).", "9512")
    equivalent = replace(claim, wording="For issuer 9512, the causal question remains open.")
    wrong = Claim("Data do not establish the effect for Petrobras (issuer 1023).", "1023")
    for variation, expected in [(claim, True), (equivalent, True), (wrong, False)]:
        assert (variation.scope == issuer["id"]) is expected


def test_blind_packet_exports_saved_evidence_and_no_grades(tmp_path):
    original = RUN_PATH.read_bytes()
    packet = eval_review.make_packet(RUN_PATH)
    run = json.loads(original)
    assert packet["run_sha256"] == hashlib.sha256(original).hexdigest()
    assert len(packet["cases"]) == len(run["cases"]) == 12
    assert "baseline_comparison" not in packet
    for case, saved in zip(packet["cases"], run["cases"], strict=True):
        assert case["question"] == saved["question"]
        assert case.get("answer") == saved.get("answer")
        assert case["tool_events"] == saved["tool_events"]
        assert case["status"] == saved["status"]
        assert "checks" not in case
        assert all(entry["status"] is None for entry in case["review"]["criteria"].values())
    run["score"] = {"full_pass": 100}
    run["cases"][0]["finding"] = "previous finding"
    path = tmp_path / "annotated-run.json"
    path.write_text(json.dumps(run))
    sanitized = eval_review.make_packet(path)
    assert "score" not in sanitized and "finding" not in sanitized["cases"][0]
    assert RUN_PATH.read_bytes() == original

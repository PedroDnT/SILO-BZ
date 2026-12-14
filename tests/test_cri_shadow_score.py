import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from src.pipeline.cri_shadow_score import (
    append_record,
    load_comparisons,
    read_receipts,
    summarize,
)

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)
CODE = "25L3104624"
WATCH = {CODE}
TID = "unit-test"


def stamp(seconds=0):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def proposal(arm, enabled, offset, owner=False):
    candidate = {
        "cetip": CODE,
        "owners": [{"fund_cnpj": "12345678000199"}] if owner else [],
    }
    return {
        "candidates": [candidate] if enabled else [],
        "detected_at": stamp(offset) if enabled else None,
    }


def row(fid, baseline=True, silo=True, offset=0, eligible=True, owner=False):
    return {
        "id": fid,
        "sha256": f"{fid:064x}",
        "eligible_for_trial": eligible,
        "published_at": stamp(-1000),
        "observed_at": stamp(-10),
        "sampled_neither": not (baseline or silo),
        "source_url": f"https://example.org/{fid}",
        "arms": {
            a: proposal(a, flag, offset, owner)
            for a, flag in [("baseline", baseline), ("silo", silo)]
        },
    }


def comparison(path, rows, offset=0, ends=86400):
    c = {
        "trial_id": TID,
        "watchlist_sha256": "3" * 64,
        "rows": rows,
        "day": "2026-12-08",
        "day_docket_complete": True,
        "compared_at": stamp(offset),
        "trial_ends_at": stamp(ends),
    }
    data = json.dumps(c).encode()
    sha = hashlib.sha256(data).hexdigest()
    (path / (sha + ".json")).write_bytes(data)
    return sha


def truth(r, facts=True):
    labels = (
        [
            {
                "cetip": CODE,
                "meeting_date": "2026-12-07",
                "motion": "1(i)",
                "outcome": "approved",
                "page": 1,
                "quote": "decisão",
                "source_url": r["source_url"],
            }
        ]
        if facts
        else []
    )
    return {
        "kind": "source",
        "trial_id": TID,
        "id": r["id"],
        "sha256": r["sha256"],
        "blinded": True,
        "complete": True,
        "notes": "Review of original PDF.",
        "reviewer": "A",
        "reviewer_role": "agent",
        "reviewed_at": stamp(5),
        "facts": labels,
    }


def verdict(r, comparison_hash, truth_hash, timed=False):
    arms = {}
    for arm in ("baseline", "silo"):
        matches = (
            [
                {
                    "fact": 0,
                    "candidate": 0,
                    "reason": "correspondência da pauta e deliberação",
                }
            ]
            if r["arms"][arm]["candidates"]
            else []
        )
        arms[arm] = {
            "matches": matches,
            "owner_checks": [],
            "reviewer": arm,
            "role": "human" if timed else "agent",
            "started_at": stamp(12) if timed else None,
            "finished_at": stamp(14 if arm == "silo" else 25) if timed else None,
        }
    return {
        "kind": "pair",
        "trial_id": TID,
        "comparison_sha256": comparison_hash,
        "truth_sha256": truth_hash,
        "id": r["id"],
        "sha256": r["sha256"],
        "reviewed_at": stamp(30),
        "reviewer": "C",
        "reviewer_role": "agent",
        "arms": arms,
        "timing_task": "decision_only",
    }


def test_repeated_filings_not_counted_as_new_decisions_and_paired_ties(tmp_path):
    r1, r2 = row(1, False, True), row(2, True, True, 10)
    h1 = comparison(tmp_path, [r1])
    h2 = comparison(tmp_path, [r2], 10)
    comps = load_comparisons(tmp_path, TID)
    rev = tmp_path / "reviews"
    for r, h in [(r1, h1), (r2, h2)]:
        source = append_record(rev, comps, TID, truth(r), WATCH)
        assert append_record(rev, comps, TID, truth(r), WATCH) == source
        append_record(rev, comps, TID, verdict(r, h, source.stem, timed=r == r2), WATCH)
    scored, queue = summarize(comps, read_receipts(rev, TID), TID, WATCH)
    assert queue == []
    assert scored["observed_adjudicated_decisions"] == 1
    assert scored["median_baseline_minus_silo_seconds"] == 10
    assert scored["arms"]["silo"]["duplicate_filing_decision_sightings"] == 1
    assert scored["human_verification_time"]["median_baseline_minus_silo_seconds"] == 11


def test_no_data_is_coverage_only(tmp_path):
    comparison(tmp_path, [])
    score, queue = summarize(load_comparisons(tmp_path, TID), {}, TID)
    assert queue == []
    assert (
        score["coverage_by_day"]["2026-12-08"]["eligible_distinct_filing_versions"] == 0
    )
    assert score["coverage_by_day"]["2026-12-08"]["day_docket_complete"]
    assert score["median_baseline_minus_silo_seconds"] is None
    assert (
        score["human_verification_time"]["median_baseline_minus_silo_seconds"] is None
    )
    assert score["arms"]["silo"]["candidate_relevance_fraction_among_reviewed"] is None


def test_neither_audit_and_immutable_revisions(tmp_path):
    r = row(1, False, False)
    comparison(tmp_path, [r, row(2, eligible=False)])
    comps = load_comparisons(tmp_path, TID)
    rev = tmp_path / "reviews"
    review = truth(r)
    h = append_record(rev, comps, TID, review, WATCH)
    review["facts"] = []
    with pytest.raises(ValueError, match="current head"):
        append_record(rev, comps, TID, review, WATCH)
    sc, q = summarize(comps, read_receipts(rev, TID), TID, WATCH)
    assert sc["neither_audit"]["still_missed_by_both"] == 1 and not q
    review["supersedes"] = h.stem
    append_record(rev, comps, TID, review, WATCH)
    sc, _ = summarize(comps, read_receipts(rev, TID), TID, WATCH)
    assert sc["neither_audit"]["still_missed_by_both"] == 0


def test_wrong_owner_unreviewed_candidates_and_uncertain_lead(tmp_path):
    r1, r2 = row(1, False, True), row(2, True, True, 10, owner=True)
    comparison(tmp_path, [r1])
    sha = comparison(tmp_path, [r2], 10)
    comps = load_comparisons(tmp_path, TID)
    rev = tmp_path / "reviews"
    h = append_record(rev, comps, TID, truth(r2), WATCH)
    pair = verdict(r2, sha, h.stem, True)
    pair["arms"]["silo"]["owner_checks"] = [
        {
            "candidate": 0,
            "fund_cnpj": "12345678000199",
            "verdict": "contradicted",
            "source_url": "https://example.org/holdings",
            "page": 2,
            "quote": "posição de outro fundo",
            "as_of": "2026-12-07",
            "evidence_published_at": stamp(-2000),
        }
    ]
    append_record(rev, comps, TID, pair, WATCH)
    sc, q = summarize(comps, read_receipts(rev, TID), TID, WATCH)
    assert sc["arms"]["silo"]["checked_owner_claims"]["contradicted"] == 1
    assert sc["median_baseline_minus_silo_seconds"] is None
    assert sc["human_verification_time"]["median_baseline_minus_silo_seconds"] is None
    assert len(q) == 1 and "arms" not in q[0]


def test_revised_truth_invalidates_pair_and_unwatched_fact_rejected(tmp_path):
    r = row(1)
    sha = comparison(tmp_path, [r])
    comps = load_comparisons(tmp_path, TID)
    rev = tmp_path / "reviews"
    with pytest.raises(ValueError, match="frozen watchlist"):
        append_record(rev, comps, TID, truth(r), set())
    h = append_record(rev, comps, TID, truth(r), WATCH)
    pair = verdict(r, sha, h.stem)
    append_record(rev, comps, TID, pair, WATCH)
    source = truth(r)
    source.update(notes="Verified again", supersedes=h.stem)
    append_record(rev, comps, TID, source, WATCH)
    sc, q = summarize(comps, read_receipts(rev, TID), TID, WATCH)
    assert sc["arms"]["silo"]["verified_unique_decisions"] == 0
    assert q[0]["next"] == "compare_arms"
    bad = deepcopy(pair)
    bad["reviewed_at"] = stamp(60)
    with pytest.raises(ValueError):
        append_record(rev, comps, TID, bad, WATCH)


def test_catchup_cannot_win_or_establish_a_lead(tmp_path):
    r1, r2 = row(1, True, False), row(2, True, True, 10)
    h1 = comparison(tmp_path, [r1], ends=10)
    h2 = comparison(tmp_path, [r2], 10, ends=10)
    comps = load_comparisons(tmp_path, TID)
    rev = tmp_path / "reviews"
    for r, h in [(r1, h1), (r2, h2)]:
        source = append_record(rev, comps, TID, truth(r), WATCH)
        append_record(rev, comps, TID, verdict(r, h, source.stem), WATCH)
    s, q = summarize(comps, read_receipts(rev, TID), TID, WATCH)
    assert not q and s["verified_baseline_only"] == 1
    assert s["arms"]["silo"]["verified_unique_decisions"] == 0
    assert s["arms"]["baseline"]["catch_up_first_detected_filing_instruments"] == 1
    assert s["arms"]["silo"]["catch_up_only_verified_decisions"] == 1
    assert s["arms"]["baseline"]["catch_up_only_verified_decisions"] == 0
    assert s["median_baseline_minus_silo_seconds"] is None


def test_same_scan_verified_tie(tmp_path):
    r = row(1)
    h = comparison(tmp_path, [r])
    comps = load_comparisons(tmp_path, TID)
    rev = tmp_path / "reviews"
    source = append_record(rev, comps, TID, truth(r), WATCH)
    append_record(rev, comps, TID, verdict(r, h, source.stem), WATCH)
    s, _ = summarize(comps, read_receipts(rev, TID), TID, WATCH)
    assert s["ties"] == 1 and s["median_baseline_minus_silo_seconds"] == 0


@pytest.mark.parametrize(
    "control,expected",
    [
        ([CODE], "same_instrument_surfaced_on_adjudicated_filing"),
        ([], "absent_on_adjudicated_filings_with_control"),
        (None, "unknown_control_evidence"),
    ],
)
def test_silo_only_split_by_adjudicated_free_label_control(tmp_path, control, expected):
    r = row(1, False, True)
    if control is not None:
        r["public_label_control"] = {"candidate_cetips": control}
    h = comparison(tmp_path, [r])
    comps = load_comparisons(tmp_path, TID)
    rev = tmp_path / "reviews"
    source = append_record(rev, comps, TID, truth(r), WATCH)
    append_record(rev, comps, TID, verdict(r, h, source.stem), WATCH)
    score, _ = summarize(comps, read_receipts(rev, TID), TID, WATCH)
    assert score["verified_silo_only"] == 1
    split = score["verified_silo_only_vs_public_label_control"]
    assert split[expected] == 1 and sum(split.values()) == 1

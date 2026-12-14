from datetime import date, datetime

import pytest

from src.pipeline.cri_shadow_compare import compare

ISIN = "BRRBRACIR168"
CETIP = "25L3104624"
NOW = "2026-12-08T17:03:00+00:00"
DAY = date(2026, 12, 7)


def watch():
    return {"trial_id": "test-only", "starts_at": "2026-12-06T15:30:00+00:00",
            "ends_at": "2027-01-05T15:30:00+00:00",
            "funds": [{"fund_cnpj": "30982880000100", "fnet_id": 1,
                       "source_url": "https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=1",
                       "reference_date": "2026-10-31", "delivered_at": "2026-11-24T12:00:00-03:00", "pdf_sha256": "b" * 64}],
            "positions": [{"fund_cnpj": "30982880000100", "fnet_id": 1, "cetip": CETIP, "isin": ISIN,
                           "issuer_cnpj": "02773542000122", "certificate": "CERT", "mapping_status": "matched",
                           "page": 2, "line": 9, "nav_pct": "2.1"}]}


def filing(fid=100, *, pages=(), status="no_native_text"):
    return {"id": fid, "pages": list(pages), "status": status, "sha256": "c" * 64,
            "published_at": "2026-12-07T10:00:00-03:00", "observed_at": "2026-12-08T13:00:00+00:00",
            "source_url": f"https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id={fid}",
            "version": 1, "identifier_evidence": [], "certificate_ids": []}


def run(rows, frozen=None, **kwargs):
    return compare(frozen or watch(), rows, DAY, compared=datetime.fromisoformat(NOW),
                   watchlist_sha="f" * 64, observations_sha="0" * 64, **kwargs)


def membership(row):
    observed = "2026-12-08T13:04:00+00:00"
    return {"format": "cri-shadow-membership/1", "day": DAY.isoformat(), "selected_ids": [row["id"]],
            "docket_observed_at": observed, "catalog_frozen_at": observed, "observed_at": observed, "complete": True,
            "controls": {"day_filter": {"observed_at": observed, "passed": True}},
            "links": [{"isin": ISIN, "fnet_id": row["id"], "version": 1, "delivered_at": row["published_at"],
                       "register_receipt_sha256": "1" * 64, "method": "day_filter",
                       "observed_at": observed, "register_observed_at": observed, "catalog_observed_at": observed}]}


def test_identical_keyword_and_code_receipts_and_dated_owner():
    page = f"IF: {CETIP}. Não foi aprovado o waiver. Recomposição até 21 de dezembro de 2026, desde que haja caixa."
    res = run([filing(pages=[page], status="ok")])["rows"][0]
    assert res["comparison"] == "both" and res["eligible_for_trial"]
    a, b = (res["arms"][arm] for arm in ("baseline", "silo"))
    assert a["detected_at"] == b["detected_at"] == NOW
    left, right = a["candidates"][0], b["candidates"][0]
    assert left["event_evidence"] == right["event_evidence"]
    assert right["status"] == "candidate_for_review" and "outcome" not in right
    assert left["owners"] == right["owners"]
    assert right["owners"][0]["reference_date"] == "2026-10-31"
    assert [(q["family"], q["term"]) for q in right["qualifier_evidence"]] == [
        ("deadline", "até 21 de dezembro de 2026"), ("condition", "desde que")]
    for proof in right["identifier_evidence"] + right["event_evidence"] + right["qualifier_evidence"]:
        assert proof["quote"] == page[proof["quote_start"]:proof["quote_end"]]
        assert proof["term"] == page[proof["start"]:proof["end"]]


def test_public_alias_in_pdf_is_available_to_both_arms():
    assert run([filing(pages=[f"{ISIN} waiver"], status="ok")])["rows"][0]["comparison"] == "both"
    assert run([filing(pages=[f"X{ISIN} waiver"], status="ok")])["rows"][0]["comparison"] == "neither"


def test_scanned_register_only_is_review_candidate():
    row = filing(pages=[""])
    raw = "Série 1 " + ISIN
    row.update(category="Assembleia", metadata={"descricaoFundo": raw}, certificate_ids=[ISIN],
               identifier_evidence=[{"scheme": "ISIN", "field": "descricaoFundo", "value": ISIN,
                                     "raw_value": raw, "start": 8, "end": len(raw)}])
    result = run([row])["rows"][0]
    assert result["comparison"] == "silo_only" and not result["native_readable"]
    cand, = result["arms"]["silo"]["candidates"]
    assert cand["event_evidence"][0]["page"] is None
    assert cand["event_evidence"][0]["field"] == "category"
    assert cand["identifier_evidence"][0]["route"] == "fnet_certificate_isin"
    row["identifier_evidence"][0]["start"] -= 1
    with pytest.raises(ValueError, match="register field"):
        run([row])


def test_seeded_neither_includes_failed_and_mixed_deterministically():
    rows = [filing(i, pages=["outros"], status="ok") for i in range(1, 6)]
    rows += [filing(6, pages=["texto", ""], status="ok"), filing(7, status="parse_error")]
    a, b = (run(r, sample_per_stratum=1)["rows"] for r in (rows, rows[::-1]))
    chosen = {r["id"] for r in a if r["sampled_neither"]}
    assert {r["id"] for r in b if r["sampled_neither"]} == chosen
    assert {6, 7} < chosen and len(chosen) == 3
    assert {r["audit_stratum"] for r in a} == {"mixed", "unreadable", "readable"}


def test_out_of_window_and_forward_owner_not_available():
    row = filing(pages=[f"{CETIP} waiver"], status="ok")
    frozen = watch()
    frozen["funds"][0]["delivered_at"] = "2026-12-09T12:00:00-03:00"
    r = run([row], frozen, historical=True)["rows"][0]
    assert not r["eligible_for_trial"] and r["arms"]["silo"]["candidates"][0]["owners"] == []
    row["published_at"] = None
    assert not run([row])["rows"][0]["eligible_for_trial"]


def test_catalog_requires_same_docket_version_and_as_of_time():
    row = filing(pages=["Não foi aprovado o waiver"], status="ok")
    member = membership(row)
    r = run([row], membership=member)["rows"][0]
    assert r["comparison"] == "silo_only"
    assert r["arms"]["silo"]["candidates"][0]["identifier_evidence"][0]["route"] == "exact_catalog_membership"
    row["version"] = 2
    assert run([row], membership=member)["rows"][0]["comparison"] == "neither"
    with pytest.raises(ValueError, match="eligible docket"):
        run([row, filing(101)], membership=member)
    member["observed_at"] = "2027-01-01T00:00:00+00:00"
    with pytest.raises(ValueError, match="after detection"):
        run([row], membership=member)


def test_missing_or_ambiguous_alias_does_not_block_direct_registered_cetip():
    frozen = watch()
    frozen["positions"].append({**frozen["positions"][0], "cetip": "26A0000001"})
    assert run([filing(pages=[ISIN + " waiver"], status="ok")], frozen)["rows"][0]["comparison"] == "neither"
    assert run([filing(pages=[CETIP + " waiver"], status="ok")], frozen)["rows"][0]["comparison"] == "both"

def test_post_cutoff_capture_stays_in_docket_and_is_identified_as_late():
    frozen = watch()
    frozen["ends_at"] = "2026-12-08T00:00:00+00:00"
    result = run([filing(pages=[CETIP + " waiver"], status="ok")], frozen)
    row, = result["rows"]
    assert result["trial_ends_at"] == frozen["ends_at"]
    assert result["comparison_outside_trial"] and row["eligible_for_trial"]
    assert row["arms"]["silo"]["detected_after_trial"] is True
    assert row["arms"]["silo"]["detected_at"] == NOW


def test_supplemental_control_separates_free_label_from_scoped_membership():
    body = filing(100, pages=[f"{CETIP} waiver"], status="ok")
    label = filing(101, pages=[""])
    label.update(title="Assembleia", metadata={"descricaoFundo": ISIN}, certificate_ids=[ISIN],
                 identifier_evidence=[{"value": ISIN, "scheme": "ISIN", "field": "descricaoFundo",
                                       "raw_value": ISIN, "start": 0, "end": len(ISIN)}])
    scoped = filing(102, pages=["waiver"], status="ok")
    mem = membership(scoped)
    mem["selected_ids"] = [100, 101, 102]
    result = run([body, label, scoped], membership=mem)
    a, b, c = result["rows"]
    assert [r["comparison"] for r in (a, b, c)] == ["both", "silo_only", "silo_only"]
    assert a["public_label_control"] == {"candidate_cetips": [CETIP], "silo_extra_also_in_free_label": [],
                                         "silo_extra_requiring_scoped_membership": []}
    assert b["public_label_control"]["silo_extra_also_in_free_label"] == [CETIP]
    assert c["public_label_control"]["candidate_cetips"] == []
    assert c["public_label_control"]["silo_extra_requiring_scoped_membership"] == [CETIP]
    assert result["public_label_control"] == {
        "unit": "filing_version_and_watchlist_cetip", "documents": 3, "documents_with_candidates": 2,
        "candidates": 2, "silo_extra_also_in_free_label": 1, "silo_extra_requiring_scoped_membership": 1,
    }

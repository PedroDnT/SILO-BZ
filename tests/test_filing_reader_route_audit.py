import pytest

from scripts.audit_filing_reader_routes import audit


def test_skipped_audit_and_textless_pages_remain_distinct():
    doc = {
        "id": 1,
        "type": "report",
        "sha256": "a",
        "route": {
            "total_pages": 3,
            "section_pages": [2],
            "skipped_audit_pages": [1],
            "blank_pages": [2],
            "motion_count": 0,
        },
    }
    ref = {
        1: {
            "sha256": "a",
            "holdings": [{"page": 3, "quote": "omitted"}],
            "decisions": [{"page": n, "quote": "decision"} for n in (1, 2)],
        }
    }
    actual = audit({"documents": [doc]}, ref)
    counts = actual["filing_types"]["report"]
    assert (
        counts["holdings_omitted"]
        == counts["decisions_audit"]
        == counts["decisions_on_textless_page"]
        == 1
    )
    assert len(actual["exceptions"]) == 3
    doc["sha256"] = "b"
    with pytest.raises(ValueError, match="digest"):
        audit({"documents": [doc]}, ref)

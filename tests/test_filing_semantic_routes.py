import pytest

from src.pipeline.filing_semantic_routes import select_pages, verify_weights


def test_retrieval_keeps_distinct_physical_pages_and_deterministic_ties():
    scores = [{7: 0.9, 3: 0.8, 2: 0.8}, {7: 0.6, 4: 0.7}]
    assert select_pages(scores, 2) == [2, 4, 7]
    assert select_pages([{}, {}], 2) == []


def test_unpinned_weights_rejected_before_use(tmp_path):
    (tmp_path / "tokenizer.json").write_bytes(b"test")
    with pytest.raises(ValueError, match="checksum"):
        verify_weights(tmp_path)

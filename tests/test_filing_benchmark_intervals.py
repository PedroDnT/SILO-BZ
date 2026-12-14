from src.pipeline.filing_benchmark_score import cluster_intervals


def test_resample_complete_filings_and_count_undefined_precision():
    docs = [{"tp": 3, "fp": 0, "fn": 0}, {"tp": 0, "fp": 0, "fn": 12},
            {"reference_status": "partial"}]
    result = cluster_intervals(docs, draws=500)
    assert result["eligible_filings"] == 2
    assert result["precision"]["percentile95"] == [1, 1]
    assert 0 < result["precision"]["defined_draws"] < 500
    assert result["recall"] == {"defined_draws": 500, "percentile95": [0, 1]}
    assert result == cluster_intervals(docs, draws=500)
    assert cluster_intervals(docs[:1])["precision"]["percentile95"] is None

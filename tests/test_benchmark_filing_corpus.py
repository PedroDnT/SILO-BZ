import json

import pytest

from scripts import benchmark_filing_corpus as bench


def test_selection_is_independent_of_order_and_collapses_related_versions():
    candidates = [
        {"id": issuer * 100 + issue * 10 + version, "group": f"{issuer}-{issue}", "issuer_label": str(issuer)}
        for issuer in range(6) for issue in range(3) for version in (1, 2)
    ]
    winners = bench.choose(candidates)
    assert winners == bench.choose(candidates[::-1])
    assert len({r["group"] for r in winners}) == 12
    assert len({r["issuer_label"] for r in winners[:6]}) == 6
    with pytest.raises(ValueError, match="eligible groups"):
        bench.choose(candidates[:5])


def test_existing_freeze_cannot_be_replaced(tmp_path):
    frozen = bench.frozen_file(tmp_path, "selection.json", {"ids": [5, 7]})
    assert bench.frozen_file(tmp_path, "selection.json", {"ids": [5, 7]}) == frozen
    with pytest.raises(ValueError, match="Existing freeze differs"):
        bench.frozen_file(tmp_path, "selection.json", {"ids": [7, 9]})
    assert json.loads((tmp_path / "selection.json").read_bytes())["ids"] == [5, 7]

"""Public API walkthroughs should run on a clean v2 install."""
import json
from pathlib import Path

import pytest


NOTEBOOKS = Path(__file__).resolve().parents[1] / "notebooks"


@pytest.mark.parametrize("path", [
    *sorted(NOTEBOOKS.glob("0[0-9]_*.ipynb")),
    NOTEBOOKS / "fund_performance" / "01_build_fund_panel.ipynb",
], ids=lambda path: path.stem)
def test_examples_use_the_gateway_and_keep_results_local(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    code = []
    for index, cell in enumerate(document["cells"]):
        if cell["cell_type"] == "code":
            assert cell.get("execution_count") is None and not cell.get("outputs")
            source = "".join(cell["source"])
            compile(source, f"{path.name} cell {index}", "exec")
            code.append(source)
    source = "\n".join(code)
    assert "SiloClient" in source
    for retired in ("/rest/v1", ".view(", ".view_all(", ".iter_view(", "p_after",
                    "allow_legacy", "SILO_ANON_KEY", "sb_publishable_"):
        assert retired not in source

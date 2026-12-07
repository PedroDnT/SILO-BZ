from pathlib import Path

from serve.endpoint_manifest import function_chunks, strip_comments


def test_panel_materializes_close_adjustment_validation():
    contract = Path(__file__).resolve().parents[1] / "src/store/analytical/19_api_contract.sql"
    panel = strip_comments(function_chunks(contract)["api.panel"])

    assert "adj_ok AS MATERIALIZED (" in panel

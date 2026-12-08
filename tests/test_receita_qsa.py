import csv
import io
from datetime import date
from zipfile import ZipFile

import pytest

from src.parsers.receita_qsa import parse_shareholders

SOURCE = "https://arquivos.receitafederal.gov.br/test-fixture.zip"
MONTH = date(2026, 11, 1)


def archive(tmp_path, rows):
    body = io.StringIO()
    csv.writer(body, delimiter=";").writerows(rows)
    path = tmp_path / "qsa.zip"
    with ZipFile(path, "w") as target:
        target.writestr("sample.SOCIOCSV", body.getvalue().encode("latin-1"))
    return path


def filed(company, kind, identity, name="Empresa"):
    return [company, kind, name, identity, "22", "20210101", "", "representante", "nome", "05", "0"]


def test_keeps_direct_corporate_edges_with_exact_identity_and_counts_invalid(tmp_path):
    root = filed("87654321", "1", "00123456")
    full = filed("87654321", "1", "11222333000144")
    path = archive(tmp_path, [
        root, root, full,
        filed("87654321", "1", "00000000000000"),
        filed("87654321", "2", "12345678900"),
        filed("22222222", "1", "00345678"),
    ])
    edges, counts = parse_shareholders(path, MONTH, SOURCE, {"87654321"})
    assert [edge["counterparty_cnpj"] for edge in edges] == [None, "11222333000144"]
    assert [edge["counterparty_root"] for edge in edges] == ["00123456", "11222333"]
    assert all(edge["source_member"] == "sample.SOCIOCSV" and edge["source_date"] == MONTH for edge in edges)
    assert "representante" not in str(edges[0]["raw"])
    assert counts == {"source_rows": 6, "invalid_scoped": 1, "duplicate_rows": 1}
    assert parse_shareholders(path, MONTH, SOURCE, {"87654321"}) == (edges, counts)


def test_counterparty_root_is_in_scope_and_a_ragged_row_fails(tmp_path):
    path = archive(tmp_path, [filed("87654321", "1", "00123456")])
    rows, _ = parse_shareholders(path, MONTH, SOURCE, {"00123456"})
    assert len(rows) == 1
    broken = archive(tmp_path, [["87654321", "1"]])
    with pytest.raises(ValueError, match="eleven fields"):
        parse_shareholders(broken, MONTH, SOURCE, {"00123456"})

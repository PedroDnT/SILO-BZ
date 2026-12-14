from datetime import UTC, datetime, timedelta

import pytest

from src.pipeline import cri_shadow_freeze as freeze


def row(filing_id, reference, delivered, *, version=1, status="AC"):
    return {
        "id": filing_id,
        "dataReferencia": reference,
        "dataEntrega": delivered,
        "versao": version,
        "status": status,
        "tipoDocumento": "Relatório Gerencial",
    }


def test_latest_active_period_amendment_and_local_delivery():
    rows = [
        row(1, "30/09/2026", "05/12/2026 12:00", version=4),
        row(2, "30/10/2026", "15/11/2026 11:17"),
        row(3, "30/10/2026", "05/12/2026 17:58", version=2),
        row(4, "30/10/2026", "05/12/2026 17:57", version=3, status="IC"),
        row(5, "30/10/2026", "05/12/2026 18:01", version=4),
    ]
    as_of = datetime(2026, 12, 5, 21, 0, tzinfo=UTC)
    chosen = freeze.latest(rows, as_of)
    assert chosen["id"] == 3
    assert freeze.delivery(chosen).utcoffset() == -timedelta(hours=3)
    with pytest.raises(ValueError, match="multiple"):
        freeze.latest([*rows, dict(chosen, id=6)], as_of)


def test_publication_cannot_replace_prior_trial(tmp_path):
    path = tmp_path / "watchlist.json"
    freeze.publish(path, b"first")
    with pytest.raises(FileExistsError):
        freeze.publish(path, b"second")
    assert path.read_bytes() == b"first"


def test_missed_native_row_requires_literal_checked_cell(monkeypatch):
    quote = "REDE DUQUE      21I0855537    0,22%"
    pdf = b"example"
    page = {
        "page": 1,
        "mentions": [
            {"line": 5, "code": "21I0855537", "quote": quote, "kind": "cetip_mention"}
        ],
    }
    monkeypatch.setattr(
        freeze,
        "extract_filing_pages",
        lambda _: {"parser_version": "test", "pages": [page]},
    )
    review = {
        "pdf_sha256": freeze.digest(pdf),
        "unidentified_direct_cris": [],
        "tables": [
            {
                "page": 1,
                "first_line": 5,
                "last_line": 5,
                "ordered_cetips": ["21I0855537"],
            }
        ],
        "manual_rows": {
            "21I0855537": {
                "nav_pct": "0.22",
                "quote": quote,
                "page": 1,
                "line": 5,
                "nav_column": quote.index("0,22%") + 1,
            }
        },
    }
    assert (
        freeze.reviewed_positions(pdf, review)[0][0]["holding_method"]
        == "reviewed_table_row"
    )
    review["manual_rows"]["21I0855537"]["nav_pct"] = "0.21"
    with pytest.raises(ValueError, match="table cell"):
        freeze.reviewed_positions(pdf, review)


def test_offsets_required():
    with pytest.raises(ValueError, match="offset"):
        freeze.instant("2026-12-06T19:00:00")

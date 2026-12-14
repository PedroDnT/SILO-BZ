import argparse
import hashlib
import json

import httpx
import pytest

from src.fetchers.fnet_fetcher import FnetFetcher
from src.pipeline import capture_filing_evidence as cap


@pytest.mark.parametrize("s", ["", "-3", "1,2,1", "1.1", "２", str(2**63), ",".join(map(str, range(1, 52)))])
def test_capture_rejects_bad_batches(s):
    with pytest.raises(argparse.ArgumentTypeError):
        cap.parse_ids(s)


@pytest.mark.asyncio
async def test_capture_archives_duplicates_and_reports_all_failures(tmp_path, monkeypatch):
    pdf = b"%PDF-1.4\nfixture\n%%EOF"
    monkeypatch.setattr(cap, "MAX_BODY_BYTES", 48)
    responses = {
        "1": (200, pdf), "2": (200, pdf), "3": (200, b"not pdf"),
        "4": (404, b"missing"), "5": (200, b"x" * 49),
    }
    seen = []

    def serve(req):
        key = req.url.params["id"]
        seen.append(key)
        assert req.headers["Accept-Encoding"] == "identity"
        status, body = responses[key]
        return httpx.Response(status, content=body)

    fetcher = FnetFetcher(max_retries=1, min_interval=0)
    monkeypatch.setattr(fetcher, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(serve)))
    rows = {i: {"delivered_at": "2026-10-23T15:00:00-03:00"} for i in range(1, 6)}
    ids = list(range(1, 7))
    manifest, complete = await cap.capture(ids, tmp_path, rows, fetcher)
    assert not complete
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() == manifest.stem
    docs = json.loads(manifest.read_text())["documents"]
    assert [doc["status"] for doc in docs] == [
        "captured", "captured", "unsupported_format", "download_error", "download_error", "absent_from_register"
    ]
    assert seen == ["1", "2", "3", "4", "5"]
    assert docs[0]["pdf_path"] == docs[1]["pdf_path"]
    assert (manifest.parent / docs[0]["pdf_path"]).read_bytes() == pdf
    assert docs[0]["observed_at"] != docs[0]["delivered_at"]
    assert docs[1]["fnet_id"] == 2
    assert "pdf_path" not in docs[2]
    assert (tmp_path / docs[2]["body_path"]).read_bytes() == b"not pdf"
    assert docs[2]["sha256"] == hashlib.sha256(b"not pdf").hexdigest()
    assert "exceeds" in docs[4]["error"]

    responses["1"] = (200, b"%PDF-amendment\n%%EOF")
    second, complete = await cap.capture([1], tmp_path, rows, fetcher)
    assert complete
    assert second != manifest
    assert json.loads(second.read_text())["documents"][0]["sha256"] != docs[0]["sha256"]
    assert len(list((tmp_path / "bodies").iterdir())) == 2


def test_corrupt_existing_blob_fails_without_overwrite(tmp_path):
    path = cap.store_content(tmp_path, b"data", ".pdf")
    path.write_bytes(b"corrupt")
    with pytest.raises(OSError, match="failed verification"):
        cap.store_content(tmp_path, b"data", ".pdf")
    assert path.read_bytes() == b"corrupt"


def test_register_failure_writes_per_document_status(tmp_path, monkeypatch, capsys):
    def unavailable(ids):
        raise OSError("sensitive connection details")

    monkeypatch.setattr(cap, "read_register", unavailable)
    monkeypatch.setattr("sys.argv", ["capture", "--ids", "123,456", "--output", str(tmp_path)])
    assert cap.main() == 1
    path = tmp_path / capsys.readouterr().out.strip()
    docs = json.loads(path.read_text())["documents"]
    assert [(d["fnet_id"], d["status"], d["error"]) for d in docs] == [
        (123, "register_error", "OSError"), (456, "register_error", "OSError"),
    ]
    assert "sensitive" not in path.read_text()


@pytest.mark.asyncio
async def test_public_day_enumerates_before_taking_a_page(tmp_path, monkeypatch):
    from datetime import date
    from unittest.mock import AsyncMock

    day = date(2026, 10, 23)
    fetcher = FnetFetcher(max_retries=1, min_interval=0)
    row = {"dataEntrega": "23/10/2026 12:34", "versao": 1, "cnpjFundo": None, "tipoDocumento": "Relatório Gerencial"}
    raw = [{**row, "id": 4}, {**row, "id": 2}, {**row, "id": 3, "tipoDocumento": "Ata"}]
    search = AsyncMock(return_value=raw)
    monkeypatch.setattr(fetcher, "search", search)
    monkeypatch.setattr(fetcher, "download", AsyncMock(return_value=(b"%PDF-1.4\n%%EOF", None, None)))
    path, ok = await cap.capture_day(day, "Relatório Gerencial", None, 0, 1, tmp_path, fetcher)
    search.assert_awaited_once_with(day=day)
    result = json.loads(path.read_text())
    info = result["discovery"]
    assert ok and info["eligible_count"] == 2 and info["remaining"] == 1 and info["next_after_id"] == 2
    doc, = result["documents"]
    assert doc["fnet_id"] == 2 and doc["register"]["cnpj_filters"] == []
    assert doc["delivered_at"] == "2026-10-23T12:34:00-03:00"
    path, ok = await cap.capture_day(day, "Relatório Gerencial", None, 2, 1, tmp_path, fetcher)
    batch = json.loads(path.read_text())
    assert ok and batch["discovery"]["next_after_id"] is None and batch["documents"][0]["fnet_id"] == 4

    path, ok = await cap.capture_day(day, "Relatório Gerencial", [3], 0, 50, tmp_path, fetcher)
    assert not ok and json.loads(path.read_text())["documents"][0]["status"] == "absent_from_selection"

    raw.append({**row, "id": 5, "versao": None})
    path, ok = await cap.capture_day(day, "Other", None, 0, 50, tmp_path, fetcher)
    info = json.loads(path.read_text())["discovery"]
    assert not ok and info["rejected_register_rows"] == 1 and info["status"] == "invalid_register_rows"
    raw.clear()
    path, ok = await cap.capture_day(day, "Other", None, 0, 50, tmp_path, fetcher)
    assert ok and json.loads(path.read_text())["documents"] == []

    search.side_effect = cap.FnetFetchError("recordsTotal moved")
    path, ok = await cap.capture_day(day, "Other", None, 0, 50, tmp_path, fetcher)
    assert not ok and json.loads(path.read_text())["discovery"]["status"] == "register_error"


@pytest.mark.asyncio
async def test_explicit_id_before_cursor_is_an_error(tmp_path):
    from datetime import date

    with pytest.raises(ValueError, match="above the cursor"):
        await cap.capture_day(date(2026, 10, 23), "Relatório Gerencial", [1, 3], 2, 5, tmp_path, None)


def test_read_register_preserves_delivery_and_exact_filter_memberships(monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    db = MagicMock()
    cursor = db.cursor.return_value.__enter__.return_value
    row = {"id": 1358111, "cnpjFundo": None}
    cursor.fetchall.return_value = [(1358111, datetime(2026, 10, 23, 18), 1, "AC", row,
                                    datetime(2026, 11, 2, 6, tzinfo=UTC), "Relatório Gerencial",
                                    ["41076710000182"])]
    monkeypatch.setattr(cap, "get_pg_client", lambda: db)
    result = cap.read_register([1358111])
    cursor.execute.assert_called_once_with(cap._REGISTER_SQL, ([1358111],))
    db.closeall.assert_called_once()
    assert result == {1358111: {
        "delivered_at": "2026-10-23T18:00:00-03:00", "versao": 1, "status": "AC", "raw": row,
        "fetched_at": "2026-11-02T06:00:00+00:00", "cnpj_filters": ["41076710000182"],
        "tipo_documento": "Relatório Gerencial",
    }}



@pytest.mark.asyncio
async def test_duplicate_normalized_ids_and_truncated_pdf_are_incomplete(tmp_path, monkeypatch):
    from datetime import date
    from unittest.mock import AsyncMock

    fetcher = FnetFetcher(max_retries=1, min_interval=0)
    raw = {"dataEntrega": "23/10/2026 12:34", "versao": 1, "tipoDocumento": "Relatório Gerencial"}
    monkeypatch.setattr(fetcher, "search", AsyncMock(return_value=[{**raw, "id": x} for x in [2, "2", 3]]))
    monkeypatch.setattr(fetcher, "download", AsyncMock(return_value=(b"%PDF-1.4 truncated", None, None)))
    path, complete = await cap.capture_day(date(2026, 10, 23), raw["tipoDocumento"], None, 0, 5, tmp_path, fetcher)
    receipt = json.loads(path.read_bytes())
    assert not complete and receipt["discovery"]["rejected_register_rows"] == 2
    assert [r["id"] for r in receipt["discovery"]["duplicate_register_rows"]] == [2, "2"]
    assert [(d["fnet_id"], d["status"]) for d in receipt["documents"]] == [(3, "incomplete_pdf")]


@pytest.mark.parametrize("field,value", [("id", 42.5), ("id", True), ("versao", 1.5), ("versao", False)])
def test_fractional_or_boolean_register_keys_never_become_filing_ids(field, value):
    raw = {"id": 42, "versao": 1, "dataEntrega": "23/10/2026 12:34", field: value}
    assert cap.parse_documents([raw]) == ([], 1)


def test_positive_zero_padded_register_integers_retain_the_raw_filing_key():
    raw = {"id": "00042", "versao": "00000000001", "dataEntrega": "23/10/2026 12:34"}
    rows, rejected = cap.parse_documents([raw])
    assert rejected == 0
    assert (rows[0]["fnet_id"], rows[0]["versao"], rows[0]["raw"]) == (42, 1, raw)

import hashlib
import json
from datetime import date
from unittest.mock import AsyncMock

import pytest

from src.fetchers.fnet_fetcher import FnetFetcher, FnetFetchError
from src.pipeline import cri_shadow_collect as collector


def row(fid, **changes):
    return {
        "id": fid, "versao": 1, "dataEntrega": "04/12/2026 15:49", "descricaoFundo": "CRI teste BRRBRACIR168",
        "tipoDocumento": "AGE", "categoriaDocumento": "Assembleia", "especieDocumento": "Ata da Assembleia", **changes,
    }


def observations(path):
    receipt = json.loads(path.read_bytes())
    data = (path.parent / receipt["observations_path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == receipt["observations_sha256"]
    return receipt, [json.loads(line) for line in data.splitlines()]


@pytest.mark.asyncio
async def test_day_reconciles_all_metadata_before_both_arms_see_same_pages(tmp_path, monkeypatch):
    fetcher = FnetFetcher(min_interval=0)
    raw = [row(8), row(5), row(6, tipoDocumento="Informe Mensal de CRI", categoriaDocumento="Informes Periódicos")]
    search = AsyncMock(return_value=raw)
    monkeypatch.setattr(fetcher, "search", search)
    download = AsyncMock(return_value=(b"%PDF-test\n%%EOF", None, None))
    monkeypatch.setattr(fetcher, "download", download)
    monkeypatch.setattr(collector.pdf, "_native_text", lambda pdf, **kwargs: "Texto aprovado\n\f\n\f")
    day = date(2026, 12, 4)
    path, ok = await collector.collect(day, tmp_path, fetcher, limit=1)
    search.assert_awaited_once_with(day=day, certificados=True, tipo_fundo=5)
    r, docs = observations(path)
    assert ok and r["register_count"] == 3 and r["eligible_count"] == 2 and r["excluded_ids"] == [6]
    assert not r["day_docket_complete"] and r["remaining"] == 1 and r["next_after_id"] == 5
    archive = json.loads((path.parent / r["register_path"]).read_text())
    assert archive["rows"] == raw
    d, = docs
    assert d["id"] == 5 and d["status"] == "ok" and d["pages"] == ["Texto aprovado\n", "\n"] and d["blank_pages"] == [2]
    assert d["published_at"] == "2026-12-04T15:49:00-03:00" and d["observed_at"] != d["published_at"]
    assert d["metadata"] == raw[1] and d["certificate_ids"] == ["BRRBRACIR168"]
    cite, = d["identifier_evidence"]
    assert d["metadata"][cite["field"]][cite["start"]:cite["end"]] == cite["value"]
    assert (tmp_path / d["body_path"]).is_file() and (tmp_path / d["text_receipt"]).is_file()

    monkeypatch.setattr(collector.pdf, "_native_text", lambda pdf, **kwargs: pytest.fail("same captured bytes were parsed twice"))
    path, ok = await collector.collect(day, tmp_path, fetcher, after_id=5)
    r, docs = observations(path)
    assert ok and r["remaining"] == 0 and not r["day_docket_complete"] and docs[0]["id"] == 8


@pytest.mark.asyncio
async def test_invalid_row_and_download_error_are_visible(tmp_path, monkeypatch):
    fetcher = FnetFetcher(min_interval=0)
    monkeypatch.setattr(fetcher, "search", AsyncMock(return_value=[row(1, dataEntrega="04/12/2026"), row(4, versao=0)]))
    monkeypatch.setattr(fetcher, "download", AsyncMock(side_effect=FnetFetchError("register attachment unavailable")))
    path, ok = await collector.collect(date(2026, 12, 4), tmp_path, fetcher)
    r, docs = observations(path)
    assert not ok and not r["day_docket_complete"] and r["failed_ids"] == [1] and r["register_rejected"] == 1
    assert docs[0]["status"] == "download_error" and docs[0]["pages"] == [] and docs[0]["published_at"] is None


@pytest.mark.asyncio
async def test_empty_public_day_differs_from_register_failure(tmp_path, monkeypatch):
    fetcher = FnetFetcher(min_interval=0)
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(fetcher, "search", search)
    path, ok = await collector.collect(date(2026, 12, 6), tmp_path, fetcher)
    empty, d = observations(path)
    assert ok and not d and empty["day_docket_complete"] and empty["register_count"] == 0
    search.side_effect = FnetFetchError("day failed recordsTotal reconciliation")
    failed_path, ok = await collector.collect(date(2026, 12, 6), tmp_path, fetcher)
    failed, d = observations(failed_path)
    assert not ok and not d and failed["status"] == "register_error" and failed["register_count"] is None


def test_exact_official_label_abstains_on_ambiguous_invalid_and_embedded_codes():
    assert collector.identifiers("any xBRRBRACIR168")[0] == []
    assert collector.identifiers("BRRBRACIR169")[1] == "invalid_isin"
    assert collector.identifiers("BRRBRACIR168;BRPDGSCRI064")[1] == "ambiguous_label"


def test_physical_page_windows_preserve_blank_boundary_and_last_page(monkeypatch):
    expected = [f"page {n}" if n not in (50, 51, 100) else "" for n in range(1, 101)]
    calls = []

    def native(pdf, *, first_page, last_page):
        calls.append((first_page, last_page))
        return "\f".join(expected[first_page - 1:last_page]) + "\f"

    monkeypatch.setattr(collector.pdf, "_native_text", native)
    assert collector.native_pages(b"pdf") == expected
    assert calls == [(1, 51), (51, 101)]


@pytest.mark.asyncio
async def test_repeat_capture_retries_only_missing_or_changed_sources(tmp_path, monkeypatch):
    fetcher = FnetFetcher(min_interval=0)
    raw = [row(1), row(2)]
    search = AsyncMock(return_value=raw)
    monkeypatch.setattr(fetcher, "search", search)
    download = AsyncMock(side_effect=[(b"%PDF-1\n%%EOF", None, None), FnetFetchError("retry later"),
                                      (b"%PDF-2\n%%EOF", None, None), (b"%PDF-3\n%%EOF", None, None)])
    monkeypatch.setattr(fetcher, "download", download)
    monkeypatch.setattr(collector.pdf, "_native_text", lambda pdf, **kwargs: "document\f")
    day = date(2026, 12, 4)
    first, ok = await collector.collect(day, tmp_path, fetcher)
    assert not ok
    first_rows = observations(first)[1]
    retry, ok = await collector.collect(day, tmp_path, fetcher)
    audit, retry_rows = observations(retry)
    assert ok and audit["download_ids"] == [2] and audit["reused_document_ids"] == [1]
    assert first_rows[0]["observed_at"] == retry_rows[0]["observed_at"]
    raw[0]["versao"] = 2
    changed, ok = await collector.collect(day, tmp_path, fetcher)
    audit, changed_rows = observations(changed)
    assert ok and audit["download_ids"] == [1] and audit["reused_document_ids"] == [2]
    assert changed_rows[0]["sha256"] != first_rows[0]["sha256"]
    assert download.await_count == 4

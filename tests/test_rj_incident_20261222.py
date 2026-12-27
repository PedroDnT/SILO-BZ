"""Offline checks for the revised inline case list and disappearing document links."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from lxml import html

from src.fetchers.rj.client import PoliteClient
from src.fetchers.rj.sites import ADAPTERS, SITES
from src.pipeline import ingest_log, ingest_rj
from src.pipeline.ingest_rj import RJIngestor, SiteDownTooLongError, harvest_site

NOW = datetime(2026, 12, 22, 23, 0, tzinfo=timezone.utc)
ARZ = next(s for s in SITES if s.domain == "arzadministradorajudicial.com.br")
FLY = next(s for s in ADAPTERS if s.domain == "flyrec.com.br")
EC = next(s for s in ADAPTERS if s.domain == "ecconsultoria.com.br")
FATOR = next(s for s in ADAPTERS if s.domain == "fatorfiscal.com.br")
OLD = (Path(__file__).parent / "fixtures" / "rj" / f"{ARZ.domain}__list.html").read_text(encoding="utf-8")

# Synthetic cards mirror the revised list. Keep only the judicial tab and
# published same-host anchors. The arrow belongs to the UI, not the name.
CARD = """
<div class="arz-process-list">
<details class="arz-process"><summary>Empresa A<span aria-hidden="true">⌄</span></summary>
<p><strong>Processo:</strong> 1000993-79.2024.8.26.0359</p>
<a href="/arquivo.php?id=1">Plano</a>
<a href="/arquivo.php?id=1&amp;token=abc">Unexpected parameter</a>
<a href="https://other.example/arquivo.php?id=2">Other domain</a>
<a href="/arquivo.php?id=abc">Invalid id</a>
</details></div>"""
NEW = f"""
<button role="tab" id="rj">Recuperações Judiciais</button>
<button role="tab" id="other">Falências</button>
<div role="tabpanel" aria-labelledby="rj">{CARD}</div>
<div role="tabpanel" aria-labelledby="other">{CARD.replace("id=1", "id=8")}</div>"""


def no_links(body):
    tree = html.fromstring(body)
    for node in tree.xpath("//*[@href or @data-file]"):
        for key in ("href", "data-file"):
            if key in node.attrib:
                node.set(key, "/unrecognized")
    return html.tostring(tree, encoding="unicode")


def client(body):
    def respond(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=body)

    return PoliteClient(transport=httpx.MockTransport(respond), sleep=lambda _: None)


def test_published_document_links_and_debtor_on_both_layouts():
    old = harvest_site(ARZ, client(OLD), NOW)
    assert (len(old.cases), len(old.documents)) == (8, 224)
    new = harvest_site(ARZ, client(NEW), NOW)
    assert [c["devedor_nome"] for c in new.cases] == ["Empresa A"]
    assert [d["url"] for d in new.documents] == [f"https://{ARZ.domain}/arquivo.php?id=1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("page, count", [(OLD, 8), (NEW, 1)], ids=["legacy", "current"])
async def test_total_link_loss_fails_before_writes_and_finishes_same_receipt(page, count):
    pg = MagicMock()
    cursor = pg.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [(8,), (1,)]
    ing = RJIngestor(pg=pg, client_factory=lambda: client(no_links(page)))
    with patch.object(ingest_log, "upsert_rows") as audit, \
         patch.object(ingest_rj, "upsert_rows") as write, \
         patch.object(ing, "_check_documents") as check:
        with pytest.raises(RuntimeError, match="MissingDocumentsError"):
            await ing.collect([ARZ])
    write.assert_not_called()
    check.assert_not_called()
    assert cursor.execute.call_args.args[1] == (ARZ.source,)
    start, finish = [call.args[2][0] for call in audit.call_args_list]
    assert start["run_id"] == finish["run_id"]
    assert start["status"] == "running" and finish["status"] == "error"
    assert finish["doc_type"] == ARZ.source and finish["rows_upserted"] == 0
    assert f"cases={count} documents=0" in finish["error_msg"]
    assert int(finish["parser_version"]) >= 7


@pytest.mark.parametrize("stored", [0, 8])
def test_no_historical_documents_allows_empty_links(stored):
    pg = MagicMock()
    pg.cursor.return_value.__enter__.return_value.fetchone.side_effect = [(stored,), None]
    ing = RJIngestor(pg=pg, client_factory=lambda: client(no_links(NEW)))
    with patch.object(ingest_rj, "upsert_rows", side_effect=lambda pg, t, rows, **kw: len(rows)), \
         patch.object(ing, "_check_documents", return_value=0):
        result = ing._collect_sync(ARZ, NOW)
    assert (result.status, result.rows) == ("ok", 1)


def test_other_sites_can_legitimately_list_cases_without_links():
    source = next(s for s in SITES if s.domain == "vonsaltiel.com.br")
    page = (Path(__file__).parent / "fixtures" / "rj" / f"{source.domain}__list.html").read_text(encoding="utf-8")
    pg = MagicMock()
    pg.cursor.return_value.__enter__.return_value.fetchone.side_effect = [(12,)]
    ing = RJIngestor(pg=pg, client_factory=lambda: client(no_links(page)))
    with patch.object(ingest_rj, "upsert_rows", side_effect=lambda pg, t, rows, **kw: len(rows)), \
         patch.object(ing, "_check_documents", return_value=0):
        result = ing._collect_sync(source, NOW)
    assert result.status == "ok" and result.rows > 0 and "documents=0" in result.error


@pytest.mark.parametrize("source, code", [(FLY, 500), (EC, 525), (FATOR, None)])
@pytest.mark.parametrize("age", [7, 8])
def test_robots_outages_preserve_grace_and_never_reach_list(source, code, age):
    def respond(request):
        assert request.url.path == "/robots.txt"
        if code is None:
            raise httpx.ConnectError("Name or service not known")
        return httpx.Response(code)

    ing = RJIngestor(pg=object(), client_factory=lambda: PoliteClient(
        transport=httpx.MockTransport(respond), sleep=lambda _: None))
    with patch.object(ing, "_stored_cases", return_value=1), \
         patch.object(ing, "_last_ok", return_value=NOW - timedelta(days=age)):
        if age == 7:
            assert ing._collect_sync(source, NOW).status == "skipped"
        else:
            with pytest.raises(SiteDownTooLongError):
                ing._collect_sync(source, NOW)


def test_arz_stored_cases_and_empty_page_still_fail_before_writes():
    pg = MagicMock()
    pg.cursor.return_value.__enter__.return_value.fetchone.side_effect = [(8,)]
    ing = RJIngestor(pg=pg, client_factory=lambda: client("<p>No cards</p>"))
    with patch.object(ingest_rj, "upsert_rows") as write:
        with pytest.raises(ingest_rj.EmptySiteError):
            ing._collect_sync(ARZ, NOW)
    write.assert_not_called()


def test_replay_reuses_case_and_document_keys_and_does_not_set_first_seen():
    pg = MagicMock()
    pg.cursor.return_value.__enter__.return_value.fetchone.side_effect = [(8,), (8,), (8,)]
    cache = {"rj_case": {}, "rj_document": {}}
    pages = iter([OLD, NEW, NEW])
    ing = RJIngestor(pg=pg, client_factory=lambda: client(next(pages)))

    def upsert(pg, table, rows, *, conflict_columns):
        assert conflict_columns == {"rj_case": "numero_processo,source", "rj_document": "numero_processo,url"}[table]
        for row in rows:
            assert "first_seen_at" not in row
            key = tuple(row[col] for col in conflict_columns.split(","))
            cache[table][key] = row
        return len(rows)

    with patch.object(ingest_rj, "upsert_rows", side_effect=upsert), patch.object(ing, "_check_documents", return_value=0):
        assert ing._collect_sync(ARZ, NOW).rows == 232
        historical = cache["rj_document"].copy()
        for day in (1, 2):
            assert ing._collect_sync(ARZ, NOW + timedelta(days=day)).rows == 2
            assert len(cache["rj_case"]) == 8
            assert len(cache["rj_document"]) == 225
            assert all(cache["rj_document"][k] == row for k, row in historical.items())

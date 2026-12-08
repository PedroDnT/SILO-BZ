"""Offline checks of the model's local PDF tool and original paper evidence."""

import hashlib
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from agents.tool_context import ToolContext

from research_examples import agent_eval, eval_pdf
from research_examples import mcp_v2_eval as v2

MANAGER_URL = "https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=895011"
SEPTEMBER_URL = "https://www.hedgeinvest.com.br/arquivos/FVPQ/Informe_Trimestral/2025_3T_FVPQ_Informe_Trimestral.pdf"
DECEMBER_URL = "https://www.hedgeinvest.com.br/arquivos/FVPQ/Informe_Trimestral/2025_4T_FVPQ_Informe_Trimestral.pdf"
FOCUS_URL = "https://www.bcb.gov.br/content/focus/focus/R20241227.pdf"


@pytest.fixture
def originals():
    path = os.environ.get("SILO_EVAL_PDF_FIXTURES")
    if not path:
        pytest.skip("set SILO_EVAL_PDF_FIXTURES to the directory with the original PDFs")
    pytest.importorskip("pymupdf")
    return Path(path)


async def invoke(tool, url, page):
    arguments = json.dumps({"url": url, "page": page})
    context = ToolContext(context=None, tool_name=tool.name, tool_call_id="offline",
                          tool_arguments=arguments)
    return json.loads(await tool.on_invoke_tool(context, arguments))


def discovery(server, url):
    server.catalog_seen = True
    server.events.append({"name": "silo_events", "arguments": {},
                          "result_json": {"data": [{"source_url": url}], "meta": {}}})


async def test_pdf_cannot_read_unobserved_or_non_public_urls(monkeypatch):
    server = v2.BoundedMCP()
    discovery(server, MANAGER_URL)
    discovery(server, "https://127.0.0.1/private.pdf")
    discovery(server, "https://user@www.bcb.gov.br/private.pdf")

    async def unexpected(url):
        pytest.fail(f"should not download {url}")

    monkeypatch.setattr(eval_pdf, "download_pdf", unexpected)
    tool = v2.pdf_tool(server)
    for url, page in [(FOCUS_URL, 1), ("https://127.0.0.1/private.pdf", 1),
                      ("https://user@www.bcb.gov.br/private.pdf", 1), (MANAGER_URL, 0)]:
        assert "error" in await invoke(tool, url, page)
    assert server.data_calls == 0
    assert all(event["tool_error"] for event in server.events[3:])


@pytest.mark.parametrize("response, message", [
    (httpx.Response(302, headers={"location": "https://127.0.0.1/private.pdf"}), "download failed"),
    (httpx.Response(200, content=b"%PDF-" + b" " * 120), "size limit"),
])
async def test_download_bounds_and_uses_no_credentials(monkeypatch, response, message):
    requests = []

    def transport(request):
        requests.append(request)
        assert "authorization" not in request.headers
        return response

    http_client = httpx.AsyncClient
    monkeypatch.setattr(eval_pdf.httpx, "AsyncClient",
                        lambda **kwargs: http_client(transport=httpx.MockTransport(transport), **kwargs))
    monkeypatch.setattr(eval_pdf, "MAX_PDF_BYTES", 100)
    with pytest.raises(eval_pdf.PDFError, match=message):
        await eval_pdf.download_pdf(MANAGER_URL)
    assert len(requests) == 1


async def test_original_manager_pages_share_budget_cache_and_scratchpad(originals, monkeypatch):
    pdf = (originals / "fvpq-manager.pdf").read_bytes()
    historical = json.loads((agent_eval.ROOT / "research_examples/eval-v2-gpt-6.1-terra-results.json").read_text())
    case = next(case for case in historical["cases"] if case["id"] == "Q4")
    assert any(row.get("source_url") == MANAGER_URL for event in case["tool_events"]
               for row in event.get("result_json", {}).get("data", []))
    server = v2.BoundedMCP()
    server.events = case["tool_events"]
    server.catalog_seen = True
    server.data_calls = v2.process_checks(server.events)["data_calls"]
    calls = []

    async def download(url):
        calls.append(url)
        return pdf

    def unexpected_ocr(_page):
        pytest.fail("original born-digital page must use native text")

    monkeypatch.setattr(eval_pdf, "download_pdf", download)
    monkeypatch.setattr(eval_pdf, "_ocr", unexpected_ocr)
    tool = v2.pdf_tool(server)
    indicators = await invoke(tool, MANAGER_URL, 3)
    assert "55.105" in indicators["data"][0]["text"]
    assert indicators["meta"] == {"source": MANAGER_URL, "page": 3, "page_count": 16,
                                  "method": "native", "document_sha256": hashlib.sha256(pdf).hexdigest()}
    assert calls == [MANAGER_URL]

    notes = v2.evidence_scratchpad(server.events, server.data_call_limit)
    assert notes["data_calls_left"] == 0
    last = notes["queries"][-1]
    assert (last["url"], last["page"], last["method"]) == (MANAGER_URL, 3, "native")
    assert "cap reached" in (await invoke(tool, MANAGER_URL, 14))["error"]["message"]

    async def synthesis(agent, input, **kwargs):
        assert not agent.tools and not agent.mcp_servers
        evidence = json.loads(input[1]["content"])
        assert evidence[str(last["event"])]["result_json"] == indicators
        assert str(last["event"] + 1) not in evidence
        return SimpleNamespace(final_output="")

    monkeypatch.setattr(v2.Runner, "run", synthesis)
    monkeypatch.setattr(agent_eval, "_ENCODING", False)
    refusal = SimpleNamespace(summary=lambda: {"requests_checked": 2})
    item = {"error_detail": "context refusal"}
    await v2.recover_synthesis(item, case["question"], v2.Agent(name="offline", model="offline"),
                               server, agent_eval.UsageHooks(), refusal, agent_eval.InputCapFilter())
    assert item["synthesis"]["status"] == "empty_answer"
    assert last["event"] in item["synthesis"]["evidence_events"]

    server.reset_case()
    assert "source_url" in (await invoke(tool, MANAGER_URL, 3))["error"]["message"]
    assert server.last_pdf is None
    discovery(server, MANAGER_URL)
    await invoke(tool, MANAGER_URL, 3)
    description = await invoke(tool, MANAGER_URL, 14)
    assert description["meta"]["page"] == 14
    assert "56.478" in description["data"][0]["text"]
    assert calls == [MANAGER_URL, MANAGER_URL]
    assert v2.ProInputCap(None, [], [tool]).tools == [v2.function_schema(tool)]


@pytest.mark.parametrize("filename,url,method", [
    ("fvpq-3t.pdf", SEPTEMBER_URL, "native"),
    ("fvpq-4t.pdf", DECEMBER_URL, "ocr"),
    ("focus-weekly.pdf", FOCUS_URL, "native"),
])
async def test_original_pages_go_through_the_agent_tool(originals, monkeypatch, filename, url, method):
    if method == "ocr" and not shutil.which("tesseract"):
        pytest.skip("Tesseract is required for the original scanned PDF")
    server = v2.BoundedMCP()
    discovery(server, url)

    async def download(observed_url):
        assert observed_url == url
        return (originals / filename).read_bytes()

    monkeypatch.setattr(eval_pdf, "download_pdf", download)
    if method == "native":
        def unexpected_ocr(_page):
            pytest.fail("native text is available")
        monkeypatch.setattr(eval_pdf, "_ocr", unexpected_ocr)
    value = await invoke(v2.pdf_tool(server), url, 1)
    assert value["meta"]["method"] == method
    assert value["meta"]["page"] == 1 and value["meta"]["source"] == url
    page, = value["data"]
    assert not page["truncated"] and not page["tables_omitted"]
    if url == FOCUS_URL:
        table, = page["tables"]
        years, columns, *rows = table
        ipca, = [row for row in rows if row[0] == "IPCA (variação %)"]
        today = columns.index("Hoje", years.index("2025"))
        assert today < years.index("2026") and ipca[today] == "4,96"
    elif url == SEPTEMBER_URL:
        row, = [row for table in page["tables"] for row in table
                if len(row) > 4 and row[1] and row[1].startswith("Via Parque Shopping")]
        assert row[2:5] == ["10,8768%", "13,4700%", "98,1218%"]
    else:
        assert all(field in page["text"] for field in ("00.332.266/0001-31", "10,3933%", "10,6500%", "-7,6879%"))
        assert not page["tables"]


def test_out_of_range_and_non_pdf_are_clear_failures(originals):
    content = (originals / "focus-weekly.pdf").read_bytes()
    with pytest.raises(eval_pdf.PDFError, match="outside"):
        eval_pdf.extract_page(content, 3, FOCUS_URL)
    with pytest.raises(eval_pdf.PDFError, match="did not return a PDF"):
        eval_pdf.extract_page(b"<html>public viewer</html>", 1, FOCUS_URL)


def test_structured_reader_rejects_entity_declarations():
    content = b'<!DOCTYPE DadosEconomicoFinanceiros [<!ENTITY x "unsafe">]><DadosEconomicoFinanceiros>&x;</DadosEconomicoFinanceiros>'
    with pytest.raises(eval_pdf.PDFError, match="DTD"):
        eval_pdf.extract_document(content, 1, "https://fnet.bmfbovespa.com.br/test")


async def test_original_quarterly_xml_uses_section_instead_of_pdf_page(originals, monkeypatch):
    url = "https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=905917"
    server = v2.BoundedMCP()
    discovery(server, url)
    original = (originals / "fvpq-1t.xml").read_bytes()
    requests = []
    http_client = httpx.AsyncClient

    def transport(request):
        requests.append(str(request.url))
        return httpx.Response(200, content=original, headers={"Content-Type": "application/xml"})

    def unexpected_ocr(_page):
        pytest.fail("structured XML must not invoke OCR")

    monkeypatch.setattr(eval_pdf.httpx, "AsyncClient",
                        lambda **kwargs: http_client(transport=httpx.MockTransport(transport), **kwargs))
    monkeypatch.setattr(eval_pdf, "_ocr", unexpected_ocr)
    result = await invoke(v2.pdf_tool(server), url, 1)
    assert requests == [url]
    assert result["meta"]["fund_cnpj"] == "00332266000131"
    assert result["meta"]["quarter_end"] == "2025-03-31"
    assert result["meta"]["section"] == "1.1.2.1.1"
    assert "page" not in result["meta"]
    row, = result["data"]
    assert [row[k] for k in ("Area", "PercentVacancia", "PercentInadimplencia", "PercentReceitasFII")] == [
        "56508.93", "0.124", "0.231726", "0.979772",
    ]
    note = v2.evidence_scratchpad(server.events, server.data_call_limit)["queries"][-1]
    assert (note["url"], note["section"], note["method"]) == (url, "1.1.2.1.1", "structured_xml")
    assert "page" not in note

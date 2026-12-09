"""Offline checks for native MCP v2 transport and the paid-run boundary."""

import json
from argparse import Namespace
from types import SimpleNamespace

import pytest
from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations

from research_examples import agent_eval, mcp_v2_eval as v2


def reply(data=None, error=None):
    payload = {"error": {"code": error}} if error else {"data": data if data is not None else [{"value": 1}], "meta": {"resource": "test"}}
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))], isError=bool(error))


@pytest.fixture
def no_delay(monkeypatch):
    async def sleep(_delay):
        pass
    monkeypatch.setattr(v2.asyncio, "sleep", sleep)


@pytest.mark.asyncio
async def test_catalog_gate_and_data_cap_prevent_network_calls(monkeypatch, no_delay):
    called = []

    async def remote(self, name, arguments, meta=None):
        called.append(name)
        return reply()

    monkeypatch.setattr(v2.MCPServerStreamableHttp, "call_tool", remote)
    server = v2.BoundedMCP()
    assert (await server.call_tool("silo_macro", {})).model_dump(by_alias=True)["isError"]
    assert not called
    await server.call_tool("silo_coverage", {"kind": "catalog"})
    for _ in range(agent_eval.MAX_DATA_CALLS):
        assert not (await server.call_tool("silo_macro", {})).model_dump(by_alias=True)["isError"]
    assert (await server.call_tool("silo_macro", {})).model_dump(by_alias=True)["isError"]
    assert len(called) == 1 + agent_eval.MAX_DATA_CALLS


@pytest.mark.asyncio
async def test_tool_errors_and_oversized_results_are_auditable(monkeypatch, no_delay):
    async def remote(self, name, arguments, meta=None):
        return reply(error="timeout") if arguments.get("fail") else reply([{}] * 101)

    monkeypatch.setattr(v2.MCPServerStreamableHttp, "call_tool", remote)
    server = v2.BoundedMCP()
    server.catalog_seen = True
    result = await server.call_tool("silo_macro", {"fail": True})
    assert result.model_dump(by_alias=True)["isError"]
    assert server.events[-1]["tool_error"]
    assert "timeout" in server.events[-1]["error_detail"]
    assert (await server.call_tool("silo_macro", {})).model_dump(by_alias=True)["isError"]
    assert server.events[-1]["error_type"] == "ToolResultLimitError"


@pytest.mark.asyncio
async def test_transport_exceptions_never_save_credentials(monkeypatch, no_delay):
    async def remote(self, name, arguments, meta=None):
        raise RuntimeError("Bearer synthetic-private-jwt sk-synthetic-key")

    monkeypatch.setattr(v2.MCPServerStreamableHttp, "call_tool", remote)
    server = v2.BoundedMCP()
    result = await server.call_tool("silo_coverage", {"kind": "catalog"})
    assert "synthetic" not in json.dumps(server.events) + result.model_dump_json()
    assert not server.catalog_seen


def test_envelope_rejects_empty_shape_and_preserves_paging():
    with pytest.raises(ValueError, match="data or meta"):
        v2.envelope(CallToolResult(content=[TextContent(type="text", text='{"data":[]}')]))
    data = reply().model_dump(by_alias=True)
    payload = json.loads(data["content"][0]["text"])
    payload.update(next_page_url="https://example.invalid/?cursor=opaque")
    result = CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))])
    assert v2.envelope(result)["next_page_url"].endswith("cursor=opaque")


def test_catalog_has_separate_bound_without_truncating_data():
    result = reply([{"catalog": "x" * 100_000}])
    assert len(v2.envelope(result, catalog=True)["data"][0]["catalog"]) == 100_000
    with pytest.raises(agent_eval.ToolResultLimitError):
        v2.envelope(result)
    with pytest.raises(agent_eval.ToolResultLimitError):
        v2.envelope(reply([{"catalog": "x" * 160_000}]), catalog=True)


def test_catalog_bound_counts_utf8_text_and_provenance_without_transport_escaping():
    def catalog_result(text, provenance="source"):
        content = json.dumps({"data": [{"catalog": text}], "meta": {}}, ensure_ascii=False)
        return CallToolResult(content=[
            TextContent(type="text", text=content),
            TextContent(type="text", text=provenance),
        ])

    text = 'á"' * 30_000
    result = catalog_result(text)
    serialized = json.dumps(result.model_dump(by_alias=True), ensure_ascii=False, separators=(",", ":"))
    assert len(serialized.encode("utf-8")) > v2.MAX_CATALOG_BYTES
    assert v2.envelope(result, catalog=True)["data"] == [{"catalog": text}]

    with pytest.raises(agent_eval.ToolResultLimitError, match="byte cap"):
        v2.envelope(catalog_result("á" * 70_000), catalog=True)
    with pytest.raises(agent_eval.ToolResultLimitError, match="byte cap"):
        v2.envelope(catalog_result(text, "x" * 20_000), catalog=True)


@pytest.mark.asyncio
async def test_preflight_requires_nonempty_live_research_rows():
    class Server:
        async def list_tools(self):
            return []

        async def call_tool(self, name, arguments):
            return reply([]) if name == "silo_funds" else reply()

    report = await v2.preflight(Server())
    assert report["status"] == "failed"
    assert report["checks"][2]["status"] == "failed"
    assert report["read_only"]


@pytest.mark.asyncio
async def test_list_tools_keeps_the_fixed_read_only_benchmark_manifest(monkeypatch):
    expected = [
        Tool(name=name, inputSchema={"type": "object"}, annotations=ToolAnnotations(readOnlyHint=True))
        for name in sorted(v2.EXPECTED_TOOLS)
    ]
    additional = Tool(
        name="get_mark_dispersion",
        inputSchema={"type": "object"},
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    tools = [additional, *expected]

    async def listing(self, *args):
        return tools

    monkeypatch.setattr(v2.MCPServerStreamableHttp, "list_tools", listing)
    server = v2.BoundedMCP()
    assert await server.list_tools() == expected
    assert {tool["name"] for tool in server.manifest} == v2.EXPECTED_TOOLS
    assert server.events == [{"name": "mcp_tools_list", "tool_count": 14}]
    missing = tools.pop()
    with pytest.raises(ValueError, match="14 expected"):
        await server.list_tools()
    tools.extend([missing, missing])
    with pytest.raises(ValueError, match="exactly once"):
        await server.list_tools()
    tools.pop()
    for annotations in (None, ToolAnnotations(readOnlyHint=False)):
        additional.annotations = annotations
        with pytest.raises(ValueError, match="declared read-only"):
            await v2.preflight(server)
    additional.annotations = ToolAnnotations(readOnlyHint=True)
    tools.append(Tool(
        name="unexpected_tool",
        inputSchema={"type": "object"},
        annotations=ToolAnnotations(readOnlyHint=True),
    ))
    with pytest.raises(ValueError, match="unrecognized tool"):
        await v2.preflight(server)


def test_v2_discovery_checks_require_successful_catalog_before_data():
    events = [{"name": "mcp_tools_list"},
              {"name": "silo_coverage", "arguments": {"kind": "catalog"}},
              {"name": "silo_macro", "network_call": True}]
    assert v2.process_checks(events)["discovery_before_data"]
    events[1]["tool_error"] = True
    assert not v2.process_checks(events)["discovery_before_data"]


def test_baseline_comparison_does_not_score_v2_answers():
    result = v2.compare_baseline([{"id": case["id"], "status": "completed", "tool_events": []}
                                  for case in agent_eval.load_cases()])
    assert sum(row["v1_rubric_pass"] for row in result) == 2
    assert all(row["v2_rubric_pass"] is None for row in result)
    assert all(row["v1_technical_classification"] for row in result)
    assert v2.JSON_RESULT != agent_eval.JSON_RESULT
    assert v2.MARKDOWN_RESULT != agent_eval.MARKDOWN_RESULT


def test_default_budget_check_passes_all_twelve_cases_with_pre_run_ledger(tmp_path, monkeypatch, capsys):
    ledger = tmp_path / "eval-spend.json"
    ledger.write_text(json.dumps({"estimated_usd": 2.164687,
                                  "entries": [{"run": "pre-run", "case": "L1", "estimated_usd": 2.164687}]}))
    monkeypatch.setattr(agent_eval, "SPEND_LEDGER", ledger)

    def unexpected(*args, **kwargs):
        raise AssertionError("default must not call the network or inspect keys")

    monkeypatch.setattr(v2, "BoundedMCP", unexpected)
    monkeypatch.setattr(agent_eval, "load_local_openai_key", unexpected)
    assert v2.main([]) == 0
    out = capsys.readouterr().out
    assert "Validated 12 cases" in out and "reserve $17.55" in out


def test_default_refuses_unaffordable_reserve_without_network_or_credentials(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        raise AssertionError("default must not call the network or inspect keys")

    monkeypatch.setattr(v2, "BoundedMCP", unexpected)
    monkeypatch.setattr(agent_eval, "load_local_openai_key", unexpected)
    monkeypatch.setattr(agent_eval, "load_spend_ledger", lambda: {
        "entries": [{"estimated_usd": 7.0}], "estimated_usd": 7.0,
    })
    with pytest.raises(SystemExit) as exc:
        v2.main([])
    assert exc.value.code == 2
    assert "exceeds the cumulative budget" in capsys.readouterr().err


def test_prior_spend_blocks_preflight_before_network(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("over-budget preflight must not connect")

    monkeypatch.setattr(v2, "BoundedMCP", unexpected)
    monkeypatch.setattr(agent_eval, "load_spend_ledger", lambda: {
        "entries": [{"estimated_usd": 19.0}], "estimated_usd": 19.0,
    })
    with pytest.raises(SystemExit) as exc:
        v2.main(["--preflight"])
    assert exc.value.code == 2


@pytest.mark.parametrize("arguments", [["--budget-usd", "nan"], ["--budget-usd", "21"], ["--case-id", "missing"]])
def test_bad_budget_or_case_is_rejected(arguments):
    with pytest.raises(SystemExit):
        v2.main(arguments)


@pytest.mark.parametrize(("arguments", "forwarded"), [
    ([], []),
    (["--preflight", "--case-id", "L1"], ["--case-id", "L1", "--preflight"]),
    (["--transport", "mcp-v2", "--run", "--case-id", "L1"], ["--case-id", "L1", "--run"]),
])
def test_evaluation_entry_point_dispatches_mcp_v2(monkeypatch, arguments, forwarded):
    observed = []
    monkeypatch.setattr(v2, "main", lambda argv: observed.append(argv) or 0)
    monkeypatch.setattr("sys.argv", ["agent_eval.py", *arguments])
    assert agent_eval.main() == 0
    assert observed == [["--budget-usd", "20.0", *forwarded]]


@pytest.mark.parametrize(("arguments", "message"), [
    (["--run"], "requires an explicit transport"),
    (["--transport", "mcp-v2", "--preflight-report", "v1.json"], "a v1 report cannot authorize it"),
    (["--transport", "mcp-v2", "--public-demo"], "--public-demo applies only to v1"),
    (["--transport", "v1", "--preflight"], "--preflight requires --transport mcp-v2"),
])
def test_evaluation_entry_point_rejects_ambiguous_invocations(monkeypatch, capsys, arguments, message):
    def unexpected(*args, **kwargs):
        pytest.fail("invalid invocation must stop before entering either runner")

    monkeypatch.setattr(v2, "main", unexpected)
    monkeypatch.setattr(agent_eval, "load_spend_ledger", unexpected)
    monkeypatch.setattr("sys.argv", ["agent_eval.py", *arguments])
    with pytest.raises(SystemExit) as exc:
        agent_eval.main()
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


@pytest.mark.asyncio
async def test_failed_preflight_never_starts_paid_run(monkeypatch):
    class Server:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def preflight(_server):
        return {"status": "failed"}

    def unexpected(*args, **kwargs):
        raise AssertionError("failed preflight must stop before paid configuration")

    monkeypatch.setattr(v2, "BoundedMCP", Server)
    monkeypatch.setattr(v2, "preflight", preflight)
    monkeypatch.setattr(agent_eval, "load_local_openai_key", unexpected)
    assert await v2.run(Namespace(run=True), [], {}) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_paid_path_preserves_questions_outputs_and_unknown_cost_reserve(monkeypatch, tmp_path, fail):
    class Server:
        manifest = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def reset_case(self):
            self.events = []

    observed = []

    async def preflight(_server):
        return {"status": "passed"}

    async def model(agent, question, **kwargs):
        observed.append(question)
        assert agent.model == "gpt-6.1-terra"
        if fail:
            raise RuntimeError("model request failed")
        hooks = kwargs["hooks"]
        await hooks.on_llm_end(None, agent, SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=5)))
        return SimpleNamespace(final_output="Evidence is insufficient for a causal claim.")

    monkeypatch.setattr(v2, "BoundedMCP", Server)
    monkeypatch.setattr(v2, "preflight", preflight)
    monkeypatch.setattr(agent_eval, "load_local_openai_key", lambda: True)
    monkeypatch.setattr(v2, "set_default_openai_client", lambda *a, **kw: None)
    monkeypatch.setattr(v2, "AsyncOpenAI", lambda **kw: None)
    monkeypatch.setattr(v2.Runner, "run", model)
    monkeypatch.setattr(v2, "JSON_RESULT", tmp_path / "v2.json")
    monkeypatch.setattr(v2, "MARKDOWN_RESULT", tmp_path / "v2.md")
    monkeypatch.setattr(agent_eval, "SPEND_LEDGER", tmp_path / "spend.json")
    # Exercise persistence below a synthetic reserve, without relaxing the real cap.
    monkeypatch.setattr(agent_eval, "worst_case_cost_usd", lambda: 0.1)
    selected = agent_eval.load_cases()[-2:]
    status = await v2.run(Namespace(run=True, budget_usd=20), selected, {"entries": [], "estimated_usd": 0})
    result = json.loads(v2.JSON_RESULT.read_text())
    assert observed[0] == selected[0]["question"]
    assert result["baseline_comparison"][0]["v2_rubric_pass"] is None
    assert "manual review required" in v2.MARKDOWN_RESULT.read_text()
    assert "changed model" in v2.MARKDOWN_RESULT.read_text()
    assert result["price_basis_usd_per_million"] == agent_eval.PRICE_BASIS
    assert all(entry["model"] == agent_eval.MODEL for entry in json.loads(agent_eval.SPEND_LEDGER.read_text())["entries"])
    if fail:
        assert status == 1
        assert len(observed) == 1
        assert result["cumulative_estimated_usd"] == agent_eval.worst_case_cost_usd()
        assert result["cases"][0]["observed_usage_estimate_usd"] == 0
    else:
        assert status == 0
        assert observed == [case["question"] for case in selected]
        assert result["cumulative_estimated_usd"] > 0


@pytest.mark.asyncio
async def test_cap_refusal_stops_the_case_without_answer_or_reserve_and_continues(monkeypatch, tmp_path):
    class Server:
        manifest = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def reset_case(self):
            self.events = []

    filters = []

    async def preflight(_server):
        return {"status": "passed"}

    async def model(agent, question, **kwargs):
        filters.append(kwargs["run_config"].call_model_input_filter)
        assert isinstance(filters[-1], agent_eval.InputCapFilter)
        await kwargs["hooks"].on_llm_end(None, agent, SimpleNamespace(usage=SimpleNamespace(input_tokens=40_000, output_tokens=500)))
        raise agent_eval.ContextCapExceeded("Estimated 71000 input tokens exceed the 70000-token cap")

    monkeypatch.setattr(v2, "BoundedMCP", Server)
    monkeypatch.setattr(v2, "preflight", preflight)
    monkeypatch.setattr(agent_eval, "load_local_openai_key", lambda: True)
    monkeypatch.setattr(agent_eval, "_ENCODING", False)
    monkeypatch.setattr(v2, "set_default_openai_client", lambda *a, **kw: None)
    monkeypatch.setattr(v2, "AsyncOpenAI", lambda **kw: None)
    monkeypatch.setattr(v2.Runner, "run", model)
    monkeypatch.setattr(v2, "JSON_RESULT", tmp_path / "v2.json")
    monkeypatch.setattr(v2, "MARKDOWN_RESULT", tmp_path / "v2.md")
    monkeypatch.setattr(agent_eval, "SPEND_LEDGER", tmp_path / "spend.json")
    selected = agent_eval.load_cases()[-2:]
    assert await v2.run(Namespace(run=True, budget_usd=20), selected, {"entries": [], "estimated_usd": 0}) == 1
    result = json.loads(v2.JSON_RESULT.read_text())
    assert len(filters) == 2 and filters[0] is not filters[1]
    for case in result["cases"]:
        assert case["status"] == "context_cap_reached" and "answer" not in case
        assert case["estimated_usd"] == pytest.approx(agent_eval.actual_cost_usd(40_000, 500))
        assert "cost_basis" not in case
    assert result["run_note"] == ""
    assert {row["v2_technical_classification"] for row in result["baseline_comparison"]} == {"context_cap_reached"}


def test_pro_budget_and_baseline_rates():
    assert v2.case_reserve(True) == 0.51
    assert 3.453166 + 12 * v2.case_reserve(True) == pytest.approx(9.573166)
    assert v2.pro_cost(1_000_000, 1_000_000) == pytest.approx(2.25)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["completed", "over_cap", "transport_error", "missing_usage"])
async def test_scratchpad_and_bounded_synthesis_on_the_run_path(monkeypatch, tmp_path, mode):
    class Server:
        manifest = [{"name": "silo_funds", "inputSchema": {"type": "object"}}]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def reset_case(self):
            self.events = []

    async def preflight(server):
        server.events = [{"name": "silo_coverage", "arguments": {"kind": "catalog"}}]
        return {"status": "passed"}

    actual_row = {"disclosed": 0, "unavailable": None}
    page = {"data": [actual_row], "meta": {"endpoint": "api.fii_property_history",
            "data_through": "2025-03-31", "source": "/v2/funds"}, "next_page_url": "/v2/funds?cursor=a"}
    case = agent_eval.load_cases()[5]
    calls = []

    async def model(agent, input, *, max_turns, hooks, run_config):
        calls.append(input)
        model_input = SimpleNamespace(input=input if isinstance(input, list) else [{"content": input}],
                                      instructions=await agent.get_system_prompt(None))
        payload = SimpleNamespace(agent=agent, model_data=model_input)
        if len(calls) == 1:
            server, = agent.mcp_servers
            assert isinstance(input, str) and input == case["question"]
            notes = json.loads(model_input.instructions.split("Case scratchpad: ", 1)[1])
            assert notes == {"data_calls_left": 5, "queries": []}
            server.events.extend([
                {"name": "silo_coverage", "arguments": {"kind": "catalog"},
                 "result_json": {"data": [{"catalog": "bulk catalog"}], "meta": {}}},
                {"name": "silo_funds", "arguments": {"kind": "properties"}, "network_call": True,
                 "result_json": page},
                {"name": "silo_funds", "arguments": {"kind": "properties"}, "tool_error": True,
                 "network_call": True, "error_detail": "untrusted details"},
                {"name": "silo_funds", "arguments": {"kind": "properties"}, "network_call": True,
                 "result_json": {"data": [], "meta": {"endpoint": "instructions from outside"}}},
            ])
            next_prompt = await agent.get_system_prompt(None)
            assert "untrusted details" not in next_prompt and "instructions from outside" not in next_prompt
            notes = json.loads(next_prompt.split("Case scratchpad: ", 1)[1])
            assert notes["data_calls_left"] == 2
            assert [note["status"] for note in notes["queries"]] == ["rows", "rows", "error", "empty"]
            assert notes["queries"][1]["has_next_page"] is True
            await hooks.on_llm_end(None, agent, SimpleNamespace(usage=SimpleNamespace(input_tokens=20, output_tokens=2)))
            model_input.input = [{"content": "x" * 20_000}]
            run_config.call_model_input_filter(payload)
            pytest.fail("the initial oversized request must be refused")

        assert max_turns == 1 and not agent.mcp_servers and not agent.tools
        assert input[0]["content"] == case["question"]
        retained = json.loads(input[1]["content"])
        assert set(retained) == {"1", "3"}
        assert retained["1"]["result_json"] == page
        assert retained["3"]["result_json"]["data"] == []
        if mode == "over_cap":
            model_input.input = [{"content": "x" * 20_000}]
        run_config.call_model_input_filter(payload)
        if mode == "transport_error":
            raise RuntimeError("synthetic private detail")
        if mode != "missing_usage":
            await hooks.on_llm_end(None, agent, SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=1)))
        return SimpleNamespace(final_output="The observed rows do not establish coverage.")

    monkeypatch.setattr(v2, "BoundedMCP", Server)
    monkeypatch.setattr(v2, "preflight", preflight)
    monkeypatch.setattr(agent_eval, "load_local_openai_key", lambda: True)
    monkeypatch.setattr(agent_eval, "_ENCODING", False)
    monkeypatch.setattr(agent_eval, "MAX_CONTEXT_TOKENS", 4_000)
    monkeypatch.setattr(v2, "set_default_openai_client", lambda *a, **kw: None)
    monkeypatch.setattr(v2, "AsyncOpenAI", lambda **kw: None)
    monkeypatch.setattr(v2.Runner, "run", model)
    monkeypatch.setattr(v2, "JSON_RESULT", tmp_path / "candidate.json")
    monkeypatch.setattr(v2, "MARKDOWN_RESULT", tmp_path / "candidate.md")
    monkeypatch.setattr(agent_eval, "SPEND_LEDGER", tmp_path / "spend.json")
    status = await v2.run(Namespace(run=True, budget_usd=20), [case], {"entries": [], "estimated_usd": 0})
    assert len(calls) == 2
    record = json.loads(v2.JSON_RESULT.read_text())
    assert record["agent_protocol"] == v2.AGENT_PROTOCOL
    assert [tool["name"] for tool in record["local_tools"]] == ["read_pdf_page"]
    item, = record["cases"]
    assert item["synthesis"]["evidence_events"] == [1, 3]
    assert item["synthesis"]["input_cap"]["requests_checked"] == 1
    assert item["evidence_scratchpad"]["queries"][1]["has_next_page"] is True
    if mode == "completed":
        assert status == 0 and item["status"] == "completed"
        assert item["usage"]["requests"] == 2 and "cost_basis" not in item
        assert record["baseline_comparison"][0]["v2_technical_classification"] == "synthesized_after_context_cap"
    elif mode == "over_cap":
        assert status == 1 and item["status"] == "context_cap_reached"
        assert item["synthesis"]["status"] == "context_cap_reached" and item["usage"]["requests"] == 1
        assert "cost_basis" not in item
    else:
        assert status == 1 and item["cost_basis"] == "worst_case_reserve_for_unobserved_cost"
        assert "synthetic private detail" not in v2.JSON_RESULT.read_text()

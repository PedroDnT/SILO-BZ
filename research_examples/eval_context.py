"""Offline context comparison for the recorded Q5/Q9 interruptions."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from agents import RunContextWrapper
from agents.items import ItemHelpers
from agents.mcp import MCPServerStreamableHttp, MCPUtil
from mcp.types import CallToolResult, TextContent, Tool
from openai.types.responses import ResponseFunctionToolCall

from research_examples import agent_eval as baseline
from research_examples import mcp_v2_eval

CONTEXT_PROFILES = ("baseline", "compact-json")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Ambiguous duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"Nonfinite JSON number: {value}")


def compact_json_text(text: str) -> str:
    """Remove insignificant whitespace from strict JSON, or return it unchanged.

    Validation rejects duplicate keys and nonstandard nonfinite values. Number
    tokens stay strings during validation, avoiding conversion of ``1e400`` to
    infinity or limits on long integer literals. The lexical pass preserves
    original numeric precision, escape sequences,
    key order and string contents. Invalid or ambiguous JSON is never repaired.
    """
    try:
        json.loads(text, object_pairs_hook=_unique_object,
                   parse_float=str, parse_int=str, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return text
    output: list[str] = []
    in_string = False
    escaped = False
    for character in text:
        if in_string:
            output.append(character)
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
        elif character == '"':
            in_string = True
            output.append(character)
        elif character not in " \t\r\n":
            output.append(character)
    return "".join(output)


def transform_mcp_result(result: CallToolResult, profile: str) -> CallToolResult:
    if profile == "baseline":
        return result
    if profile != "compact-json":
        raise ValueError(f"Unknown context profile: {profile}")
    blocks = [
        block.model_copy(update={"text": compact_json_text(block.text)})
        if block.type == "text" else block
        for block in result.content
    ]
    return result.model_copy(update={"content": blocks})


class OfflineMCP(MCPServerStreamableHttp):
    """The SDK consumes the supplied MCP result without opening a connection."""

    def __init__(self, result: CallToolResult) -> None:
        super().__init__(params={"url": "https://example.invalid"})
        self.result = result

    async def call_tool(self, tool_name, arguments, meta=None):
        return self.result


async def compare_profiles(record: dict, reconstructed: dict | None = None) -> dict:
    """Compare the same reconstructed inputs at the original estimator's boundary."""
    manifest = record["mcp_tools"]
    models = {tool["name"]: Tool.model_validate(tool) for tool in manifest}
    agent = SimpleNamespace(tools=[], mcp_servers=[SimpleNamespace(manifest=manifest)])
    schemas = baseline.tool_schemas(agent)
    instructions = mcp_v2_eval.INSTRUCTIONS
    if (record["input_cap"]["tokens"] != baseline.MAX_CONTEXT_TOKENS
            or record["input_cap"]["estimator"] != baseline.token_estimator()):
        raise ValueError("Use the historical tokenizer and input cap")
    output = {
        "scope": "Reconstructed request prefix, without model transcripts",
        "mcp_scope": ("Reconstructed gateway, provenance and cursor text blocks" if reconstructed is not None
                      else "Reconstructed first MCP text block from the logged gateway envelope"),
        "estimator": baseline.token_estimator(),
        "instructions_tokens": baseline.estimate_tokens(instructions),
        "schema_tokens": baseline.estimate_tokens(baseline._json(schemas)),
        "cases": {},
    }
    for case in record["cases"]:
        case_id = case["id"]
        if case_id not in {"Q5", "Q9"}:
            continue
        events = [event for event in case["tool_events"] if "result_json" in event]
        replayed = None if reconstructed is None else reconstructed[case_id]
        if replayed is not None and len(replayed) != len(events):
            raise ValueError(f"Reconstructed response count differs for {case_id}")
        summaries = {}
        for profile in CONTEXT_PROFILES:
            items = [{"role": "user", "content": case["question"]}]
            results = []
            cap = baseline.InputCapFilter()
            for index, event in enumerate(events, 1):
                logged = event["result_json"]
                raw = (CallToolResult(content=[TextContent(type="text", text=baseline._json(logged))])
                       if replayed is None else CallToolResult.model_validate(replayed[index - 1]))
                result = transform_mcp_result(raw, profile)
                if json.loads(result.content[0].text) != logged:
                    raise ValueError(f"Reconstructed or transformed envelope differs for {case_id}/{index}")
                call = ResponseFunctionToolCall(type="function_call", name=event["name"],
                                                arguments=baseline._json(event["arguments"]),
                                                call_id=f"call_{index}")
                tool_output = await MCPUtil.invoke_mcp_tool(OfflineMCP(result), models[event["name"]],
                                                           RunContextWrapper(context=None), call.arguments)
                item = ItemHelpers.tool_call_output_item(call, tool_output)
                items.extend((call.model_dump(exclude_none=True), item))
                data = SimpleNamespace(agent=agent, model_data=SimpleNamespace(input=items,
                                                                              instructions=instructions))
                try:
                    cap(data)
                except baseline.ContextCapExceeded:
                    decision = "refused"
                else:
                    decision = "allowed"
                results.append({
                    "name": event["name"],
                    "rows": len(logged["data"]),
                    "paginated": bool(logged.get("next_page_url")),
                    "mcp_text_tokens": sum(baseline.estimate_tokens(block.text) for block in result.content),
                    "sdk_output_item_tokens": sum(baseline.estimate_tokens(text)
                                                  for text in baseline._strings(item)),
                    "estimated_prefix_tokens": cap.largest_estimate,
                    "decision": decision,
                })
            summaries[profile] = results
        output["cases"][case_id] = {"observed": case["input_cap"], "reconstructed": summaries}
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("historical_results", type=Path)
    parser.add_argument("--mcp-fixture", type=Path,
                        help="JSON object keyed by case ID, with reconstructed MCP results in event order")
    args = parser.parse_args()
    record = json.loads(args.historical_results.read_text())
    reconstructed = json.loads(args.mcp_fixture.read_text()) if args.mcp_fixture else None
    print(json.dumps(asyncio.run(compare_profiles(record, reconstructed)), indent=2))


if __name__ == "__main__":
    main()

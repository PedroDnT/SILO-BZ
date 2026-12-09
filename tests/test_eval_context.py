"""Offline controls for the context comparison, with no model or MCP requests."""

import json
from decimal import Decimal

import pytest
from mcp.types import CallToolResult

from research_examples import agent_eval as baseline
from research_examples import eval_context


@pytest.mark.parametrize("raw", [
    '{ "a": 1, "a": 2 }',
    '{ "a": NaN }',
    '{ "a": }',
    ' provenance text with significant spaces ',
])
def test_ambiguous_or_non_json_text_is_unchanged(raw):
    assert eval_context.compact_json_text(raw) == raw


def test_compaction_only_removes_whitespace_outside_strings():
    text = r''' { "data": [ { "value": 1.234567890123456789, "missing": null,
        "zero": -0.0, "cnpj": "001", "large": 1e400, "escape": "\u0041" } ],
        "meta": { "unit": "R$", "source": "file one" },
        "next_page_url": "https://example.invalid/?cursor=a b" } '''
    raw = CallToolResult.model_validate({
        "content": [
            {"type": "text", "text": text, "annotations": {"audience": ["assistant"]}},
            {"type": "text", "text": "provenance: file one"},
            {"type": "text", "text": 'More rows remain. Call again with {"cursor": "a b"}.'},
            {"type": "image", "data": "YWJj", "mimeType": "image/png"},
        ],
        "structuredContent": {"stamp": [0, None]},
        "_meta": {"trace": "trace-1"},
    })
    original = raw.model_dump(by_alias=True)
    compact = eval_context.transform_mcp_result(raw, "compact-json")
    assert eval_context.transform_mcp_result(raw, "baseline") is raw
    assert raw.model_dump(by_alias=True) == original
    assert compact.content[0].text == (
        r'{"data":[{"value":1.234567890123456789,"missing":null,"zero":-0.0,'
        r'"cnpj":"001","large":1e400,"escape":"\u0041"}],'
        r'"meta":{"unit":"R$","source":"file one"},'
        r'"next_page_url":"https://example.invalid/?cursor=a b"}'
    )
    assert json.loads(compact.content[0].text, parse_float=Decimal) == json.loads(text, parse_float=Decimal)
    expected = original.copy()
    expected["content"] = [dict(original["content"][0], text=compact.content[0].text), *original["content"][1:]]
    assert compact.model_dump(by_alias=True) == expected


@pytest.mark.parametrize("padding", ["", " " * 5_000])
async def test_profile_changes_cap_only_when_captured_mcp_text_has_whitespace(monkeypatch, padding):
    monkeypatch.setattr(baseline, "_ENCODING", False)
    monkeypatch.setattr(baseline, "MAX_CONTEXT_TOKENS", 2_000)
    envelope = {"data": [{"value": 0}], "meta": {"source": "a filing"}, "next_page_url": "https://example.invalid/?cursor=1"}
    text = baseline._json(envelope).replace(',"meta"', f',{padding}"meta"')
    history = {
        "input_cap": {"tokens": 2_000, "estimator": "characters/2"},
        "mcp_tools": [{"name": "silo_funds", "description": "Fund filings", "inputSchema": {"type": "object"}}],
        "cases": [{"id": "Q5", "question": "Which value was filed?", "input_cap": {},
                   "tool_events": [{"name": "silo_funds", "arguments": {}, "result_json": envelope}]}],
    }
    fixture = {"Q5": [{"content": [
        {"type": "text", "text": text},
        {"type": "text", "text": "provenance: a filing"},
        {"type": "text", "text": 'More rows exist. Call again with {"cursor": "1"}.'},
    ]}]}
    result = await eval_context.compare_profiles(history, fixture)
    profiles = result["cases"]["Q5"]["reconstructed"]
    plain = profiles["baseline"][0]
    compact = profiles["compact-json"][0]
    assert plain["rows"] == compact["rows"] == 1
    assert plain["paginated"] is compact["paginated"] is True
    assert compact["decision"] == "allowed"
    assert compact["sdk_output_item_tokens"] > compact["mcp_text_tokens"]
    if padding:
        assert plain["decision"] == "refused"
        assert plain["estimated_prefix_tokens"] > 2_000 >= compact["estimated_prefix_tokens"]
    else:
        assert plain == compact

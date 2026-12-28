"""Run the Sentinel reader offline through the real SDK and a synthetic gateway."""

import json
from pathlib import Path

import httpx
import pytest

from scripts import sentinel_coverage as reader

ROOT = Path(__file__).resolve().parents[1]
BASE = reader.DEFAULT_BASE + "/coverage/"
ROW = {"dataset": "alpha", "source": "files", "newest_period": None, "landed_at": None}
SECOND = dict(ROW, dataset="beta", newest_period="2026-11-01", landed_at="2026-12-24T07:00:00Z")
NEXT = BASE + "freshness?cursor=opaque&details=true"


def page(kind, rows, **more):
    meta = {"resource": "coverage", "kind": kind, "tier": "anonymous"}
    return {"data": rows, "meta": meta, **more}


@pytest.fixture
def gateway(monkeypatch):
    replies = [
        page("catalog", [{"research": {"alpha": {}, "beta": {}}}]),
        page("freshness", [dict(ROW, data_through="2026-12-01")], next_page_url=NEXT),
        page("freshness", [SECOND]),
    ]
    calls = []

    def respond(req):
        assert req.method == "GET" and not req.content
        assert not {"apikey", "authorization"} & set(req.headers)
        assert req.headers["accept"] == "application/json"
        calls.append(str(req.url))
        body = replies[len(calls) - 1]
        if isinstance(body, Exception):
            raise body
        if isinstance(body, httpx.Response):
            return body
        return httpx.Response(200, json=body)

    monkeypatch.setenv("SILO_TOKEN", "must-never-travel")
    monkeypatch.setenv("SILO_URL", "https://untrusted.invalid")
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    return replies, calls


def test_prompt_uses_reader_without_legacy_setup():
    prompt = (ROOT / ".claude/agents/sentinel.md").read_text()
    assert "python -B -m scripts.sentinel_coverage" in prompt
    for legacy in ("quickstart.mdx", "/rest/v1", "/rpc/", "SILO_ANON_KEY"):
        assert legacy not in prompt
    assert "BEGIN READ ONLY" in prompt and "at most one GitHub" in prompt


def test_collects_all_pages_and_preserves_nulls(gateway, capsys):
    _, calls = gateway
    assert reader.main() == 0
    assert calls == [BASE + "catalog?details=true", BASE + "freshness?details=true", NEXT]
    assert json.loads(capsys.readouterr().out) == [ROW, SECOND]


@pytest.mark.parametrize("problem", [
    "forbidden", "throttle", "timeout", "redirect", "malformed", "missing_page",
    "duplicate", "empty_catalog", "missing_field", "wrong_kind", "wrong_tier",
    "partial", "tier_cap_reached", "foreign", "loop", "page_budget",
    "wrong_first_route", "empty_cursor", "empty_middle",
])
def test_unknown_never_prints_rows_cursors_or_error_bodies(problem, gateway, capsys):
    replies, calls = gateway
    if problem in ("forbidden", "throttle", "redirect"):
        code = {"forbidden": 403, "throttle": 429, "redirect": 302}[problem]
        replies[2] = httpx.Response(code, text="private", headers={"Location": "https://untrusted.invalid"})
    elif problem == "timeout":
        replies[2] = httpx.ReadTimeout("private")
    elif problem == "malformed":
        replies[2] = httpx.Response(200, text="private")
    elif problem == "missing_page":
        del replies[1]["next_page_url"]
    elif problem == "duplicate":
        replies[2]["data"].append(ROW)
    elif problem == "empty_catalog":
        replies[0]["data"] = []
    elif problem == "missing_field":
        del replies[1]["data"][0]["newest_period"]
    elif problem == "wrong_kind":
        replies[0]["meta"]["kind"] = "freshness"
    elif problem == "wrong_first_route":
        replies[1]["meta"]["resource"] = "other"
    elif problem == "empty_cursor":
        replies[2]["next_page_url"] = ""
    elif problem == "empty_middle":
        replies.insert(2, page("freshness", [], next_page_url=NEXT.replace("opaque", "opaque2")))
    elif problem == "wrong_tier":
        replies[0]["meta"]["tier"] = "pro"
    elif problem in ("partial", "tier_cap_reached"):
        replies[1]["meta"][problem] = True
    elif problem == "foreign":
        replies[1]["next_page_url"] = "https://untrusted.invalid/cursor"
    elif problem == "loop":
        replies[2]["next_page_url"] = NEXT
    elif problem == "page_budget":
        replies[2:] = [page("freshness", [SECOND], next_page_url=NEXT.replace("opaque", "opaque" + str(n))) for n in range(4)]
    assert reader.main() == 1
    out, err = capsys.readouterr()
    assert not out and "Check C unknown" in err
    assert "private" not in err and "opaque" not in err
    assert all(url.startswith(BASE) for url in calls)
    if problem == "page_budget":
        assert len(calls) == 6

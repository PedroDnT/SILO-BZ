"""Offline: scripts/smoke_api_v2.py has one valid case for every v2 operation."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("smoke_api_v2", ROOT / "scripts/smoke_api_v2.py")
smoke = importlib.util.module_from_spec(spec)
sys.modules["smoke_api_v2"] = smoke  # dataclasses look the module up
spec.loader.exec_module(smoke)


def test_every_operation_has_a_valid_case():
    assert smoke.check_cases(smoke.load_operations()) == []


def test_check_cases_names_a_missing_operation():
    ops = smoke.load_operations() + [{"path": "/new/kind", "method": "GET", "parameters": [], "body": []}]
    assert "/new/kind: operation has no case in CASES" in smoke.check_cases(ops)


def _judge(status, payload, case=None, tier=None, token=False, limit="10"):
    headers = {"ratelimit-limit": limit} if limit else {}
    return smoke.judge(status, headers, json.dumps(payload).encode(), case or smoke.Case(), tier, token)


def test_judge_passes_a_good_anonymous_answer():
    assert _judge(200, {"data": [{"a": 1}], "meta": {"tier": "anonymous"}}) == ([], 1, "anonymous")


@pytest.mark.parametrize("status,payload,kwargs,problem", [
    (504, {"error": {"code": "timeout", "message": "x"}}, {}, "HTTP 504 timeout"),
    (200, {"data": [], "meta": {"tier": "anonymous"}}, {}, "no rows"),
    (200, {"data": [{}], "meta": {"tier": "anonymous"}}, {"limit": ""}, "RateLimit-Limit"),
    (200, {"data": [{}], "meta": {"tier": "anonymous"}}, {"token": True}, "token sent but tier"),
    (200, {"data": [{}], "meta": {"tier": "free"}}, {"token": True, "tier": "pro"}, "expected 'pro'"),
])
def test_judge_reports_problems(status, payload, kwargs, problem):
    problems, _, _ = _judge(status, payload, **kwargs)
    assert any(problem in p for p in problems), problems


def test_empty_ok_case_accepts_no_rows():
    assert _judge(200, {"data": [], "meta": {"tier": "anonymous"}}, case=smoke.Case(empty_ok=True))[0] == []


def test_signed_in_only_resource_must_refuse_anonymous():
    refused = json.dumps({"error": {"code": "forbidden_for_tier"}}).encode()
    assert smoke.judge(403, {}, refused, smoke.Case(), None, False, signed_in_only=True)[0] == []
    served = json.dumps({"data": [{}], "meta": {"tier": "anonymous"}}).encode()
    assert smoke.judge(200, {}, served, smoke.Case(), None, False, signed_in_only=True)[0]


@pytest.mark.parametrize("argv, message", [
    (["--only", "/search/company", "--expect-tier", "signed_in"], "--expect-tier requires SILO_TOKEN"),
    (["--only", "/search/company", "--expect-tier", "pro"], "--expect-tier requires SILO_TOKEN"),
    (["--only", "/search/company", "--expect-tier", ""], "invalid choice"),
    (["--only", "/unregistered-operation"], "--only did not match any API v2 operation"),
])
def test_live_check_rejects_missing_inputs_before_sending_requests(argv, message, monkeypatch, capsys):
    monkeypatch.delenv("SILO_TOKEN", raising=False)

    def unexpected_call(*args, **kwargs):
        pytest.fail("invalid smoke check made a request")

    monkeypatch.setattr(smoke, "call", unexpected_call)
    with pytest.raises(SystemExit) as exc:
        smoke.main(argv)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


def test_list_can_show_a_signed_in_probe_without_a_token(monkeypatch, capsys):
    monkeypatch.delenv("SILO_TOKEN", raising=False)
    assert smoke.main(["--list", "--only", "/search/company", "--expect-tier", "pro"]) == 0
    assert "/search/company?" in capsys.readouterr().out


def test_daily_probes_do_not_age_out_of_the_anonymous_window():
    from datetime import date

    for path, case in smoke.CASES.items():
        if "from" not in case.params or path in ("/macro/inflation", "/macro/inflation-items"):
            continue
        start = date.fromisoformat(case.params["from"])
        end = date.fromisoformat(case.params["to"])
        assert 0 <= (end - start).days <= 89, path


def test_session_cases_match_the_signed_contract_and_never_send_query_limits(monkeypatch, capsys):
    specs = json.loads(smoke.SIGNED_READS.read_text())
    monkeypatch.delenv("SILO_TOKEN", raising=False)
    assert smoke.main(["--list", "--scope", "session"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(specs)
    for line in lines:
        method, url, body = line.split(maxsplit=2)
        assert method == "POST" and "?" not in url
        spec = specs[url.removeprefix(smoke.DEFAULT_BASE + "/")]
        assert set(spec["required"]) <= set(json.loads(body)) <= set(spec["fields"])
    assert smoke.main(["--list", "--scope", "all"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == len(specs) + len(json.loads(smoke.OPERATIONS.read_text()))


@pytest.mark.parametrize("tier", [None, "signed_in", "pro"])
def test_session_smoke_checks_status_tier_and_routing(tier, monkeypatch, capsys):
    calls = []
    specs = json.loads(smoke.SIGNED_READS.read_text())

    def send(url, method, body, token, timeout, retries):
        path = url.removeprefix(smoke.DEFAULT_BASE)
        endpoint = specs[path[1:]]["endpoint"]
        calls.append(path)
        assert method == "POST" and body
        if tier is None:
            assert token is None
            return 401, {}, b'{"error":{"code":"unauthorized"}}', 0
        assert token == "private-credential"
        meta = {"tier": tier, "source": "/v2" + path, "endpoint": "api." + endpoint}
        envelope = {"data": [{"row": "private-data"}], "meta": meta}
        return 200, {"ratelimit-limit": "30"}, json.dumps(envelope).encode(), 0

    monkeypatch.setattr(smoke, "call", send)
    monkeypatch.delenv("SILO_TOKEN", raising=False)
    args = ["--scope", "session"]
    if tier:
        monkeypatch.setenv("SILO_TOKEN", "private-credential")
        args += ["--expect-tier", tier]
    assert smoke.main(args) == 0
    assert set(calls) == {"/" + path for path in specs}
    assert "private-" not in capsys.readouterr().out


@pytest.mark.parametrize("status,payload,token", [
    (403, {"error": {"code": "forbidden_for_tier"}}, False),
    (401, {"error": {"code": "other"}}, False),
    (200, {"data": [{"value": 1}], "meta": {"tier": "anonymous"}}, False),
    (200, {"data": [{"value": 1}], "meta": {"tier": "signed_in", "endpoint": "api.other"}}, True),
    (200, {"data": [{}], "meta": {"tier": "pro"}}, True),
    (401, {"error": {"code": "unauthorized"}}, True),
])
def test_user_only_calls_fail_on_wrong_gate_or_envelope(status, payload, token, monkeypatch):
    monkeypatch.setenv("SILO_TOKEN", "private-credential" if token else "")
    monkeypatch.setattr(smoke, "call", lambda *args: (
        status, {"ratelimit-limit": "30"}, json.dumps(payload).encode(), 0
    ))
    assert smoke.main(["--scope", "session", "--only", "/portfolio/credit-returns"]) == 1


def test_new_required_signed_field_cannot_be_skipped():
    ops = smoke.load_operations()
    op = next(o for o in ops if o["path"] == "/funds/class-statistics")
    op["required"] = ["level", "metric"]
    assert any("required body field metric" in error for error in smoke.check_cases(ops))


def test_smoke_redirect_stops_before_forwarding_authorization(monkeypatch):
    import io
    import urllib.request

    seen = []

    def redirect(self, request):
        seen.append(request.host)
        response = urllib.request.addinfourl(io.BytesIO(b""), {"location": "https://other.invalid/"},
                                            request.full_url, 302)
        response.msg = "Found"
        return response

    # Keep this offline test independent of the host proxy configuration.
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", redirect)
    status, *_ = smoke.call("https://gateway.invalid/route", "POST", {}, "private", 5, 0)
    assert status == 302 and seen == ["gateway.invalid"]


def test_wrong_session_identity_is_rejected_even_without_an_expected_tier():
    problems, _, _ = _judge(200, {"data": [{"ok": True}], "meta": {}}, token=True)
    assert any("token sent but tier" in p for p in problems)


def test_default_scope_keeps_the_standard_inventory(capsys):
    assert smoke.main(["--list"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == len(json.loads(smoke.OPERATIONS.read_text()))

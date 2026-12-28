"""Offline: scripts/smoke_api_v2.py has one valid case for every v2 operation."""

import importlib.util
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
    import json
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
    import json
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

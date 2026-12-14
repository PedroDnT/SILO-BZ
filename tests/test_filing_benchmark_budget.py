import httpx
import pytest

from src.pipeline.filing_benchmark_budget import (
    CAPS,
    DECISIONS,
    RESPONSES,
    BenchmarkUnavailable,
    BudgetExceeded,
    MeteredOpenAI,
    usage_cost,
)


def inference(model="gpt-6-luna"):
    return {"model": model, "input": "Votação", "max_output_tokens": 10}


def answer():
    return {
        "usage": {
            "input_tokens": 88,
            "input_tokens_details": {"cached_tokens": 3, "cache_write_tokens": 5},
            "output_tokens": 7,
        }
    }


def client_for(handler):
    return httpx.Client(
        base_url="https://example.test", transport=httpx.MockTransport(handler)
    )


def test_provider_usage_and_replay_across_workers_and_phases(tmp_path):
    paths = []

    def reply(request):
        path = request.url.path
        paths.append(path)
        return httpx.Response(
            200,
            json={"input_tokens": 88} if path.endswith("input_tokens") else answer(),
        )

    with client_for(reply) as client:
        for phase in ["calibration", "holdout"]:
            transport = MeteredOpenAI(tmp_path, phase, client)
            assert transport(RESPONSES, inference()) == answer()
            rows = transport.summary()
            assert len(rows) == 1
            assert rows[0]["metered_usd"] == pytest.approx(
                (8000 + 30 + 1250 + 3500) / 1e9
            )
            assert rows[0]["phase"] == "calibration"
            transport.close()
        assert paths == [RESPONSES + "/input_tokens", RESPONSES]


def test_pending_charge_prevents_overspend_in_other_worker(tmp_path, monkeypatch):
    monkeypatch.setitem(CAPS, "calibration", 30_000)
    paths = []

    def reply(request):
        paths.append(request.url.path)
        if request.url.path.endswith("input_tokens"):
            return httpx.Response(200, json={"input_tokens": 100})
        with pytest.raises(BudgetExceeded):
            worker(RESPONSES, {**inference(), "input": "different document"})
        return httpx.Response(200, json=answer())

    with client_for(reply) as client:
        owner = MeteredOpenAI(tmp_path, "calibration", client)
        worker = MeteredOpenAI(tmp_path, "calibration", client)
        owner(RESPONSES, inference())
        assert paths.count(RESPONSES) == 1
        assert worker.summary()[0]["state"] == "ok"
        owner.close()
        worker.close()


@pytest.mark.parametrize(
    "result", [httpx.Response(503), httpx.Response(200, json={"usage": {}})]
)
def test_uncertain_charge_survives_restart(tmp_path, result):
    with client_for(lambda req: result) as client:
        p = {
            "model": "gpt-6-luna",
            "input": "Assembleia",
            "questions": [{"type": "choice"}],
        }
        first = MeteredOpenAI(tmp_path, "holdout", client)
        with pytest.raises((BenchmarkUnavailable, KeyError)):
            first(DECISIONS, p)
        first.close()
        second = MeteredOpenAI(tmp_path, "holdout", client)
        with pytest.raises(BenchmarkUnavailable, match="uncertain charge"):
            second(DECISIONS, p)
        assert second.summary()[0]["budget_consumed_usd"] > 0
        second.close()


def test_refusals_are_unbilled_and_retryable(tmp_path):
    paths = []

    def reject(request):
        paths.append(request.url.path)
        return httpx.Response(401)

    with client_for(reject) as client:
        meter = MeteredOpenAI(tmp_path, "calibration", client)
        with pytest.raises(BenchmarkUnavailable, match="inference not submitted"):
            meter(RESPONSES, inference())
        for _ in range(2):
            with pytest.raises(BenchmarkUnavailable, match="401"):
                meter(
                    DECISIONS, {"model": "gpt-6-luna", "input": "ata", "questions": []}
                )
        assert paths == [RESPONSES + "/input_tokens", DECISIONS, DECISIONS]
        assert meter.summary()[0]["budget_consumed_usd"] == 0
        meter.close()


def test_unsupported_context_and_price_bounds(tmp_path):
    with client_for(
        lambda req: httpx.Response(200, json={"input_tokens": 272001})
    ) as client:
        meter = MeteredOpenAI(tmp_path, "holdout", client)
        with pytest.raises(BudgetExceeded, match="short-context"):
            meter(RESPONSES, inference())
        with pytest.raises(ValueError, match="max_output_tokens"):
            meter(RESPONSES, {**inference(), "max_output_tokens": 0})
        assert meter.summary() == []
        meter.close()
    assert usage_cost("gpt-6-luna", DECISIONS, answer()["usage"]) == 9280
    with pytest.raises(ValueError, match="invalid provider usage"):
        usage_cost("gpt-6-luna", RESPONSES, {**answer()["usage"], "input_tokens": 0})


def test_long_read_timeout_is_configurable_and_other_waits_remain_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test")
    monkeypatch.delenv("FILING_BENCHMARK_READ_TIMEOUT_SECONDS", raising=False)
    for expected in (600.0, 750.5):
        if expected != 600:
            monkeypatch.setenv("FILING_BENCHMARK_READ_TIMEOUT_SECONDS", str(expected))
        meter = MeteredOpenAI(tmp_path, "calibration")
        try:
            timeout = meter.client.timeout
            assert (timeout.connect, timeout.read, timeout.write, timeout.pool) == (10, expected, 60, 10)
        finally:
            meter.close()
    monkeypatch.setenv("FILING_BENCHMARK_READ_TIMEOUT_SECONDS", "inf")
    with pytest.raises(ValueError, match="finite and positive"):
        MeteredOpenAI(tmp_path, "calibration")

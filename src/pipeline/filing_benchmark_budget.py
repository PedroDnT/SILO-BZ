"""Content-cached, standard-tier OpenAI calls for the capped filing-reader benchmark."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time
from pathlib import Path

import httpx

# Nanodollars per token. Standard short-context prices; 12h writes are the
# most expensive supported cache treatment. See developers.openai.com/api/docs/pricing.
PRICES = {
    "gpt-6.2-astra": (8000, 400, 20000, 40000),
    "gpt-6-luna": (100, 10, 250, 500),
}
NANO = 1_000_000_000
CAPS = {"calibration": 10 * NANO, "holdout": 90 * NANO}
RESPONSES = "/v1/responses"
DECISIONS = "/v1/decisions"


class BenchmarkUnavailable(RuntimeError):
    """Provider or accounting error carrying no credential or source text."""


class BudgetExceeded(RuntimeError):
    """No inference was submitted for this request."""


def usage_cost(model, path, usage):
    """Return the cost from provider counts, using a conservative cache-write rate."""
    inp = usage["input_tokens"]
    out = usage["output_tokens"]
    details = usage["input_tokens_details"]
    cached = details["cached_tokens"]
    written = details["cache_write_tokens"]
    if (
        any(type(n) is not int or n < 0 for n in (inp, out, cached, written))
        or cached + written > inp
    ):
        raise ValueError("invalid provider usage")
    regular, read, write, generated = PRICES[model]
    if inp > 272000:
        raise ValueError("outside short-context price table")
    return (
        (inp - cached - written) * regular
        + cached * read
        + written * write
        + (out * generated if path == RESPONSES else 0)
    )


def benchmark_timeout():
    read_seconds = float(os.environ.get("FILING_BENCHMARK_READ_TIMEOUT_SECONDS", "600"))
    if not math.isfinite(read_seconds) or read_seconds <= 0:
        raise ValueError("FILING_BENCHMARK_READ_TIMEOUT_SECONDS must be finite and positive")
    return httpx.Timeout(connect=10, read=read_seconds, write=60, pool=10)


class MeteredOpenAI:
    """Share one database across workers and phases. An uncertain call retains its reservation."""

    def __init__(self, directory: Path, phase: str, client=None):
        if phase not in CAPS:
            raise ValueError("invalid benchmark phase")
        timeout = benchmark_timeout() if client is None else None
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(
            directory / "openai.sqlite3", timeout=30, isolation_level=None
        )
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS calls (
            digest TEXT PRIMARY KEY, phase TEXT NOT NULL, model TEXT NOT NULL, endpoint TEXT NOT NULL,
            state TEXT NOT NULL, reserved INTEGER NOT NULL, incurred INTEGER, response TEXT,
            elapsed REAL, error TEXT)""")
        self.phase = phase
        self.client = client or httpx.Client(
            base_url="https://api.openai.com",
            timeout=timeout,
            headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
        )
        self.owns_client = client is None

    def close(self):
        self.db.close()
        if self.owns_client:
            self.client.close()

    def _cached(self, key):
        row = self.db.execute(
            "SELECT state,response FROM calls WHERE digest=?", (key,)
        ).fetchone()
        if row is None or row["state"] == "refused":
            return None
        if row["state"] == "ok":
            return json.loads(row["response"])
        raise BenchmarkUnavailable(
            "prior request has an outstanding or uncertain charge"
        )

    def _reserve(self, key, model, path, amount):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            cached = self._cached(key)
            if cached is None:
                used = self.db.execute(
                    "SELECT COALESCE(SUM(COALESCE(incurred,reserved)),0) FROM calls WHERE phase=?",
                    (self.phase,),
                ).fetchone()[0]
                if amount + used > CAPS[self.phase]:
                    raise BudgetExceeded(f"{self.phase} cap would be exceeded")
                self.db.execute(
                    """INSERT INTO calls(digest,phase,model,endpoint,state,reserved)
                    VALUES(?,?,?,?, 'pending',?) ON CONFLICT(digest) DO UPDATE SET
                    state='pending', phase=excluded.phase, reserved=excluded.reserved, incurred=NULL, error=NULL""",
                    (key, self.phase, model, path, amount),
                )
            self.db.commit()
            return cached
        except BaseException:
            self.db.rollback()
            raise

    def _bound(self, path, p):
        model = p["model"]
        if path == DECISIONS:
            if (
                model != "gpt-6-luna"
                or not isinstance(p.get("input"), str)
                or len(p.get("questions", [])) > 400
            ):
                raise ValueError("unsupported Decisions request")
            # Text-only, bounded payload. Far above the maximum tokens a UTF-8
            # byte string can encode; leave ample margin for per-question wrappers.
            limit = (
                len(json.dumps(p, ensure_ascii=False).encode())
                + 4096
                + 256 * len(p["questions"])
            )
            if limit > 272000:
                raise BudgetExceeded(
                    "split Decisions batch to stay within short-context pricing"
                )
            return limit * PRICES[model][2]
        if (
            path != RESPONSES
            or model not in PRICES
            or p.get("service_tier", "default") != "default"
        ):
            raise ValueError("unsupported endpoint, model or service tier")
        output = p.get("max_output_tokens")
        if type(output) is not int or not 0 < output <= 32768:
            raise ValueError("bounded max_output_tokens is required")
        count_payload = {
            k: p[k]
            for k in ("model", "input", "instructions", "text", "reasoning")
            if k in p
        }
        r = self.client.post(RESPONSES + "/input_tokens", json=count_payload)
        if not r.is_success:
            raise BenchmarkUnavailable(
                f"input count HTTP {r.status_code} (inference not submitted)"
            )
        count = r.json()["input_tokens"]
        if type(count) is not int or not 0 <= count <= 272000:
            raise BudgetExceeded("Responses request exceeds short-context limit")
        return count * PRICES[model][2] + output * PRICES[model][3]

    def __call__(self, path, payload):
        p = dict(payload)
        if path == RESPONSES:
            p["service_tier"] = "default"
            p["store"] = False
        model = p["model"]
        key = hashlib.sha256(
            json.dumps([path, p], sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        cached = self._cached(key)
        if cached is not None:
            return cached
        amount = self._bound(path, p)
        cached = self._reserve(key, model, path, amount)
        if cached is not None:
            return cached
        start = time.monotonic()
        try:
            response = self.client.post(path, json=p)
            if response.status_code in {400, 401, 403, 404, 422, 429}:
                self.db.execute(
                    "UPDATE calls SET state='refused',incurred=0,error=? WHERE digest=?",
                    (str(response.status_code), key),
                )
                raise BenchmarkUnavailable(f"{path} HTTP {response.status_code}")
            if not response.is_success:
                raise BenchmarkUnavailable(
                    f"{path} HTTP {response.status_code}; reservation retained"
                )
            data = response.json()
            cost = usage_cost(model, path, data["usage"])
            if cost > amount:
                raise ValueError("provider usage exceeded reserved amount")
            self.db.execute(
                "UPDATE calls SET state='ok',incurred=?,response=?,elapsed=? WHERE digest=?",
                (cost, json.dumps(data), time.monotonic() - start, key),
            )
            return data
        except BaseException:
            self.db.execute(
                "UPDATE calls SET state='uncertain' WHERE digest=? AND state='pending'",
                (key,),
            )
            raise

    def summary(self):
        return [
            dict(r)
            for r in self.db.execute("""SELECT phase,model,endpoint,state,COUNT(*) AS requests,
            SUM(incurred)/1e9 AS metered_usd, SUM(COALESCE(incurred,reserved))/1e9 AS budget_consumed_usd
            FROM calls GROUP BY phase,model,endpoint,state ORDER BY phase,model,endpoint,state""")
        ]

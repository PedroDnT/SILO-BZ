"""Offline unit tests for HostPolicy, host limiters, and HTTP freshness probing."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from src.fetchers.http import (
    AsyncHostLimiter,
    FreshnessMetadata,
    HostPolicy,
    HttpFreshnessProbe,
    SyncHostLimiter,
    probe_freshness,
    probe_freshness_sync,
)


# ── HostPolicy validation ─────────────────────────────────────────────────


def test_host_policy_defaults_and_validation():
    default = HostPolicy()
    assert default.max_concurrency == 4
    assert default.min_interval_s == 0.0
    assert default.timeout_s is None

    custom = HostPolicy(max_concurrency=2, min_interval_s=0.5, timeout_s=30.0)
    assert custom.max_concurrency == 2
    assert custom.min_interval_s == 0.5
    assert custom.timeout_s == 30.0

    with pytest.raises(ValueError, match="max_concurrency"):
        HostPolicy(max_concurrency=0)
    with pytest.raises(ValueError, match="min_interval_s"):
        HostPolicy(min_interval_s=-0.1)
    with pytest.raises(ValueError, match="timeout_s"):
        HostPolicy(timeout_s=0.0)


# ── AsyncHostLimiter ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_async_host_limiter_caps_concurrency():
    limiter = AsyncHostLimiter(HostPolicy(max_concurrency=2))
    active = 0
    peak = 0

    async def worker():
        nonlocal active, peak
        async with limiter:
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1

    await asyncio.gather(*(worker() for _ in range(6)))
    assert peak == 2
    assert active == 0


@pytest.mark.asyncio
async def test_async_host_limiter_enforces_min_interval():
    now = 100.0
    sleeps: List[float] = []

    def fake_clock() -> float:
        return now

    async def fake_sleep(dt: float) -> None:
        nonlocal now
        sleeps.append(dt)
        now += dt

    limiter = AsyncHostLimiter(
        HostPolicy(max_concurrency=2, min_interval_s=1.5),
        clock=fake_clock,
        sleep=fake_sleep,
    )

    async with limiter:
        pass
    now += 0.5  # only 0.5s elapsed -> should sleep 1.0s
    async with limiter:
        pass
    now += 2.0  # 2.0s elapsed -> no sleep needed
    async with limiter:
        pass

    assert sleeps == [pytest.approx(1.0)]


@pytest.mark.asyncio
async def test_async_host_limiter_releases_slot_on_exception():
    limiter = AsyncHostLimiter(HostPolicy(max_concurrency=1))

    with pytest.raises(RuntimeError, match="boom"):
        async with limiter:
            raise RuntimeError("boom")

    # Slot must still be available after exception.
    async with limiter:
        acquired = True
    assert acquired is True


# ── SyncHostLimiter ───────────────────────────────────────────────────────


def test_sync_host_limiter_enforces_min_interval():
    now = 50.0
    sleeps: List[float] = []

    def fake_clock() -> float:
        return now

    def fake_sleep(dt: float) -> None:
        nonlocal now
        sleeps.append(dt)
        now += dt

    limiter = SyncHostLimiter(
        HostPolicy(max_concurrency=1, min_interval_s=2.0),
        clock=fake_clock,
        sleep=fake_sleep,
    )

    with limiter:
        pass
    now += 0.25
    with limiter:
        pass
    now += 3.0
    with limiter:
        pass

    assert sleeps == [pytest.approx(1.75)]


def test_sync_host_limiter_caps_concurrency_across_threads():
    limiter = SyncHostLimiter(HostPolicy(max_concurrency=2))
    lock = threading.Lock()
    active = 0
    peak = 0

    def worker():
        nonlocal active, peak
        with limiter:
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.01)
            with lock:
                active -= 1

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert peak <= 2
    assert active == 0


def test_sync_host_limiter_releases_slot_on_exception():
    limiter = SyncHostLimiter(HostPolicy(max_concurrency=1))

    with pytest.raises(ValueError, match="bad"):
        with limiter:
            raise ValueError("bad")

    with limiter:
        acquired = True
    assert acquired is True


# ── FreshnessMetadata ─────────────────────────────────────────────────────


def test_freshness_metadata_validators_and_comparison():
    meta = FreshnessMetadata(
        url="https://example.test/file.zip",
        status_code=200,
        method="HEAD",
        etag='"abc"',
        last_modified="Mon, 01 Dec 2026 00:00:00 GMT",
        content_length=4096,
    )
    assert meta.has_validators is True
    assert meta.is_unchanged(etag='"abc"') is True
    assert meta.is_unchanged(etag='"abc"', content_length=4096) is True
    assert meta.is_unchanged(etag='"xyz"') is False
    assert meta.is_unchanged(content_length=9999) is False
    assert meta.is_unchanged() is False

    empty = FreshnessMetadata(url="https://example.test/x", status_code=200, method="HEAD")
    assert empty.has_validators is False
    assert empty.is_unchanged(etag='"abc"') is False


# ── probe_freshness / probe_freshness_sync ────────────────────────────────


class _FakeAsyncClient:
    def __init__(self, head_resp: Any, get_resp: Optional[Any] = None) -> None:
        self._head_resp = head_resp
        self._get_resp = get_resp
        self.calls: List[Dict[str, Any]] = []

    async def head(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": "HEAD", "url": url, "kwargs": kwargs})
        if isinstance(self._head_resp, Exception):
            raise self._head_resp
        return self._head_resp

    async def get(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": "GET", "url": url, "kwargs": kwargs})
        if isinstance(self._get_resp, Exception):
            raise self._get_resp
        return self._get_resp


class _FakeSyncClient:
    def __init__(self, head_resp: Any, get_resp: Optional[Any] = None) -> None:
        self._head_resp = head_resp
        self._get_resp = get_resp
        self.calls: List[Dict[str, Any]] = []

    def head(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": "HEAD", "url": url, "kwargs": kwargs})
        if isinstance(self._head_resp, Exception):
            raise self._head_resp
        return self._head_resp

    def get(self, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": "GET", "url": url, "kwargs": kwargs})
        if isinstance(self._get_resp, Exception):
            raise self._get_resp
        return self._get_resp


def _resp(status_code: int, headers: Optional[Dict[str, str]] = None) -> SimpleNamespace:
    return SimpleNamespace(status_code=status_code, headers=headers or {})


@pytest.mark.asyncio
async def test_probe_freshness_uses_head_when_validators_present():
    client = _FakeAsyncClient(
        head_resp=_resp(
            200,
            {
                "ETag": '"v1"',
                "Last-Modified": "Mon, 01 Dec 2026 06:00:00 GMT",
                "Content-Length": "1048576",
            },
        )
    )
    meta = await probe_freshness(client, "https://example.test/data.zip")
    assert meta == FreshnessMetadata(
        url="https://example.test/data.zip",
        status_code=200,
        method="HEAD",
        etag='"v1"',
        last_modified="Mon, 01 Dec 2026 06:00:00 GMT",
        content_length=1048576,
    )
    assert [c["method"] for c in client.calls] == ["HEAD"]


@pytest.mark.asyncio
@pytest.mark.parametrize("head_status", [403, 405, 501])
async def test_probe_freshness_falls_back_to_range_get_on_disallowed_head(head_status):
    client = _FakeAsyncClient(
        head_resp=_resp(head_status),
        get_resp=_resp(
            206,
            {
                "ETag": '"r1"',
                "Last-Modified": "Mon, 01 Dec 2026 07:00:00 GMT",
                "Content-Length": "1",
                "Content-Range": "bytes 0-0/987654",
            },
        ),
    )
    caller_headers = {"User-Agent": "SILO-Test", "range": "bytes=0-10"}
    meta = await probe_freshness(
        client, "https://example.test/archive.zip", headers=caller_headers
    )

    assert meta.method == "GET"
    assert meta.status_code == 206
    assert meta.etag == '"r1"'
    assert meta.last_modified == "Mon, 01 Dec 2026 07:00:00 GMT"
    # Must read total length from Content-Range, not the 1-byte Content-Length.
    assert meta.content_length == 987654
    assert [c["method"] for c in client.calls] == ["HEAD", "GET"]
    assert client.calls[1]["kwargs"]["headers"] == {
        "User-Agent": "SILO-Test",
        "Range": "bytes=0-0",
    }
    # Caller's dict was not mutated.
    assert caller_headers == {"User-Agent": "SILO-Test", "range": "bytes=0-10"}


@pytest.mark.asyncio
async def test_probe_freshness_falls_back_when_head_200_omits_validators():
    client = _FakeAsyncClient(
        head_resp=_resp(200, {"Content-Type": "application/zip"}),
        get_resp=_resp(200, {"Content-Length": "2048", "ETag": '"full"'}),
    )
    meta = await probe_freshness(client, "https://example.test/no-head-meta.zip")
    assert meta.method == "GET"
    assert meta.status_code == 200
    assert meta.content_length == 2048
    assert meta.etag == '"full"'
    assert [c["method"] for c in client.calls] == ["HEAD", "GET"]


@pytest.mark.asyncio
async def test_probe_freshness_handles_unknown_content_range_total():
    client = _FakeAsyncClient(
        head_resp=_resp(405),
        get_resp=_resp(206, {"Content-Length": "1", "Content-Range": "bytes 0-0/*"}),
    )
    meta = await probe_freshness(client, "https://example.test/stream.zip")
    assert meta.method == "GET"
    assert meta.status_code == 206
    assert meta.content_length is None


@pytest.mark.asyncio
async def test_probe_freshness_does_not_fallback_on_404():
    client = _FakeAsyncClient(head_resp=_resp(404))
    meta = await probe_freshness(client, "https://example.test/missing.zip")
    assert meta.method == "HEAD"
    assert meta.status_code == 404
    assert meta.has_validators is False
    assert [c["method"] for c in client.calls] == ["HEAD"]


@pytest.mark.asyncio
async def test_probe_freshness_propagates_transport_errors():
    client = _FakeAsyncClient(head_resp=ConnectionError("network down"))
    with pytest.raises(ConnectionError, match="network down"):
        await probe_freshness(client, "https://example.test/down.zip")


def test_probe_freshness_sync_head_and_range_fallback():
    client = _FakeSyncClient(
        head_resp=_resp(403),
        get_resp=_resp(206, {"Content-Range": "bytes 0-0/5555", "ETag": '"sync-1"'}),
    )
    meta = probe_freshness_sync(client, "https://example.test/sync.zip")
    assert meta.method == "GET"
    assert meta.status_code == 206
    assert meta.content_length == 5555
    assert meta.etag == '"sync-1"'
    assert [c["method"] for c in client.calls] == ["HEAD", "GET"]


# ── HttpFreshnessProbe wrapper ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_http_freshness_probe_applies_limiter_and_default_headers():
    now = 0.0
    sleeps: List[float] = []

    def fake_clock() -> float:
        return now

    async def fake_sleep(dt: float) -> None:
        nonlocal now
        sleeps.append(dt)
        now += dt

    probe = HttpFreshnessProbe(
        limiter=AsyncHostLimiter(
            HostPolicy(max_concurrency=1, min_interval_s=0.5),
            clock=fake_clock,
            sleep=fake_sleep,
        ),
        headers={"User-Agent": "SILO-Probe"},
    )
    client = _FakeAsyncClient(head_resp=_resp(200, {"ETag": '"ok"'}))

    m1 = await probe.probe(client, "https://example.test/a.zip")
    m2 = await probe.probe(client, "https://example.test/b.zip", headers={"X-Extra": "1"})

    assert m1.etag == '"ok"'
    assert m2.etag == '"ok"'
    assert sleeps == [pytest.approx(0.5)]
    assert client.calls[0]["kwargs"]["headers"] == {"User-Agent": "SILO-Probe"}
    assert client.calls[1]["kwargs"]["headers"] == {
        "User-Agent": "SILO-Probe",
        "X-Extra": "1",
    }


def test_http_freshness_probe_sync_applies_limiter():
    now = 0.0
    sleeps: List[float] = []

    def fake_clock() -> float:
        return now

    def fake_sleep(dt: float) -> None:
        nonlocal now
        sleeps.append(dt)
        now += dt

    probe = HttpFreshnessProbe(
        sync_limiter=SyncHostLimiter(
            HostPolicy(max_concurrency=1, min_interval_s=1.0),
            clock=fake_clock,
            sleep=fake_sleep,
        ),
    )
    client = _FakeSyncClient(head_resp=_resp(200, {"Content-Length": "123"}))

    m1 = probe.probe_sync(client, "https://example.test/1.zip")
    m2 = probe.probe_sync(client, "https://example.test/2.zip")

    assert m1.content_length == 123
    assert m2.content_length == 123
    assert sleeps == [pytest.approx(1.0)]

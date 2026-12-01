"""The HTTP policy every fetcher shares: one retry loop, one env reader, one session holder.

Each fetcher decides what counts as transient (a status set, a 200 that is an
HTML challenge page) and what its own error type and message are; this module
owns the loop around that decision, so the wait schedule exists once.

An attempt is a function of its 1-based number. It returns the result, or
raises ``Retry(cause)`` to ask for another try, or raises anything else to stop
at once (a 404, a contract break). When the budget is spent, ``exhausted(last,
attempts)`` builds the error to raise, so each fetcher keeps its own type and
message. A failed fetch always raises; nothing here returns a fallback value
(AGENTS.md rule 1).

    async def attempt(n):
        try:
            resp = await client.get(url)
        except httpx.HTTPError as exc:
            raise Retry(exc) from exc
        if resp.status_code in RETRY_STATUSES:
            raise Retry(MyError(f"HTTP {resp.status_code}"))
        return resp

    return await retry_async(
        attempt, attempts=3, backoff=linear(2.0),
        exhausted=lambda last, n: MyError(f"failed after {n} attempts: {last}"),
    )
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import (
    Any,
    Awaitable,
    Callable,
    Dict,
    FrozenSet,
    Generic,
    Hashable,
    Mapping,
    Optional,
    Tuple,
    TypeVar,
)

T = TypeVar("T")
S = TypeVar("S")

Backoff = Callable[[int], float]
Exhausted = Callable[[Optional[BaseException], int], BaseException]


class Retry(Exception):
    """An attempt raises this to ask for another one; ``cause`` is what went wrong."""

    def __init__(self, cause: BaseException) -> None:
        super().__init__(str(cause))
        self.cause = cause


def linear(delay: float) -> Backoff:
    """Wait ``delay * attempt`` seconds after attempt number ``attempt``."""

    def wait(attempt: int) -> float:
        return delay * attempt

    return wait


def exponential(base: float) -> Backoff:
    """Wait ``base * 2 ** attempt`` seconds after attempt number ``attempt`` (2x, 4x, 8x ...)."""

    def wait(attempt: int) -> float:
        return base * (2 ** attempt)

    return wait


def env_retry_config(prefix: str, *, attempts: str = "4", delay: str = "2") -> Tuple[int, float]:
    """``(attempts, delay seconds)`` from ``<prefix>_MAX_RETRIES`` / ``<prefix>_RETRY_DELAY``.

    Read on every call so tests can pin the budget without reimporting a module.
    The budget is at least one attempt. The defaults are strings because the
    environment gives strings; ``int("4")`` and ``float("2")`` are the same
    numbers the callers always used.
    """
    return (
        max(1, int(os.getenv(f"{prefix}_MAX_RETRIES", attempts))),
        float(os.getenv(f"{prefix}_RETRY_DELAY", delay)),
    )


async def retry_async(
    attempt_fn: Callable[[int], Awaitable[T]],
    *,
    attempts: int,
    backoff: Backoff,
    exhausted: Exhausted,
) -> T:
    """Run ``attempt_fn(1..attempts)`` until one returns; wait between tries, never after the last.

    ``attempts`` is used as given: a caller that wants "at least one" clamps it
    itself. With nothing left to try, raises ``exhausted(last_cause, attempts)``
    chained to the last cause.
    """
    last: Optional[BaseException] = None
    for attempt in range(1, attempts + 1):
        try:
            return await attempt_fn(attempt)
        except Retry as retry:
            last = retry.cause
        if attempt < attempts:
            await asyncio.sleep(backoff(attempt))
    raise exhausted(last, attempts) from last


def retry_sync(
    attempt_fn: Callable[[int], T],
    *,
    attempts: int,
    backoff: Backoff,
    exhausted: Exhausted,
) -> T:
    """``retry_async`` for blocking fetchers (``requests``); sleeps with ``time.sleep``."""
    last: Optional[BaseException] = None
    for attempt in range(1, attempts + 1):
        try:
            return attempt_fn(attempt)
        except Retry as retry:
            last = retry.cause
        if attempt < attempts:
            time.sleep(backoff(attempt))
    raise exhausted(last, attempts) from last


class SessionHolder(Generic[S]):
    """Sessions that the attempts of one download share, opened on first use and closed together.

    ``build(key)`` makes the session for ``key``; ``key`` is whatever must make
    two attempts use different sessions (CVM's rotated DNS order) and is the
    same for attempts that may share one. Use as ``async with SessionHolder(...)``.
    A session is never opened per attempt: a retry reuses the connection pool
    and the TLS session of the attempt before it.
    """

    def __init__(self, build: Callable[[Hashable], Awaitable[S]]) -> None:
        self._build = build
        self._sessions: Dict[Hashable, S] = {}

    async def get(self, key: Hashable = 0) -> S:
        if key not in self._sessions:
            self._sessions[key] = await self._build(key)
        return self._sessions[key]

    async def aclose(self) -> None:
        sessions, self._sessions = list(self._sessions.values()), {}
        for session in sessions:
            await session.close()  # type: ignore[attr-defined]

    async def __aenter__(self) -> "SessionHolder[S]":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()


# ── per-host politeness ───────────────────────────────────────────────────


@dataclass(frozen=True)
class HostPolicy:
    """Per-host concurrency cap, minimum inter-request spacing, and optional timeout.

    Shared by ``AsyncHostLimiter`` and ``SyncHostLimiter`` so every fetcher can
    enforce polite pacing without ad-hoc ``sleep`` calls.
    """

    max_concurrency: int = 4
    min_interval_s: float = 0.0
    timeout_s: Optional[float] = None

    def __post_init__(self) -> None:
        if self.max_concurrency < 1:
            raise ValueError(f"max_concurrency must be >= 1, got {self.max_concurrency}")
        if self.min_interval_s < 0:
            raise ValueError(f"min_interval_s must be >= 0, got {self.min_interval_s}")
        if self.timeout_s is not None and self.timeout_s <= 0:
            raise ValueError(f"timeout_s must be > 0 when set, got {self.timeout_s}")


class AsyncHostLimiter:
    """Async context manager enforcing a ``HostPolicy`` (concurrency + spacing)."""

    def __init__(
        self,
        policy: Optional[HostPolicy] = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.policy = policy or HostPolicy()
        self._semaphore = asyncio.Semaphore(self.policy.max_concurrency)
        self._spacing_lock = asyncio.Lock()
        self._clock = clock
        self._sleep = sleep
        self._last_started: Optional[float] = None

    async def __aenter__(self) -> "AsyncHostLimiter":
        await self._semaphore.acquire()
        try:
            if self.policy.min_interval_s > 0:
                async with self._spacing_lock:
                    now = self._clock()
                    if self._last_started is not None:
                        wait = self.policy.min_interval_s - (now - self._last_started)
                        if wait > 0:
                            await self._sleep(wait)
                            now = self._clock()
                    self._last_started = now
        except BaseException:
            self._semaphore.release()
            raise
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self._semaphore.release()


class SyncHostLimiter:
    """Blocking context manager enforcing a ``HostPolicy`` (concurrency + spacing)."""

    def __init__(
        self,
        policy: Optional[HostPolicy] = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.policy = policy or HostPolicy()
        self._semaphore = threading.BoundedSemaphore(self.policy.max_concurrency)
        self._spacing_lock = threading.Lock()
        self._clock = clock
        self._sleep = sleep
        self._last_started: Optional[float] = None

    def __enter__(self) -> "SyncHostLimiter":
        self._semaphore.acquire()
        try:
            if self.policy.min_interval_s > 0:
                with self._spacing_lock:
                    now = self._clock()
                    if self._last_started is not None:
                        wait = self.policy.min_interval_s - (now - self._last_started)
                        if wait > 0:
                            self._sleep(wait)
                            now = self._clock()
                    self._last_started = now
        except BaseException:
            self._semaphore.release()
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        self._semaphore.release()


# ── HTTP freshness probe (HEAD with Range: bytes=0-0 fallback) ────────────

DEFAULT_FRESHNESS_FALLBACK_STATUSES: FrozenSet[int] = frozenset({403, 405, 501})
_CONTENT_RANGE_TOTAL_RE = re.compile(r"/(\d+)\s*$")


@dataclass(frozen=True)
class FreshnessMetadata:
    """Remote resource validators returned by ``probe_freshness``."""

    url: str
    status_code: int
    method: str
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    content_length: Optional[int] = None

    @property
    def has_validators(self) -> bool:
        return bool(self.etag or self.last_modified or self.content_length is not None)

    def is_unchanged(
        self,
        *,
        etag: Optional[str] = None,
        last_modified: Optional[str] = None,
        content_length: Optional[int] = None,
    ) -> bool:
        """True only when the probe proves the resource has not changed.

        Size alone proves nothing (a rewritten file can keep its length), so a
        strong validator is required: at least one baseline ``etag`` or
        ``last_modified`` must be supplied, present in this response and equal.
        ``content_length``, when supplied, is an extra check that must also
        match. A non-2xx probe (an error page, a 404, a block) is never
        "unchanged": its headers describe the error, not the resource. Any
        doubt answers False, so a caller refreshes rather than skips.
        """
        if not 200 <= self.status_code < 300:
            return False
        strong = []
        if etag is not None:
            strong.append(self.etag is not None and self.etag == etag)
        if last_modified is not None:
            strong.append(self.last_modified is not None and self.last_modified == last_modified)
        if not strong or not all(strong):
            return False
        if content_length is not None and self.content_length != content_length:
            return False
        return True


def _header_get(headers: Mapping[str, str], name: str) -> Optional[str]:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            cleaned = value.strip()
            return cleaned or None
    return None


def _parse_nonneg_int(raw: Optional[str]) -> Optional[int]:
    if not raw:
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def _extract_freshness(url: str, method: str, response: Any) -> FreshnessMetadata:
    headers = getattr(response, "headers", None) or {}
    status_code = int(response.status_code)
    etag = _header_get(headers, "ETag")
    last_modified = _header_get(headers, "Last-Modified")

    content_length: Optional[int] = None
    if method == "GET" and status_code == 206:
        content_range = _header_get(headers, "Content-Range")
        if content_range:
            match = _CONTENT_RANGE_TOTAL_RE.search(content_range)
            if match:
                content_length = _parse_nonneg_int(match.group(1))
    else:
        content_length = _parse_nonneg_int(_header_get(headers, "Content-Length"))

    return FreshnessMetadata(
        url=url,
        status_code=status_code,
        method=method,
        etag=etag,
        last_modified=last_modified,
        content_length=content_length,
    )


def _should_fallback(meta: FreshnessMetadata, fallback_statuses: FrozenSet[int]) -> bool:
    if meta.status_code in fallback_statuses:
        return True
    if 200 <= meta.status_code < 300 and not meta.has_validators:
        return True
    return False


def _merge_headers(
    base: Optional[Mapping[str, str]],
    extra: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
    merged: Dict[str, str] = dict(base) if base else {}
    if extra:
        for key, value in extra.items():
            # Replace any case-variant already present so Range is never duplicated.
            for existing in list(merged):
                if existing.lower() == key.lower():
                    del merged[existing]
            merged[key] = value
    return merged


def _limited_async(limiter: Optional["AsyncHostLimiter"]) -> Any:
    return limiter if limiter is not None else contextlib.nullcontext()


def _limited_sync(limiter: Optional["SyncHostLimiter"]) -> Any:
    return limiter if limiter is not None else contextlib.nullcontext()


async def probe_freshness(
    client: Any,
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    fallback_statuses: FrozenSet[int] = DEFAULT_FRESHNESS_FALLBACK_STATUSES,
    limiter: Optional[AsyncHostLimiter] = None,
) -> FreshnessMetadata:
    """Probe remote validators with ``HEAD``, falling back to ``GET Range: bytes=0-0``.

    Falls back when ``HEAD`` returns a status in ``fallback_statuses`` (403/405/501
    by default) or a 2xx response with no ``ETag``, ``Last-Modified``, or
    ``Content-Length``. Transport errors propagate directly to the caller.

    The fallback ``GET`` is streamed (``client.stream``, as ``httpx.AsyncClient``
    has) and closed after the headers: a server that ignores ``Range`` and sends
    the whole archive costs one header read, never the body. ``limiter``, when
    given, is entered once per request, so the ``GET`` keeps the host's spacing
    after the ``HEAD``.
    """
    head_kwargs: Dict[str, Any] = {"headers": dict(headers)} if headers else {}
    async with _limited_async(limiter):
        head_resp = await client.head(url, **head_kwargs)
    head_meta = _extract_freshness(url, "HEAD", head_resp)
    if not _should_fallback(head_meta, fallback_statuses):
        return head_meta

    if not hasattr(client, "stream"):
        raise TypeError(
            "probe_freshness needs a client with .stream() (httpx.AsyncClient) for "
            "the Range fallback, so a server that ignores Range is never buffered"
        )
    range_headers = _merge_headers(headers, {"Range": "bytes=0-0"})
    async with _limited_async(limiter):
        async with client.stream("GET", url, headers=range_headers) as get_resp:
            return _extract_freshness(url, "GET", get_resp)


def probe_freshness_sync(
    client: Any,
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    fallback_statuses: FrozenSet[int] = DEFAULT_FRESHNESS_FALLBACK_STATUSES,
    limiter: Optional[SyncHostLimiter] = None,
) -> FreshnessMetadata:
    """Blocking counterpart of ``probe_freshness`` for ``requests`` / ``httpx.Client``.

    The fallback ``GET`` never reads the body: ``httpx.Client.stream`` when the
    client has it, else ``requests``' ``get(..., stream=True)`` closed after the
    headers.
    """
    head_kwargs: Dict[str, Any] = {"headers": dict(headers)} if headers else {}
    with _limited_sync(limiter):
        head_resp = client.head(url, **head_kwargs)
    head_meta = _extract_freshness(url, "HEAD", head_resp)
    if not _should_fallback(head_meta, fallback_statuses):
        return head_meta

    range_headers = _merge_headers(headers, {"Range": "bytes=0-0"})
    with _limited_sync(limiter):
        if hasattr(client, "stream"):
            with client.stream("GET", url, headers=range_headers) as get_resp:
                return _extract_freshness(url, "GET", get_resp)
        get_resp = client.get(url, headers=range_headers, stream=True)
        try:
            return _extract_freshness(url, "GET", get_resp)
        finally:
            get_resp.close()


class HttpFreshnessProbe:
    """Reusable freshness prober combining optional host pacing and default headers."""

    def __init__(
        self,
        *,
        limiter: Optional[AsyncHostLimiter] = None,
        sync_limiter: Optional[SyncHostLimiter] = None,
        headers: Optional[Mapping[str, str]] = None,
        fallback_statuses: FrozenSet[int] = DEFAULT_FRESHNESS_FALLBACK_STATUSES,
    ) -> None:
        self._limiter = limiter
        self._sync_limiter = sync_limiter
        self._headers = dict(headers) if headers else None
        self._fallback_statuses = fallback_statuses

    async def probe(
        self,
        client: Any,
        url: str,
        *,
        headers: Optional[Mapping[str, str]] = None,
    ) -> FreshnessMetadata:
        merged = _merge_headers(self._headers, headers) if (self._headers or headers) else None
        return await probe_freshness(
            client,
            url,
            headers=merged,
            fallback_statuses=self._fallback_statuses,
            limiter=self._limiter,
        )

    def probe_sync(
        self,
        client: Any,
        url: str,
        *,
        headers: Optional[Mapping[str, str]] = None,
    ) -> FreshnessMetadata:
        merged = _merge_headers(self._headers, headers) if (self._headers or headers) else None
        return probe_freshness_sync(
            client,
            url,
            headers=merged,
            fallback_statuses=self._fallback_statuses,
            limiter=self._sync_limiter,
        )

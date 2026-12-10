"""A polite HTTP client for administrador judicial (AJ) websites (#845).

Every request the RJ collector sends goes through ``PoliteClient``:

* at most one request per second per host;
* ``robots.txt`` is read once per host and obeyed; a disallowed URL raises
  ``RobotsDisallowed`` and is never fetched. A robots.txt that answers 5xx or
  does not answer at all (network failure) raises ``SiteUnreachable`` instead,
  and nothing more is fetched from that host for the life of the client
  (RFC 9309 2.3.1: an unreachable robots.txt means everything is disallowed).
  The two differ so a caller can tell a site that is down from one that bars
  us (#1376);
* the User-Agent names the repository, so a site owner can find us;
* anything but HTTP 200 raises ``FetchError`` with the status. Nothing is
  returned for a failed page, so a caller can never mistake a failure for an
  empty case list (integrity rule 1);
* a GET whose connection drops mid-answer is retried once (#943), and so is
  a GET answered with HTTP 503 (#955). The 503 retry waits the per-host
  interval, or the answer's ``Retry-After`` in seconds when it is longer, up to
  ``RETRY_AFTER_CAP_S``. One GET makes at most two attempts in all, and no
  other status is retried.
"""

from __future__ import annotations

import codecs
import logging
import time
import urllib.robotparser
from dataclasses import dataclass
from typing import Callable, Dict, Optional
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

USER_AGENT = "SILO-BZ RJ collector (+https://github.com/PedroDnT/SILO-BZ)"
MIN_INTERVAL_S = 1.0
RETRY_AFTER_CAP_S = 30.0  # the longest Retry-After we wait before the one 503 retry


def _retry_after_s(resp: httpx.Response) -> float:
    """How long to wait before retrying a 503: its Retry-After in seconds, capped.

    An HTTP-date, a negative or any other unreadable value falls back to the
    per-host interval, and so does a value shorter than it.
    """
    value = resp.headers.get("retry-after", "").strip()
    if not (value.isascii() and value.isdigit()):
        return MIN_INTERVAL_S
    return max(MIN_INTERVAL_S, min(float(value), RETRY_AFTER_CAP_S))


def _percent_bytes(err: UnicodeDecodeError):
    """Keep the bytes of an invalid UTF-8 sequence as %XX rather than U+FFFD.

    Some sites print a file name in a legacy encoding inside a UTF-8 page. As %XX
    the link is the exact bytes the site wrote and still opens; as U+FFFD it
    would be a different, dead address.
    """
    return "".join(f"%{b:02X}" for b in err.object[err.start:err.end]), err.end


codecs.register_error("rj_percent_bytes", _percent_bytes)


def decode_body(resp: httpx.Response) -> str:
    """The body as text: the declared charset when there is one, else UTF-8."""
    if resp.charset_encoding:
        return resp.text
    return resp.content.decode("utf-8", errors="rj_percent_bytes")


# The site did not answer: it refused or dropped the connection, or timed out.
_NO_ANSWER = (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError)


class FetchError(RuntimeError):
    """A page did not answer HTTP 200."""

    def __init__(self, url: str, status: Optional[int], reason: str = ""):
        self.url, self.status, self.reason = url, status, reason
        super().__init__(f"{url}: HTTP {status} {reason}".strip())

    @property
    def unanswered(self) -> bool:
        """The site gave no answer: a connection, timeout or dropped-connection failure.

        A redirect loop, a redirect to an unsupported scheme, a bad URL or a
        proxy error also has no status, but it is not the site being down, so
        it is not unanswered (#1376).
        """
        return self.status is None and isinstance(self.__cause__, _NO_ANSWER)


class RobotsDisallowed(RuntimeError):
    """robots.txt disallows the URL for our User-Agent."""


class SiteUnreachable(RobotsDisallowed):
    """robots.txt answered 5xx or did not answer, so the host is down for now (#1376).

    Nothing is fetched from the host (RFC 9309 2.3.1). ``reason`` says what
    robots.txt did, e.g. ``robots.txt HTTP 500``. It subclasses
    ``RobotsDisallowed`` so a caller that only skips a page it may not fetch
    (the resolver, a case page) keeps doing so; a caller that must tell an
    outage from a real block catches ``SiteUnreachable`` first.
    """

    def __init__(self, url: str, reason: str):
        self.url, self.reason = url, reason
        super().__init__(f"{url}: {reason}")


@dataclass
class Page:
    url: str  # the final URL, after redirects
    status: int
    text: str


class PoliteClient:
    def __init__(self, transport: Optional[httpx.BaseTransport] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 timeout: float = 60.0) -> None:
        self._http = httpx.Client(transport=transport, timeout=timeout, follow_redirects=True,
                                  headers={"User-Agent": USER_AGENT})
        self._sleep, self._clock = sleep, clock
        self._last: Dict[str, float] = {}
        self._robots: Dict[str, urllib.robotparser.RobotFileParser] = {}
        self._unreachable: Dict[str, str] = {}  # base -> why its robots.txt failed

    def close(self) -> None:
        self._http.close()

    def _wait(self, host: str, interval: float = MIN_INTERVAL_S) -> None:
        last = self._last.get(host)
        if last is not None:
            gap = interval - (self._clock() - last)
            if gap > 0:
                self._sleep(gap)
        self._last[host] = self._clock()

    def _get(self, url: str) -> httpx.Response:
        """GET ``url``, retried once on a dropped connection (#943) or an HTTP 503 (#955).

        A dropped connection is ``RemoteProtocolError`` or ``ReadError``. A 503
        says the site is busy for now, so the retry waits ``_retry_after_s``.
        Any other status is the site's answer and a timeout already waited its
        full length, so neither is retried. The two causes share one retry: a
        GET makes at most two attempts. The last answer is returned whatever
        its status, and the caller decides what a non-200 means.
        """
        host = urlsplit(url).netloc
        interval = MIN_INTERVAL_S
        for attempt in (1, 2):
            self._wait(host, interval)
            try:
                resp = self._http.get(url)
            except (httpx.RemoteProtocolError, httpx.ReadError) as e:
                if attempt == 2:
                    raise FetchError(url, None, f"({type(e).__name__}: {e})") from e
                logger.info("%s: %s, retrying once", url, type(e).__name__)
                continue
            except httpx.HTTPError as e:
                raise FetchError(url, None, f"({type(e).__name__}: {e})") from e
            if resp.status_code != 503 or attempt == 2:
                return resp
            interval = _retry_after_s(resp)
            self._last[host] = self._clock()  # Retry-After counts from the answer
            logger.info("%s: HTTP 503, retrying once in %.0f s", url, interval)
        raise AssertionError("unreachable")

    def allowed(self, url: str) -> bool:
        """Whether robots.txt lets us fetch ``url``.

        Raises ``SiteUnreachable`` when the host's robots.txt answered 5xx or
        did not answer; that answer is kept, so the host gets no other request.
        """
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base in self._unreachable:
            raise SiteUnreachable(url, self._unreachable[base])
        rp = self._robots.get(base)
        if rp is None:
            try:
                resp = self._get(f"{base}/robots.txt")
            except FetchError as e:
                if not e.unanswered:  # e.g. a redirect loop: a broken site, not a down one
                    raise
                self._unreachable[base] = f"robots.txt {e.reason}".strip()
                raise SiteUnreachable(url, self._unreachable[base]) from e
            # RFC 9309 2.3.1: a 4xx means there is no robots.txt to obey (S3
            # answers 403 for a missing one); a 5xx means it is unreachable, and
            # the crawler must then assume everything is disallowed.
            if resp.status_code >= 500:
                self._unreachable[base] = f"robots.txt HTTP {resp.status_code}"
                raise SiteUnreachable(url, self._unreachable[base])
            rp = urllib.robotparser.RobotFileParser()
            if resp.status_code == 200:
                rp.parse(resp.text.splitlines())
            elif 400 <= resp.status_code < 500:
                rp.allow_all = True
            else:  # any other answer: obey nothing we cannot read
                rp.disallow_all = True
            self._robots[base] = rp
        return rp.can_fetch(USER_AGENT, url)

    def status(self, url: str) -> Optional[int]:
        """The HTTP status of a HEAD on ``url`` (GET when HEAD is refused).

        None when robots.txt disallows it, the site is unreachable or the
        network failed, so the link
        stays unchecked and is tried again on a later run.
        """
        try:
            if not self.allowed(url):
                return None
            self._wait(urlsplit(url).netloc)
            resp = self._http.head(url)
            if resp.status_code in (403, 405, 501):
                self._wait(urlsplit(url).netloc)
                with self._http.stream("GET", url) as r:
                    return r.status_code
            return resp.status_code
        except (httpx.HTTPError, FetchError, RobotsDisallowed):
            return None

    def get(self, url: str) -> Page:
        if not self.allowed(url):
            raise RobotsDisallowed(url)
        resp = self._get(url)
        if resp.status_code != 200:
            raise FetchError(url, resp.status_code)
        return Page(url=str(resp.url), status=resp.status_code, text=decode_body(resp))

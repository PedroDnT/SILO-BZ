"""Host-pinned HTTPS downloader for RAD filing documents.

Stays on ``RAD_HOST`` over ``https://`` at every redirect hop (redirects are
followed manually up to ``MAX_REDIRECTS``). Stored ``http://`` links on the
exact RAD host are upgraded to ``https://`` before fetching; any link or
redirect hop to ``http://`` or to another host raises ``OffHost`` immediately
without retrying. Transient transport errors, non-200 status codes, empty
bodies, cut downloads (Content-Length mismatch), and HTML error pages are
retried via ``src/fetchers/http.py`` (``retry_sync``).
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Callable, Optional

from src.fetchers.http import Retry, linear, retry_sync

RAD_HOST = "www.rad.cvm.gov.br"
DOWNLOAD_ATTEMPTS = 2
DOWNLOAD_RETRY_DELAY = 3.0
MAX_REDIRECTS = 5

#: url -> (body, content type). Raises on a failed or cut download.
Downloader = Callable[[str], tuple[bytes, str]]


class DownloadError(RuntimeError):
    """A RAD document download failed, was cut short, or returned HTML."""


class OffHost(DownloadError):
    """A link, or a redirect hop, that leaves https on the RAD host. Never retried."""


def _describe(exc: Optional[BaseException]) -> str:
    if exc is None:
        return "download failed"
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _check_rad(url: str) -> None:
    u = urllib.parse.urlparse(url)
    if u.hostname != RAD_HOST or u.scheme != "https":
        raise OffHost(f"not an https RAD link: {u.scheme}://{u.hostname}")


def _upgrade(url: str) -> str:
    """A stored ``http://`` link on the exact RAD host, fetched as ``https://``."""
    u = urllib.parse.urlparse(url)
    if u.scheme == "http" and u.hostname == RAD_HOST and not u.port:
        return urllib.parse.urlunparse(u._replace(scheme="https"))
    return url


def rad_downloader(
    timeout: float = 120.0,
    client: Any = None,
    *,
    attempts: int = DOWNLOAD_ATTEMPTS,
    retry_delay: float = DOWNLOAD_RETRY_DELAY,
) -> Downloader:
    """GET a RAD link over https only, on CVM's RAD host only, at every redirect hop
    (redirects are followed by hand, at most ``MAX_REDIRECTS``). A stored ``http://``
    RAD link is upgraded to ``https://`` before the fetch; a redirect to http or to
    another host raises ``OffHost``. A non-200, an empty body, a body shorter than
    its Content-Length or an HTML page raises (the filing is retried next run).
    ``client`` is an ``httpx.Client`` (tests pass a mock).
    """
    import httpx

    http = client or httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        headers={
            "User-Agent": "Mozilla/5.0 (silo-escritura-reader)",
            "Accept": "*/*",
        },
    )

    def fetch(url: str) -> Any:
        for _ in range(MAX_REDIRECTS + 1):
            _check_rad(url)
            r = http.get(url, follow_redirects=False)
            if not r.is_redirect:
                return r
            url = urllib.parse.urljoin(url, r.headers.get("location", ""))
        raise DownloadError(f"more than {MAX_REDIRECTS} redirects")

    def get(url: str) -> tuple[bytes, str]:
        target = _upgrade(url)
        _check_rad(target)

        def attempt(_n: int) -> tuple[bytes, str]:
            try:
                r = fetch(target)
                body = r.content
                if r.status_code != 200 or not body:
                    raise DownloadError(f"HTTP {r.status_code}, {len(body)} bytes")
                expected = r.headers.get("content-length")
                # bytes on the wire, before any decompression (a body not streamed: its length)
                got = r.num_bytes_downloaded or len(body)
                if expected and expected.isdigit() and int(expected) != got:
                    raise DownloadError(f"cut download: {got} of {expected} bytes")
                ctype = r.headers.get("content-type", "")
                if "html" in ctype.lower() or body[:512].lstrip().lower().startswith((b"<!doctype", b"<html")):
                    raise DownloadError("RAD answered an HTML page")
                return body, ctype
            except OffHost:
                raise
            except (httpx.HTTPError, DownloadError) as exc:
                raise Retry(exc) from exc

        return retry_sync(
            attempt,
            attempts=max(1, attempts),
            backoff=linear(retry_delay),
            exhausted=lambda last, _n: DownloadError(_describe(last)),
        )

    return get

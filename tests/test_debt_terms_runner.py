"""Offline tests for the shared debt-terms runner and host-pinned RAD fetcher (#1308)."""

from __future__ import annotations

import httpx
import pytest

from src.fetchers import rad_fetcher as R
from src.pipeline import debt_terms_runner as runner_mod
from src.pipeline import escritura_debt_terms_pipeline as EP
from src.pipeline import ingest_log

RAD_URL = "https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?numProtocolo=42"


def test_rad_downloader_reexported_from_escritura_pipeline():
    assert EP.rad_downloader is R.rad_downloader
    assert EP.DownloadError is R.DownloadError
    assert EP.OffHost is R.OffHost


def test_rad_downloader_retries_transient_error_then_succeeds():
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, content=b"unavailable")
        return httpx.Response(200, content=b"%PDF-1.4 ok", headers={"content-type": "application/pdf"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    get = R.rad_downloader(client=client, attempts=2, retry_delay=0.0)
    body, ctype = get(RAD_URL)
    assert attempts == 2
    assert body == b"%PDF-1.4 ok" and ctype == "application/pdf"


def test_rad_downloader_raises_after_exhausting_retries_on_html_or_cut():
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, content=b"<html>error</html>", headers={"content-type": "text/html"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    get = R.rad_downloader(client=client, attempts=2, retry_delay=0.0)
    with pytest.raises(R.DownloadError, match="HTML page"):
        get(RAD_URL)
    assert attempts == 2


def test_rad_downloader_never_retries_off_host_redirect():
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(302, headers={"location": "https://evil.example/doc.pdf"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    get = R.rad_downloader(client=client, attempts=3, retry_delay=0.0)
    with pytest.raises(R.OffHost):
        get(RAD_URL)
    assert attempts == 1


def test_rad_downloader_enforces_redirect_limit():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": str(request.url)})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    get = R.rad_downloader(client=client, attempts=1, retry_delay=0.0)
    with pytest.raises(R.DownloadError, match="redirects"):
        get(RAD_URL)


def test_split_csv_arg():
    assert runner_mod.split_csv_arg(None) is None
    assert runner_mod.split_csv_arg("") is None
    assert runner_mod.split_csv_arg(" , ") is None
    assert runner_mod.split_csv_arg("a, b ,c") == ["a", "b", "c"]


def test_runner_seam_injects_extractor_and_downloader():
    ext = lambda text: []  # noqa: E731
    dl = lambda url: (b"body", "application/pdf")  # noqa: E731
    r = runner_mod.DebtTermsRunner(EP.SPEC, conn=object(), extractor=ext, downloader=dl, model_id="m")
    assert r.resolve_extractor() is ext
    assert r.resolve_downloader(lambda: (_ for _ in ()).throw(AssertionError("default called"))) is dl


def test_run_cli_dry_run_exits_zero_on_ok_and_non_zero_on_error():
    class OkEx:
        def run(self, **kw):
            assert kw["dry_run"] is True
            return ingest_log.Outcome(0, "ok", "all good")

    class ErrEx:
        def run(self, **kw):
            assert kw["dry_run"] is True
            return ingest_log.Outcome(0, "error", "1 failed")

    out = runner_mod.run_cli(OkEx(), doc_type="fre_debt_terms", dry_run=True)
    assert out.status == "ok"
    with pytest.raises(SystemExit, match="fre_debt_terms ended error"):
        runner_mod.run_cli(ErrEx(), doc_type="fre_debt_terms", dry_run=True)

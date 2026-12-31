"""Headless-browser reads of ANBIMA's public debenture, CRI and CRA pages (#1006, #1014).

data.anbima.com.br is a Next.js site: plain HTTP returns an empty shell and its
JSON backend needs a token, so this drives Chromium with Playwright and reads
what the page renders. It never logs in, never asks for a token and never
touches the reCAPTCHA or the rules-acceptance link.

One call returns one ``PageCapture``: the page's visible text and every table,
header-first, so the parser finds columns by name, never by position. A page
that does not render raises ``AnbimaPageError``; nothing is filled in.

The browser is ``ANBIMA_CHROMIUM_PATH`` when set (a cloud sandbox with a
preinstalled Chromium), otherwise Playwright's own (``playwright install
chromium`` in CI).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

import httpx

from src.fetchers.http import Retry, linear, retry_async

logger = logging.getLogger(__name__)

BASE_URL = "https://data.anbima.com.br/debentures"
CRI_CRA_BASE_URL = "https://data.anbima.com.br/certificado-de-recebiveis"
CRI_CRA_RATES_URL = "https://www.anbima.com.br/pt_br/informar/precos-e-indices/precos/taxas-de-cri-e-cra/"
PAGES = ("caracteristicas", "agenda", "precos")
AGENDA_PAGE_SIZE = 100
LIST_PAGE_SIZE = 100
_SHOWN = re.compile(r"Exibindo\s+(\d+)\s*-\s*(\d+)\s+de\s+(\d+)\s+resultados")
# The site's "not found" page. Under a rendered asset header on the agenda tab it
# says the source publishes no agenda page for that code (#1411), which is not
# the same statement as "Nenhum" (no scheduled event).
NOT_FOUND = "Página não encontrada"
_UNPRICED = "Este ativo não é precificado pela ANBIMA"

# Every table on the page as {"headers": [...], "rows": [[...], ...]}.
_TABLES_JS = """() => [...document.querySelectorAll('table')].map(t => ({
  headers: [...t.querySelectorAll('thead th')].map(c => c.innerText.replace(/\\s+/g, ' ').trim()),
  rows: [...t.querySelectorAll('tbody tr')].map(r =>
    [...r.querySelectorAll('td')].map(c => c.innerText.replace(/\\s+/g, ' ').trim()))
}))"""
_FILLED_JS = """() => !(document.querySelector('main') || document.body).innerText
  .split('\\n').some(l => l.trim() === '--')"""
# A skeleton can have tbody/td before either prices table is populated.
# The rate name works for both reduced and detailed layouts, including CRI/CRA.
_RATE_TABLE_JS = r"""() => [...document.querySelectorAll('table')].some(t =>
  [...t.querySelectorAll('thead th')].some(h =>
    h.innerText.replace(/\s+/g, ' ').trim().toLowerCase() === 'taxa indicativa') &&
  [...t.querySelectorAll('tbody tr td')].some(c =>
    /^\d{2}\/\d{2}\/\d{4}$/.test(c.innerText.trim())))"""


def agenda_not_published(text: str, codigo: str) -> bool:
    """True when the asset header renders (the code on a line of its own) above
    the site's "not found" text. A code the site does not know shows the "not
    found" text alone, and that stays a failure."""
    lines = [line.strip() for line in text.splitlines()]
    if NOT_FOUND not in lines:
        return False
    return codigo.strip().upper() in (x.upper() for x in lines[:lines.index(NOT_FOUND)])


class AnbimaPageError(RuntimeError):
    """The page did not render what it should. Never read as an empty result."""


@dataclass
class PageCapture:
    codigo: str
    page: str
    url: str
    observed_at: datetime
    text: str
    tables: list = field(default_factory=list)
    total_rows: Optional[int] = None  # agenda: ANBIMA's own "de N resultados"
    not_published: bool = False  # agenda only: the asset renders, its agenda page does not exist

    @property
    def explicitly_unpriced(self) -> bool:
        """A denial beneath this code's header, distinct from a blank or loading tab."""
        header, marker, _ = self.text.partition(_UNPRICED)
        return self.page == "precos" and bool(marker) and self.codigo in header.splitlines()

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def _has_rendered_price_rows(capture: PageCapture) -> bool:
    """A dated row under populated headers is not a loading skeleton."""
    return any(
        any(h.strip() for h in table["headers"])
        and any(re.fullmatch(r"\d{2}/\d{2}/\d{4}", cell.strip())
                for row in table["rows"] for cell in row)
        for table in capture.tables
    )


class AnbimaDebentureFetcher:
    """Async context manager: one browser, ``concurrency`` tabs at most."""

    def __init__(self, *, concurrency: int = 2, timeout_s: float = 45.0,
                 rate_wait_s: float = 10.0, max_retries: int = 2,
                 executable_path: Optional[str] = None, base_url: str = BASE_URL,
                 ready_selector: str = "text=CNPJ"):
        # A CRI/CRA characteristics page prints the CNPJs without the word
        # "CNPJ", so it waits for its issue block instead.
        self.base_url = base_url
        self.ready_selector = ready_selector
        self.timeout_ms = int(timeout_s * 1000)
        self.rate_wait_ms = int(rate_wait_s * 1000)
        self.max_retries = max_retries
        self.executable_path = executable_path or os.getenv("ANBIMA_CHROMIUM_PATH") or None
        self._sem = asyncio.Semaphore(concurrency)
        self._pw = self._browser = None
        self._rates_task: Optional[asyncio.Task] = None

    async def __aenter__(self):
        from playwright.async_api import async_playwright  # optional dependency
        self._rates_task = None
        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(
            headless=True, executable_path=self.executable_path)
        return self

    async def __aexit__(self, *exc):
        if self._browser is not None:
            await self._browser.close()
        if self._pw is not None:
            await self._pw.stop()

    async def fetch_cri_cra_rates(self, codigo: str) -> PageCapture:
        """Share one dated publication across all conflicting cards in this scan."""
        if self._rates_task is None:
            self._rates_task = asyncio.create_task(self._download_rates())
        text, observed = await self._rates_task
        return PageCapture(codigo, "precos", CRI_CRA_RATES_URL, observed, text)

    async def _download_rates(self) -> tuple[str, datetime]:
        async with httpx.AsyncClient(timeout=self.timeout_ms / 1000) as client:
            async def attempt(_):
                try:
                    response = await client.get(CRI_CRA_RATES_URL)
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 429 or exc.response.status_code >= 500:
                        raise Retry(exc) from exc
                    raise AnbimaPageError(str(exc)) from exc
                except httpx.RequestError as exc:
                    raise Retry(exc) from exc
                return response.text, datetime.now(timezone.utc)

            return await retry_async(
                attempt, attempts=self.max_retries + 1, backoff=linear(2),
                exhausted=lambda last, n: AnbimaPageError(f"CRI/CRA rates failed after {n} attempts: {last}"),
            )

    async def fetch(self, codigo: str, page: str) -> PageCapture:
        if page not in PAGES:
            raise ValueError(f"unknown ANBIMA debenture page {page!r}")
        last: Exception | None = None
        unpriced = None
        for attempt in range(self.max_retries + 1):
            try:
                async with self._sem:
                    capture = await self._fetch_once(codigo, page)
                if page != "precos":
                    return capture
                if capture.explicitly_unpriced:
                    # A historical VNA can render before the indicative price.
                    # Keep the source statement if later attempts time out.
                    unpriced = capture
                elif _has_rendered_price_rows(capture):
                    return capture
                # Keep the final receipt (including raw skeleton) so the parser
                # records a parse_error, rather than silently returning no_data.
                if attempt == self.max_retries:
                    return capture
                logger.warning("ANBIMA %s/%s attempt %d: no rendered price rows; retrying",
                               codigo, page, attempt + 1)
                await asyncio.sleep(2 * (attempt + 1))
            except AnbimaPageError as exc:
                last = exc
                logger.warning("ANBIMA %s/%s attempt %d failed: %s", codigo, page, attempt + 1, exc)
                if attempt < self.max_retries:
                    await asyncio.sleep(2 * (attempt + 1))
        if unpriced is not None:
            return unpriced
        raise AnbimaPageError(f"{codigo}/{page}: {last}") from last

    async def _fetch_once(self, codigo: str, page: str) -> PageCapture:
        tab = await self._browser.new_page()
        try:
            if page == "agenda":
                return await self._agenda(tab, codigo)
            url = f"{self.base_url}/{codigo}/{page}"
            await self._goto(tab, url)
            if page == "caracteristicas":
                await self._wait(tab, self.ready_selector, url)
                # The page fills in progressively: '--' marks a value still
                # loading (a published blank is '-'). Never read it half-done.
                try:
                    await tab.wait_for_function(_FILLED_JS, timeout=self.timeout_ms)
                except Exception as exc:  # noqa: BLE001 — re-raised as a page failure
                    raise AnbimaPageError(f"{url}: values still loading ('--')") from exc
            else:
                # The detail page may explicitly deny a price without showing
                # any historical table. Still wait for a late indicative table.
                await self._wait(tab, f'table tbody tr td:visible, :text("{_UNPRICED}"):visible', url)
                try:
                    await tab.wait_for_function(_RATE_TABLE_JS, timeout=self.rate_wait_ms)
                except Exception:  # noqa: BLE001 — absence is the observed state
                    logger.info("ANBIMA %s/precos: no indicative-rate table rendered", codigo)
            return PageCapture(codigo, page, url, datetime.now(timezone.utc),
                               await self._text(tab), await tab.evaluate(_TABLES_JS))
        finally:
            await tab.close()

    async def _agenda(self, tab, codigo: str) -> PageCapture:
        texts, rows, headers, total, n = [], [], None, None, 1
        first_url = f"{self.base_url}/{codigo}/agenda?page=1&size={AGENDA_PAGE_SIZE}"
        while True:
            url = f"{self.base_url}/{codigo}/agenda?page={n}&size={AGENDA_PAGE_SIZE}"
            await self._goto(tab, url)
            await self._wait(tab, f"text=/Exibindo|Nenhum|{NOT_FOUND}/", url)
            text = await self._text(tab)
            texts.append(text)
            tables = await tab.evaluate(_TABLES_JS)
            shown = _SHOWN.search(text)
            if shown is None and NOT_FOUND in text:
                if n == 1 and agenda_not_published(text, codigo) and not any(t["rows"] for t in tables):
                    # Stop at once: no retry, no wait for a counter that never comes.
                    return PageCapture(codigo, "agenda", first_url, datetime.now(timezone.utc),
                                       text, [], not_published=True)
                raise AnbimaPageError(f"{url}: '{NOT_FOUND}' without the asset header")
            if shown is None:
                if not tables or not any(t["rows"] for t in tables):
                    total = 0  # a bond with no scheduled event says so; no counter
                    break
                raise AnbimaPageError(f"{url}: table rendered without its row counter")
            if not tables:
                raise AnbimaPageError(f"{url}: no agenda table")
            headers = headers or tables[0]["headers"]
            rows += tables[0]["rows"]
            total = int(shown.group(3))
            if int(shown.group(2)) >= total:
                break
            n += 1
        tables = [{"headers": headers or [], "rows": rows}] if headers else []
        return PageCapture(codigo, "agenda", first_url, datetime.now(timezone.utc),
                           "\n\f\n".join(texts), tables, total_rows=total)

    async def _goto(self, tab, url: str) -> None:
        try:
            await tab.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        except Exception as exc:  # noqa: BLE001 — re-raised as a page failure
            raise AnbimaPageError(f"{url}: navigation failed: {exc}") from exc

    async def _wait(self, tab, selector: str, url: str) -> None:
        try:
            await tab.wait_for_selector(selector, timeout=self.timeout_ms)
        except Exception as exc:  # noqa: BLE001 — re-raised as a page failure
            body = (await self._text(tab))[:200]
            if "Erro no sistema" in body:
                raise AnbimaPageError(f"{url}: ANBIMA returned 'Erro no sistema'") from exc
            raise AnbimaPageError(f"{url}: {selector!r} never rendered") from exc

    @staticmethod
    async def _text(tab) -> str:
        main = await tab.query_selector("main")
        return await (main.inner_text() if main else tab.inner_text("body"))

    async def list_codes(self) -> list:
        """Every code on ANBIMA's search list for this asset, with whether it
        is priced today. Raises unless the pages hold exactly the total that
        ANBIMA states, so a partial list is never read as the universe."""
        from src.parsers.anbima_listing import parse_listing

        kind = self.base_url.rstrip("/").rsplit("/", 1)[1]
        seen: dict = {}
        n, total, expect = 0, None, 1  # the search list counts pages from 0
        tab = await self._browser.new_page()
        try:
            while True:
                # Sorted by the unique code: the default CRI/CRA sort (issue
                # date) has ties, so its pages repeat and skip codes.
                url = (f"{self.base_url.rsplit('/', 1)[0]}/busca/{kind}?page={n}&size={LIST_PAGE_SIZE}"
                       "&field=codigo_b3&order=asc")
                listing = await self._list_page(tab, url, parse_listing)
                if listing.first != expect:
                    raise AnbimaPageError(f"{url}: shows {listing.first}-{listing.last}, expected {expect} first")
                expect = listing.last + 1
                if total is not None and listing.total != total:
                    raise AnbimaPageError(f"{url}: total changed from {total} to {listing.total} mid-list")
                total = listing.total
                for item in listing.items:
                    seen[item.codigo] = item
                if listing.last >= total:
                    break
                n += 1
        finally:
            await tab.close()
        if len(seen) != total:
            raise AnbimaPageError(f"{kind} list: {len(seen)} distinct codes, ANBIMA states {total}")
        return list(seen.values())

    async def _list_page(self, tab, url: str, parse_listing):
        """One search-list page, read again on the same budget as ``fetch``.

        The wait sees the word "Exibindo" before the parser needs the whole
        "Exibindo a - b de N resultados" counter and every card, so one
        half-rendered read ended the whole run on 2026-10-30 (#1387). A page
        that never reads whole still raises, with what it showed.
        """
        from src.parsers.anbima_debenture import AnbimaParseError

        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                await self._goto(tab, url)
                await self._wait(tab, "text=/Exibindo/", url)
                text = await self._text(tab)
                try:
                    return parse_listing(text)
                except AnbimaParseError as exc:
                    shown = " | ".join(x.strip() for x in text.splitlines() if "Exibindo" in x)[:200]
                    raise AnbimaPageError(f"{url}: {exc}; page showed {shown!r}") from exc
            except AnbimaPageError as exc:
                last = exc
                logger.warning("ANBIMA list page attempt %d failed: %s", attempt + 1, exc)
                await asyncio.sleep(2 * (attempt + 1))
        raise AnbimaPageError(f"list page: {last}") from last

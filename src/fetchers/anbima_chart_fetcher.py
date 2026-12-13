"""Read the 6-month price chart of one bond page (#1386).

The price page of each debenture and CRI/CRA draws a 6-month chart. The page
loads the chart's data itself, as JSON, from the site's backend; that backend
refuses a direct request without a token. So this opens the price page in
headless Chromium, as ``AnbimaDebentureFetcher`` does, and keeps the chart
response the page received. It never logs in and never asks for a token.

One call returns one ``ChartCapture``: the response body as received. A page
that never receives the chart with HTTP 200 raises ``AnbimaPageError``.
Nothing is filled in.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from src.fetchers.anbima_debenture_fetcher import AnbimaDebentureFetcher, AnbimaPageError

logger = logging.getLogger(__name__)

# The chart request the price page makes, e.g.
# .../debentures/AALM12/grafico-pu-historico-indicativo?periodo=6. The backend
# path for CRI/CRA ("certificado-recebiveis") differs from the page path, so
# the match is on the code and this name only.
CHART_PATH = "grafico-pu-historico-indicativo"
CHART_PERIOD = 6


def is_chart_response(url: str, codigo: str) -> bool:
    path, _, query = url.partition("?")
    return (path.endswith(f"/{codigo}/{CHART_PATH}")
            and f"periodo={CHART_PERIOD}" in query.split("&"))


@dataclass
class ChartCapture:
    codigo: str
    url: str           # the bond's price page that was opened
    chart_url: str     # the chart response the page received
    observed_at: datetime
    body: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.body.encode("utf-8")).hexdigest()


class AnbimaChartFetcher(AnbimaDebentureFetcher):
    """Async context manager: one browser, ``concurrency`` tabs at most."""

    async def fetch_chart(self, codigo: str) -> ChartCapture:
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with self._sem:
                    return await self._chart_once(codigo)
            except AnbimaPageError as exc:
                last = exc
                logger.warning("chart %s attempt %d failed: %s", codigo, attempt + 1, exc)
                await asyncio.sleep(2 * (attempt + 1))
        raise AnbimaPageError(f"{codigo}/chart: {last}") from last

    async def _chart_once(self, codigo: str) -> ChartCapture:
        url = f"{self.base_url}/{codigo}/precos"
        tab = await self._browser.new_page()
        try:
            try:
                # The page may repeat the request after a refusal (HTTP 418 was
                # seen once in a burst), so wait for the answer that succeeded.
                async with tab.expect_response(
                        lambda r: is_chart_response(r.url, codigo) and r.status == 200,
                        timeout=self.timeout_ms) as info:
                    await self._goto(tab, url)
                response = await info.value
            except AnbimaPageError:
                raise
            except Exception as exc:  # noqa: BLE001 — re-raised as a page failure
                raise AnbimaPageError(f"{url}: the page never loaded its chart data with HTTP 200") from exc
            try:
                body = await response.text()
            except Exception as exc:  # noqa: BLE001 — re-raised as a page failure
                raise AnbimaPageError(f"{url}: chart body unreadable: {exc}") from exc
            return ChartCapture(codigo, url, response.url, datetime.now(timezone.utc), body)
        finally:
            await tab.close()

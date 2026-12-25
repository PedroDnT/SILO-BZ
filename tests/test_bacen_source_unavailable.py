"""BACEN down (an XML or HTML page instead of JSON) is named as the source's outage (#1460).

On 2026-12-16 the daily run went red on SGS 432 with "response is not JSON:
<?xml ...>" and PTAX and Expectativas failed beside it. The source was down; the
audit row read like a bug of ours. The outage now has its own type and text.
What is red does not change: it raises and the audit row ends `error`.

HTTP and Postgres are mocked.
"""

from __future__ import annotations

from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src.fetchers.bacen_fetcher import (
    BacenClient,
    BacenFetchError,
    BacenHostUnresolved,
    BacenSourceUnavailable,
)
from src.pipeline.bacen_pipeline import COMMODITY_SERIES, PTAX_CURRENCIES, BacenIngestor
from src.pipeline.ingest_log import Outcome

XML = '<?xml version="1.0" encoding="pt-br"?>\n<erro>indisponivel</erro>'
HTML = "\n<!DOCTYPE html><html><title>BCB</title></html>"
TRUNCATED = '[{"data": "04/08/2026", "val'
DOWN = "fonte fora do ar"


def _sgs():
    return BacenClient().get_sgs_series({"SELIC_META": 432}, start="2026-08-04")


def _olinda():
    return BacenClient().get_ptax_moeda_periodo("USD", "2026-08-04", "2026-08-05")


SGS_OK = [{"data": "04/08/2026", "valor": "14.25"}]
OLINDA_OK = {"value": [{"cotacaoVenda": 5.11}]}
PATHS = pytest.mark.parametrize("fetch, good", [(_sgs, SGS_OK), (_olinda, OLINDA_OK)], ids=["sgs", "olinda"])


@pytest.fixture(autouse=True)
def two_attempts(monkeypatch):
    monkeypatch.setenv("BACEN_OLINDA_MAX_RETRIES", "2")
    monkeypatch.setenv("BACEN_OLINDA_RETRY_DELAY", "0")


@pytest.fixture
def serve(monkeypatch):
    """serve(*answers): each request gets the next answer; the last one repeats."""
    def install(*answers: httpx.Response) -> List[str]:
        hits: List[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            hits.append(str(request.url))
            return answers[min(len(hits), len(answers)) - 1]

        orig = httpx.AsyncClient
        monkeypatch.setattr(
            "httpx.AsyncClient",
            lambda *a, **kw: orig(*a, **{**kw, "transport": httpx.MockTransport(handler)}),
        )
        return hits
    return install


# ── fetcher ───────────────────────────────────────────────────────────────


@PATHS
@pytest.mark.parametrize("status, body", [(200, XML), (200, HTML), (503, HTML)],
                         ids=["xml", "html", "503 html"])
async def test_a_page_on_every_try_is_the_sources_outage(serve, fetch, good, status, body):
    hits = serve(httpx.Response(status, text=body))
    with pytest.raises(BacenSourceUnavailable, match="failed after 2 attempts"):
        await fetch()
    assert len(hits) == 2


@PATHS
async def test_a_page_then_good_json_lands(serve, fetch, good):
    hits = serve(httpx.Response(200, text=XML), httpx.Response(200, json=good))
    assert len(await fetch()) == 1
    assert len(hits) == 2


@PATHS
@pytest.mark.parametrize("answers", [
    [httpx.Response(200, text=TRUNCATED)],
    [httpx.Response(503, text="unavailable")],
    [httpx.Response(404, text=HTML)],
    [httpx.Response(200, text=XML), httpx.Response(200, text=TRUNCATED)],
], ids=["truncated json", "503 no page", "404 page", "page then truncated"])
async def test_any_other_bad_answer_stays_a_plain_fetch_error(serve, fetch, good, answers):
    serve(*answers)
    with pytest.raises(BacenFetchError) as exc:
        await fetch()
    assert type(exc.value) is BacenFetchError


def test_the_outage_is_a_fetch_error_and_not_the_tolerated_one():
    assert issubclass(BacenSourceUnavailable, BacenFetchError)
    assert not issubclass(BacenSourceUnavailable, BacenHostUnresolved)


# ── pipeline ──────────────────────────────────────────────────────────────


def _ingestor() -> BacenIngestor:
    ing = BacenIngestor(client=MagicMock(), bacen_client=BacenClient())
    ing._last_sgs_landing = MagicMock(return_value=None)
    return ing


async def _backfill(ing: BacenIngestor):
    """Run all three sources; returns (raised error, final audit rows, data tables written)."""
    log: List[Dict[str, Any]] = []
    with patch("src.pipeline.ingest_log.upsert_rows",
               side_effect=lambda c, t, rows, **kw: log.extend(rows) or len(rows)), \
         patch("src.pipeline.bacen_pipeline.upsert_rows") as data:
        with pytest.raises(ExceptionGroup) as exc:
            await ing.backfill(start="2026-08-04")
    data.assert_not_called()
    return exc.value, {r["doc_type"]: r for r in log if r["status"] != "running"}


@pytest.mark.parametrize("last_ok_today", [False, True])
async def test_the_run_stays_red_and_every_row_says_the_source_is_down(serve, last_ok_today):
    from datetime import datetime, timezone

    serve(httpx.Response(200, text=XML))
    ing = _ingestor()
    if last_ok_today:  # a recent good load does not buy tolerance, unlike BacenHostUnresolved
        ing._last_sgs_landing.return_value = datetime.now(timezone.utc).date()
    err, rows = await _backfill(ing)

    assert set(rows) == {"sgs", "ptax", "expectativas"}
    for row in rows.values():
        assert (row["status"], row["rows_upserted"]) == ("error", 0)
        assert DOWN in row["error_msg"]
    assert str(err).count(DOWN) == 3  # the text run_daily prints in its summary


async def test_truncated_json_is_not_reported_as_an_outage(serve):
    serve(httpx.Response(200, text=TRUNCATED))
    err, rows = await _backfill(_ingestor())
    assert {r["status"] for r in rows.values()} == {"error"}
    assert DOWN not in str(err) and not any(DOWN in r["error_msg"] for r in rows.values())


async def test_an_outage_does_not_hide_another_failure_beside_it():
    ing = _ingestor()
    ing._client = MagicMock()
    ing._client.get_ptax_moeda_periodo = AsyncMock(side_effect=[
        BacenSourceUnavailable("page"), BacenFetchError("truncated"),
        *[BacenSourceUnavailable("page")] * (len(PTAX_CURRENCIES) - 2),
    ])
    with pytest.raises(RuntimeError, match="first error: .*truncated") as exc:
        await ing.ingest_ptax("2026-08-04")
    assert DOWN not in str(exc.value)


async def test_the_commodity_set_down_ends_error_and_says_so():
    ing = _ingestor()
    ing._client = MagicMock()

    async def fetch(codes, start, end):
        if codes is COMMODITY_SERIES:
            raise BacenSourceUnavailable("page")
        return []

    ing._client.get_sgs_series = fetch
    out = await ing.ingest_sgs("2026-08-04")
    assert isinstance(out, Outcome) and out.status == "error"
    assert DOWN in out.error

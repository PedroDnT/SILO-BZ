"""
Tesouro Direto ingestor — the Treasury's daily posted rates and prices per
title into ``tesouro_direto_daily``.

Fetching and parsing are src/fetchers/tesouro_direto_fetcher.py; audit rows go
through src/pipeline/ingest_log under entity ``tesouro`` / doc_type
``td_precos`` (one row per run).

The source is one CSV with the whole history (~180k rows), so both modes
download the same file. The daily mode upserts only the base dates of the last
``DAILY_LOOKBACK_DAYS`` days: that lands the new session, heals a missed day and
picks up a recent revision without rewriting 20 years of rows every morning.
The backfill upserts every row.

    python -m src.pipeline.tesouro_pipeline            # daily window
    python -m src.pipeline.tesouro_pipeline --backfill # whole history
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import date, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.fetchers.tesouro_direto_fetcher import TesouroUnreachable, fetch_csv, parse_csv  # noqa: E402
from src.pipeline.ingest_log import Outcome, audited, describe  # noqa: E402
from src.store.pg_client import get_pg_client, upsert_rows  # noqa: E402

_pg_upsert_rows = upsert_rows

logger = logging.getLogger(__name__)

TABLE = "tesouro_direto_daily"
CONFLICT_COLUMNS = "tipo_titulo,data_vencimento,data_base"
LOG_ENTITY = "tesouro"
LOG_DOC_TYPE = "td_precos"

# 30 calendar days: about 20 sessions. The file is published the business day
# after each session, so a week of missed runs still heals.
DAILY_LOOKBACK_DAYS = 30

# Outage policy (#1201), the same shape as BACEN's SGS policy (#537). Since
# 2026-11-22 the host refuses GitHub's runners on most mornings, even after
# 6 attempts over about 7.5 min. A daily run that cannot connect ends its audit
# row `skipped` instead of failing the whole run, but only while the last
# successful load is at most TOLERATE_DAYS_DEFAULT days old. After that it
# raises again, so a host that is gone for good cannot go quiet. The 30-day
# window above heals the missed days on the next good run. The backfill never
# tolerates.
TOLERATE_DAYS_DEFAULT = 3  # TESOURO_TOLERATE_DAYS; 0 = never tolerate


def _env_days(name: str, default: int) -> int:
    """A non-negative day count from the environment. A mistyped value raises."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        days = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number of days, got {raw!r}") from None
    if days < 0:
        raise ValueError(f"{name} must not be negative, got {days}")
    return days


class TesouroIngestor:
    """Downloads the Tesouro Direto file and upserts it.

    Example::

        await TesouroIngestor().daily_update()
    """

    def __init__(
        self,
        *,
        client: Optional[Any] = None,
        fetch: Optional[Callable[[], Awaitable[bytes]]] = None,
        parse: Optional[Callable[..., tuple]] = None,
    ) -> None:
        self._pg = client if client is not None else get_pg_client()
        self._fetch = fetch
        self._parse = parse

    def _upsert(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        *,
        conflict_columns: Optional[str] = None,
    ) -> int:
        if upsert_rows is _pg_upsert_rows and callable(
            getattr(type(self._pg), "upsert_rows", None)
        ):
            return self._pg.upsert_rows(table, rows, conflict_columns=conflict_columns)
        return upsert_rows(self._pg, table, rows, conflict_columns=conflict_columns)

    def _last_ok_load(self) -> Optional[date]:
        """UTC date of the newest successful load that wrote rows, else None.

        A failed read raises: the tolerance below is decided from it and may
        not be guessed.
        """
        with self._pg.cursor() as cur:
            cur.execute(
                "SELECT max(finished_at) FROM cvm_ingest_log"
                " WHERE entity=%s AND doc_type=%s AND status='ok' AND rows_upserted > 0",
                (LOG_ENTITY, LOG_DOC_TYPE),
            )
            (when,) = cur.fetchone()
        return when.astimezone(timezone.utc).date() if when else None

    async def ingest(self, since: Optional[date], tolerate: bool = False) -> Union[int, Outcome]:
        fetch_fn = self._fetch or fetch_csv
        parse_fn = self._parse or parse_csv
        try:
            raw = await fetch_fn()
        except TesouroUnreachable as exc:
            if not tolerate:
                raise
            days = _env_days("TESOURO_TOLERATE_DAYS", TOLERATE_DAYS_DEFAULT)
            last_ok = self._last_ok_load()
            today = date.today()
            if days > 0 and last_ok is not None and (today - last_ok).days <= days:
                note = (
                    f"Tesouro host unreachable; last good load {last_ok.isoformat()}, "
                    f"tolerated for {days} days, the 30-day window heals the gap: {describe(exc)}"
                )
                logger.warning("Tesouro Direto skipped: %s", note)
                return Outcome(0, "skipped", note)
            raise
        rows, dropped = parse_fn(raw, since=since)
        if dropped:
            logger.warning("Tesouro Direto: %d row(s) failed validation and were dropped", dropped)
        n = self._upsert(TABLE, rows, conflict_columns=CONFLICT_COLUMNS)
        logger.info("Tesouro Direto since=%s: %d rows", since or "all", n)
        return n

    async def _run(self, since: Optional[date], label: str, tolerate: bool = False) -> Dict[str, int]:
        anchor = since or date.today()
        rows = await audited(
            self._pg, LOG_ENTITY, LOG_DOC_TYPE,
            lambda: self.ingest(since, tolerate=tolerate),
            period_year=anchor.year, period_month=anchor.month,
        )
        logger.info("Tesouro Direto %s done: %s=%d", label, TABLE, rows)
        return {TABLE: rows}

    async def daily_update(self) -> Dict[str, int]:
        """Base dates of the last ``DAILY_LOOKBACK_DAYS`` days."""
        return await self._run(date.today() - timedelta(days=DAILY_LOOKBACK_DAYS), "daily", tolerate=True)

    async def backfill(self) -> Dict[str, int]:
        """Every row of the file, from 2004-12-31."""
        return await self._run(None, "backfill")


def main(argv: Optional[list] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--backfill", action="store_true", help="Upsert the whole history")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ingestor = TesouroIngestor()
    asyncio.run(ingestor.backfill() if args.backfill else ingestor.daily_update())


if __name__ == "__main__":
    main()

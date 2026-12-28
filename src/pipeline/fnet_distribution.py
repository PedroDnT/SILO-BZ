"""FNET distributions: land the structured distribution notices (#1433).

Design: #1420 (design note and the owner's decisions of 2026-12-12). Fetching
is ``FnetFetcher.download``; the parse is ``src/parsers/fnet_distribution.py``;
the tables are migration 107.

The queue is derived, never stored: every ``fnet_document`` with
``tipo_documento = 'Rendimentos e Amortizações'`` delivered in the window that
has no ``fnet_distribution_body`` row at the current ``PARSER_VERSION``, newest
first.

* A document never downloaded is downloaded (1 request/s, the fetcher's pace).
  The body is stored as served (owner decision 4), whatever it parses to.
* A document stored at an older parser version is re-parsed from the stored
  body: no download. So is a landed document, of any delivery day, whose
  ``cnpjFundo`` link arrived later and names another CNPJ: it becomes
  ``declared_mismatch`` and its events go. The other way too: a
  ``declared_mismatch`` body whose register now links the CNPJ it declares is
  re-parsed and lands its events (#1445).
* Each document's events are rewritten whole, in one transaction with its
  body row: a failed write leaves the stored events and body as they were,
  and the document stays in the queue.
* Every version lands; the effective one is chosen by the chain key
  (``fnet_distribution.effective_events``). A month with no notice has no
  row, never a zero.
* Each run is capped (``--max-docs``, ``FNET_DISTRIBUTION_MAX_DOCS``, default
  300) and time-budgeted (``--budget-minutes``, default 20). What is left stays
  queued, and the log says how many.
* A failed download does not abandon the rest: the run moves on, then raises
  ``FnetDistributionIncomplete`` naming every failure (an ``error`` audit row).
  Three failures in a row stop the run early.

The daily run takes the last ``DEFAULT_LOOKBACK_DAYS`` delivery days, today
included (``daily_window``). Only the watchdog (``--recovery``) also restricts
late fund-link corrections to these days and reports deferred work as an error.
History is
``backfill.yml`` with ``fnet_distribution`` over ``fnet_start..fnet_end``.

One ``cvm_ingest_log`` row per run, entity ``fnet``, doc_type
``distribution``, period = the window's start month.

    python -m src.pipeline.fnet_distribution                     # daily: the last 7 delivery days
    python -m src.pipeline.fnet_distribution --from 2025-01-01 --to 2025-12-31 --max-docs 0
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import os
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

from src.fetchers.fnet_fetcher import FnetFetcher
from src.parsers import fnet_distribution as fd
from src.pipeline.ingest_log import Outcome, audited
from src.store.pg_client import execute_upsert, get_pg_client, transaction, upsert_rows

logger = logging.getLogger(__name__)

LOG_ENTITY = "fnet"
DOC_DISTRIBUTION = "distribution"
BODY_TABLE = "fnet_distribution_body"
EVENT_TABLE = "fnet_distribution"
BODY_CONFLICT = "fnet_id"
EVENT_CONFLICT = "fnet_id,isin,event_kind,base_date"

# FNET's label as the register stores it.
TIPO_DOCUMENTO = "Rendimentos e Amortizações"

DEFAULT_LOOKBACK_DAYS = 7
DEFAULT_MAX_DOCS = 300
DEFAULT_BUDGET_MINUTES = 20.0
MAX_CONSECUTIVE_FAILURES = 3

_QUEUE_SQL = """
SELECT d.fnet_id,
       d.delivered_at::date AS delivery_day,
       b.parser_version AS stored_version,
       ARRAY(SELECT l.filter_value FROM fnet_document_filter l
             WHERE l.fnet_id = d.fnet_id AND l.filter_name = 'cnpjFundo'
             ORDER BY l.filter_value) AS linked_cnpjs
FROM fnet_document d
LEFT JOIN fnet_distribution_body b ON b.fnet_id = d.fnet_id
WHERE d.tipo_documento = %(tipo_documento)s
  AND ((d.delivered_at >= %(start)s
        AND d.delivered_at < %(stop)s
        AND (b.fnet_id IS NULL OR b.parser_version < %(parser_version)s))
       -- Any delivery day: a body landed before the sweep linked its fund,
       -- whose link now names another CNPJ. Re-parsed from the stored body,
       -- it becomes declared_mismatch and its events are removed.
       OR (b.parse_status = 'ok'
           AND EXISTS (SELECT 1 FROM fnet_document_filter l
                       WHERE l.fnet_id = d.fnet_id AND l.filter_name = 'cnpjFundo')
           AND NOT EXISTS (SELECT 1 FROM fnet_document_filter l
                           WHERE l.fnet_id = d.fnet_id AND l.filter_name = 'cnpjFundo'
                             AND l.filter_value = b.declared_cnpj))
       -- Any delivery day: a body stored as declared_mismatch whose register
       -- now links the CNPJ it declares (#1445). Re-parsed from the stored
       -- body, it lands its events.
       OR (b.parse_status = 'declared_mismatch'
           AND EXISTS (SELECT 1 FROM fnet_document_filter l
                       WHERE l.fnet_id = d.fnet_id AND l.filter_name = 'cnpjFundo'
                             AND l.filter_value = b.declared_cnpj)))
ORDER BY d.delivered_at DESC, d.fnet_id DESC
"""


class FnetDistributionIncomplete(RuntimeError):
    """One or more documents failed; the run's audit row is ``error``.

    ``rows`` is what the run stored, recorded by ``audited`` as ``rows_upserted``.
    """

    def __init__(self, message: str, rows: int = 0):
        super().__init__(message)
        self.rows = rows


def body_row(fnet_id: int, content: bytes, ctype: Optional[str], filename: Optional[str],
             p: fd.ParsedNotice) -> Dict[str, Any]:
    """The ``fnet_distribution_body`` row for one body and its parse."""
    return {
        "fnet_id": fnet_id,
        "content": content,
        "content_type": ctype,
        "filename": filename,
        "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "root_element": p.root_element,
        "declared_cnpj_raw": p.declared_cnpj_raw,
        "declared_cnpj": p.declared_cnpj,
        "informed_on": p.informed_on,
        "parse_status": p.parse_status,
        "detail": "; ".join(x for x in [p.detail, *p.dropped] if x) or None,
        "n_events": len(p.events) if p.ok else None,
        "n_dropped": len(p.dropped) if p.ok else None,
        "parser_version": fd.PARSER_VERSION,
        "parsed_at": datetime.now(timezone.utc),
    }


def event_rows(fnet_id: int, p: fd.ParsedNotice) -> List[Dict[str, Any]]:
    """The ``fnet_distribution`` rows of one parsed body (none unless it parsed ok)."""
    if not p.ok:
        return []
    return [{"fnet_id": fnet_id, **e} for e in p.events]


class FnetDistributionIngestor:
    """Work the distribution-notice queue for one delivery window.

    Example::

        ing = FnetDistributionIngestor(max_docs=300, budget_minutes=20)
        await ing.update(date(2026, 12, 1), date.today())
    """

    def __init__(
        self,
        fetcher: Optional[FnetFetcher] = None,
        *,
        max_docs: int = DEFAULT_MAX_DOCS,
        budget_minutes: float = DEFAULT_BUDGET_MINUTES,
        clock: Callable[[], float] = time.monotonic,
        recovery: bool = False,
    ) -> None:
        self._fetcher = fetcher or FnetFetcher()
        self._pg = get_pg_client()
        self._max_docs = max_docs          # 0 = no cap
        self._budget = budget_minutes * 60
        self._clock = clock
        self._recovery = recovery
        self._stored = 0

    # ── storage ──────────────────────────────────────────────────────────

    def queue(self, start: date, end: date) -> List[Dict[str, Any]]:
        params = {
            "tipo_documento": TIPO_DOCUMENTO,
            "start": start,
            "stop": end + timedelta(days=1),
            "parser_version": fd.PARSER_VERSION,
        }
        with self._pg.cursor() as cur:
            cur.execute(_QUEUE_SQL, params)
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def _stored_body(self, fnet_id: int) -> Optional[tuple]:
        with self._pg.cursor() as cur:
            cur.execute("SELECT content, content_type, filename FROM fnet_distribution_body "
                        "WHERE fnet_id = %s", (fnet_id,))
            return cur.fetchone()

    def _store(self, fnet_id: int, events: List[Dict[str, Any]], body: Dict[str, Any]) -> None:
        """Replace a document's events and write its body row, all or nothing."""
        with transaction(self._pg) as cur:
            cur.execute("DELETE FROM fnet_distribution WHERE fnet_id = %s", (fnet_id,))
            n = execute_upsert(cur, EVENT_TABLE, events, EVENT_CONFLICT)
            n += execute_upsert(cur, BODY_TABLE, [body], BODY_CONFLICT)
        self._stored += n

    # ── one document ─────────────────────────────────────────────────────

    async def land(self, http: Any, cand: Dict[str, Any]) -> fd.ParsedNotice:
        """Get, parse and store one document. Returns its parse."""
        fnet_id = cand["fnet_id"]
        stored = self._stored_body(fnet_id) if cand.get("stored_version") is not None else None
        if stored is not None:
            content, ctype, filename = bytes(stored[0]), stored[1], stored[2]
        else:
            content, ctype, filename = await self._fetcher.download(http, fnet_id)
        parsed = fd.parse_notice(content, ctype, cand.get("linked_cnpjs") or ())
        # One transaction: until the body row lands at this version the
        # document stays queued, and a failed write erases nothing.
        self._store(fnet_id, event_rows(fnet_id, parsed),
                    body_row(fnet_id, content, ctype, filename, parsed))
        return parsed

    # ── the run ──────────────────────────────────────────────────────────

    async def _run(self, start: date, end: date) -> Outcome:
        self._stored = 0
        if self._recovery and (start, end) != daily_window(date.today()):
            raise ValueError("Recovery requires the current delivery window")
        work = self.queue(start, end)
        # The two link-repair branches of the SQL intentionally span all dates
        # for ordinary runs. Filter before the cap, downloads and any writes.
        eligible = ([c for c in work if start <= c["delivery_day"] <= end]
                    if self._recovery else work)
        deferred = len(work) - len(eligible)
        todo = eligible[: self._max_docs] if self._max_docs else eligible
        deadline = self._clock() + self._budget
        statuses: Dict[str, int] = {}
        dropped: List[str] = []
        failed: List[str] = []
        streak = 0
        done = 0
        async with self._fetcher.client() as http:
            for c in todo:
                if self._clock() >= deadline:
                    logger.warning("FNET distribution: the %.0f-minute budget is spent", self._budget / 60)
                    break
                try:
                    parsed = await self.land(http, c)
                except Exception as exc:
                    failed.append(f"{c['fnet_id']}: {exc!r}")
                    logger.error("FNET distribution %s failed: %r", c["fnet_id"], exc)
                    streak += 1
                    if streak >= MAX_CONSECUTIVE_FAILURES:
                        logger.error("FNET distribution: %d failures in a row; stopping this run", streak)
                        break
                    continue
                streak = 0
                done += 1
                statuses[parsed.parse_status] = statuses.get(parsed.parse_status, 0) + 1
                dropped.extend(f"{c['fnet_id']} {d}" for d in parsed.dropped)
        left = len(work) - done
        not_ok = {s: n for s, n in statuses.items() if s != fd.PARSE_OK}
        logger.info("FNET distribution %s..%s: %d queued, %d landed %s, %d events dropped, "
                    "%d failed, %d left in the queue",
                    start, end, len(work), done, statuses, len(dropped), len(failed), left)
        for d in dropped:
            logger.warning("FNET distribution dropped an event: %s", d)
        notes = []
        if not_ok:
            notes.append("bodies not landed as events: "
                         + ", ".join(f"{s} {n}" for s, n in sorted(not_ok.items())))
        if dropped:
            notes.append(f"{len(dropped)} event(s) dropped: " + "; ".join(dropped[:20]))
        if deferred:
            notes.insert(0, f"{deferred} out-of-window link repair(s) deferred to regular ingest")
        if self._recovery and left > len(failed) + deferred:
            notes.append("Recovery budget exhausted with pending documents")
        if failed or (self._recovery and left):
            raise FnetDistributionIncomplete(
                f"FNET distribution {start}..{end}: {len(failed)} document(s) failed "
                f"({self._stored} rows stored from the rest; {left} left in the queue). "
                + "; ".join(failed + notes),
                rows=self._stored,
            )
        return Outcome(rows=self._stored, status="ok", error="; ".join(notes) or None)

    async def run(self, start: date, end: date) -> int:
        """Work the queue for delivery days ``start..end``. Returns rows stored."""
        return (await self._run(start, end)).rows

    async def update(self, start: date, end: date) -> int:
        """Work the queue under one audit row (entity fnet, doc_type distribution)."""
        return await audited(
            self._pg, LOG_ENTITY, DOC_DISTRIBUTION,
            lambda: self._run(start, end),
            period_year=start.year, period_month=start.month, upsert=upsert_rows,
        )


def _env_number(name: str, default: float, cast: Callable[[str], Any]) -> Any:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    value = cast(raw)  # a malformed setting raises: never run with a guessed one
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {raw!r}")
    return value


def daily_window(end: date, days: int = DEFAULT_LOOKBACK_DAYS) -> tuple[date, date]:
    """The inclusive delivery window of ``days`` days that ends on ``end``.

    ``daily_window(date(2026, 12, 14))`` is 2026-12-08..2026-12-14: 7 days.
    """
    return end - timedelta(days=days - 1), end


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m src.pipeline.fnet_distribution",
                                description="FNET distribution notices (Rendimentos e Amortizações).")
    p.add_argument("--from", dest="start", type=date.fromisoformat,
                   help=f"first delivery day (default: the last {DEFAULT_LOOKBACK_DAYS} days through --to)")
    p.add_argument("--to", dest="end", type=date.fromisoformat, help="last delivery day (default today)")
    p.add_argument("--max-docs", type=int, help="documents to land this run; 0 = no cap")
    p.add_argument("--budget-minutes", type=float, help="stop taking new documents after this long")
    p.add_argument("--recovery", action="store_true", help="watchdog only, fixed window and caps")
    args = p.parse_args(argv)
    if args.recovery and any(v is not None for v in (args.start, args.end, args.max_docs, args.budget_minutes)):
        p.error("--recovery cannot be combined with date or budget overrides")
    return args


async def _main(argv: Optional[Sequence[str]] = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    args = _parse_args(argv)
    end = args.end or date.today()
    start = args.start or daily_window(end)[0]
    if start > end:
        raise SystemExit(f"--from {start} is after --to {end}")
    if args.recovery:
        # Do not inherit unlimited backfill settings from the environment.
        rows = await FnetDistributionIngestor(recovery=True).update(start, end)
        logger.info("FNET distribution recovery done: %d rows stored", rows)
        return
    max_docs = args.max_docs if args.max_docs is not None else _env_number(
        "FNET_DISTRIBUTION_MAX_DOCS", DEFAULT_MAX_DOCS, int)
    budget = args.budget_minutes if args.budget_minutes is not None else _env_number(
        "FNET_DISTRIBUTION_BUDGET_MINUTES", DEFAULT_BUDGET_MINUTES, float)
    if max_docs < 0 or budget <= 0:
        raise SystemExit("--max-docs must be >= 0 and --budget-minutes > 0")
    rows = await FnetDistributionIngestor(max_docs=max_docs, budget_minutes=budget).update(start, end)
    logger.info("FNET distribution done: %d rows stored", rows)


if __name__ == "__main__":
    asyncio.run(_main())

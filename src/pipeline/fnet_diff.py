"""FNET restatement diffs: what a fund changed between versions (backlog B4, slice 1).

The design and Pedro's decisions of 2026-09-26 are docs/planning/DOCUMENTS.md.
Fetching is ``FnetFetcher.download``; parsing and the diff are
src/parsers/fnet_xml.py; the tables are migration 46.

The queue is derived, never stored: every FIDC informe mensal in the register
(``fnet_document``, tipoFundo link 2) with ``versao`` > 1, delivered in the
window, that has no terminal pair row at the current ``DIFF_VERSION`` against
the predecessor it pairs with today. Analytical 24's private resolver uses
the same fund, category, type, species and reference, highest lower version
and latest strictly earlier delivery. An ambiguous order or link stays in
the register without asserting a pair. Legacy terminals failing revalidation
are held for review without an implicit re-download.

* A document that cannot be paired yet (no cnpjFundo link: the fortnightly
  sweep has not reached its fund; no reference; no lower version in the
  register) gets a pair row saying so, costs no download, and is re-tried on
  every run.
* A pairable one downloads both bodies (1 request/s, the fetcher's pace) and
  gets one terminal pair row: ``compared`` with its diff rows, or why not
  (``body_not_xml``, ``parse_error``, ``unsupported_root``,
  ``declared_mismatch``, ``body_hash_mismatch``).
* Raw XML is not kept (decision 2 (b)). A body already stored whose re-fetch
  hashes differently is a finding: logged, the stored row kept, the pair
  ``body_hash_mismatch``. It is never overwritten.
* Each run is capped (``--max-docs``, ``FNET_DIFF_MAX_DOCS``, default 200) and
  time-budgeted (``--budget-minutes``, ``FNET_DIFF_BUDGET_MINUTES``, default
  30), newest restatement group first. What the cap or budget leaves stays in
  the queue for the next run, and the log says how many.
* A failed download does not abandon the rest: the run moves on, then raises
  ``FnetDiffIncomplete`` naming every failure. Routine runs can defer a pair
  when every attempt to download one of its bodies returns HTML or empty
  content with HTTP 200. The audit note names the pair and the failed body,
  and the pair stays in the queue. Three failures in a row, including
  deferrals, stop the run early and leave an ``error`` audit row. An unavailable
  body is retried on the next run and counts once per consecutive streak.

One ``cvm_ingest_log`` row per run, entity ``fnet``, doc_type ``diff``, period
= the window's start month.

    python -m src.pipeline.fnet_diff                       # daily: 2026-01-01..today
    python -m src.pipeline.fnet_diff --from 2026-01-01 --to 2026-06-30 --max-docs 0
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import os
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from src.fetchers.fnet_fetcher import FnetDocumentUnavailable, FnetFetcher
from src.parsers import fnet_xml
from src.pipeline.ingest_log import Outcome, audited
from src.store.pg_client import execute_upsert, get_pg_client, transaction, upsert_rows

logger = logging.getLogger(__name__)

LOG_ENTITY = "fnet"
DOC_DIFF = "diff"
BODY_TABLE = "fnet_document_body"
PAIR_TABLE = "fnet_document_pair"
DIFF_TABLE = "fnet_document_diff"
BODY_CONFLICT = "fnet_id"
PAIR_CONFLICT = "fnet_id,prev_fnet_id"
DIFF_CONFLICT = "fnet_id,prev_fnet_id,field_path"
PAIR_RULE = "group_key_v2"

# Slice 1: the FIDC informe mensal. FNET's label as the register stores it
# (``_clean`` strips its trailing space) and the tipoFundo link 2 = FIDC.
TIPO_DOCUMENTO = "Informe Mensal Estruturado"
TIPO_FUNDO = "2"

# Decision 6: 2026 only for now; older years are OPEN_ITEMS.md row 2f.
DEFAULT_FROM = date(2026, 1, 1)
DEFAULT_MAX_DOCS = 200
DEFAULT_BUDGET_MINUTES = 30.0
MAX_CONSECUTIVE_FAILURES = 3
# Parsed bodies kept in memory: the queue runs a group's versions together,
# newest first, so v3's predecessor is v2's own body a moment later.
_CACHE_SIZE = 32

# Outcomes that need no download; re-evaluated on every run.
WAITING = ("unpairable_no_link", "unpairable_no_reference", "no_predecessor")
# Outcomes that take a document off the queue for this DIFF_VERSION.
TERMINAL = ("compared", "body_not_xml", "parse_error", "unsupported_root",
            "declared_mismatch", "body_hash_mismatch")

_QUEUE_SQL = """
WITH cand AS (
    SELECT d.fnet_id, d.categoria, d.especie, d.reference_raw, d.versao, d.delivered_at
    FROM public.fnet_document d
    JOIN public.fnet_document_filter t
      ON t.fnet_id = d.fnet_id
     AND t.filter_name = 'tipoFundo'
     AND t.filter_value = %(tipo_fundo)s
    WHERE d.versao > 1 AND d.tipo_documento = %(tipo_documento)s
      AND (%(ids)s::bigint[] IS NULL OR d.fnet_id = ANY(%(ids)s))
      AND (%(start)s::date IS NULL OR d.delivered_at >= %(start)s)
      AND (%(stop)s::date IS NULL OR d.delivered_at < %(stop)s)
)
SELECT c.fnet_id, rev.cnpj, c.categoria, c.especie, c.reference_raw, c.versao, c.delivered_at,
       rev.prev_fnet_id, rev.reason, rev.version_gap, rev.held_legacy, rev.diff_status
FROM cand c
CROSS JOIN LATERAL public.fnet_revision(c.fnet_id) rev
WHERE rev.diff_status IS NULL OR rev.diff_status <> ALL(%(terminal)s)
ORDER BY max(c.delivered_at) OVER (
             PARTITION BY rev.cnpj, c.categoria, c.especie, c.reference_raw) DESC,
         rev.cnpj, c.reference_raw, c.versao DESC, c.fnet_id DESC
"""


class FnetDiffIncomplete(RuntimeError):
    """One or more documents failed; the run's audit row is ``error``.

    ``rows`` is what the run stored before and after the failures, recorded by
    ``audited`` as ``rows_upserted``.
    """

    def __init__(self, message: str, rows: int = 0):
        super().__init__(message)
        self.rows = rows


@dataclass(frozen=True)
class Body:
    """One downloaded body: its parse, its byte hash, and a hash disagreement if any."""

    parsed: fnet_xml.ParsedBody
    sha256: str
    mismatch: Optional[str] = None


def judge(cnpj: str, reference_raw: str, new: Body, prev: Body) -> Tuple[str, Optional[str], List[dict]]:
    """The pair's status, why (for anything but ``compared``), and its diff rows. Pure."""
    sides = (("new", new), ("previous", prev))
    for name, b in sides:
        if b.mismatch:
            return "body_hash_mismatch", f"{name}: {b.mismatch}", []
    for status, parse_status in (("body_not_xml", fnet_xml.NOT_XML),
                                 ("parse_error", fnet_xml.PARSE_ERROR),
                                 ("unsupported_root", fnet_xml.UNSUPPORTED_ROOT)):
        for name, b in sides:
            if b.parsed.parse_status == parse_status:
                why = b.parsed.error or f"root {b.parsed.root_element!r}"
                return status, f"{name}: {why}", []
    for name, b in sides:
        why = fnet_xml.declared_mismatch(b.parsed, cnpj, reference_raw)
        if why:
            return "declared_mismatch", f"{name}: {why}", []
    return "compared", None, fnet_xml.diff_bodies(prev.parsed, new.parsed)


def _body_row(fnet_id: int, content: bytes, ctype: Optional[str], filename: Optional[str],
              sha: str, p: fnet_xml.ParsedBody) -> Dict[str, Any]:
    # fetched_at is left to its default: the first fetch. A re-fetch of the
    # same bytes then changes nothing, and upsert_rows rewrites nothing.
    return {
        "fnet_id": fnet_id,
        "content_type": ctype,
        "bytes": len(content),
        "sha256": sha,
        "canonical_sha256": p.canonical_sha256,
        "filename": filename,
        "root_element": p.root_element,
        "schema_version": p.schema_version,
        "declared_cnpj_raw": p.declared_cnpj_raw,
        "declared_cnpj": p.declared_cnpj,
        "declared_reference_raw": p.declared_reference_raw,
        "leaf_count": p.leaf_count,
        "parse_status": p.parse_status,
        "parse_error": p.error if not p.ok else None,
    }


def _pair_row(cand: Dict[str, Any], status: str, **cols: Any) -> Dict[str, Any]:
    row = {
        "fnet_id": cand["fnet_id"],
        "prev_fnet_id": cand.get("prev_fnet_id") if status not in WAITING else None,
        "cnpj": cand["cnpj"],
        "pair_rule": PAIR_RULE,
        "status": status,
        "detail": None,
        "n_changed": None,
        "n_added": None,
        "n_removed": None,
        "identical_bytes": None,
        "identical_canonical": None,
        "diff_version": fnet_xml.DIFF_VERSION,
    }
    row.update(cols)
    return row


class FnetDiffIngestor:
    """Work the restatement queue for one delivery window.

    Example::

        ing = FnetDiffIngestor(max_docs=200, budget_minutes=30)
        await ing.update(date(2026, 1, 1), date.today())
    """

    def __init__(
        self,
        fetcher: Optional[FnetFetcher] = None,
        *,
        max_docs: int = DEFAULT_MAX_DOCS,
        budget_minutes: float = DEFAULT_BUDGET_MINUTES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetcher = fetcher or FnetFetcher()
        self._pg = get_pg_client()
        self._max_docs = max_docs          # 0 = no cap
        self._budget = budget_minutes * 60
        self._clock = clock
        self._cache: "OrderedDict[int, Tuple[Body, Dict[str, Any]]]" = OrderedDict()
        self._stored = 0

    # ── storage ──────────────────────────────────────────────────────────

    @staticmethod
    def _pending(cur: Any, *, start: Optional[date] = None, stop: Optional[date] = None,
                 ids: Optional[List[int]] = None) -> List[Dict[str, Any]]:
        cur.execute(_QUEUE_SQL, {
            "tipo_fundo": TIPO_FUNDO, "tipo_documento": TIPO_DOCUMENTO,
            "start": start, "stop": stop, "ids": ids, "terminal": list(TERMINAL),
        })
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def queue(self, start: date, end: date) -> List[Dict[str, Any]]:
        with self._pg.cursor() as cur:
            return self._pending(cur, start=start, stop=end + timedelta(days=1))

    def _recheck(self, cur: Any, candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Serialize waiters and comparers, including shared not-yet-stored bodies.

        Lock existing register rows in ID order. The *next* statement gets a
        fresh snapshot after any lock wait. A changed selection or a terminal
        receipt published by a competing writer cancels this write.
        """
        by_id = {c["fnet_id"]: c for c in candidates}
        ids = set(by_id) | {c["prev_fnet_id"] for c in candidates if c["prev_fnet_id"] is not None}
        cur.execute("SELECT fnet_id FROM public.fnet_document WHERE fnet_id = ANY(%s) "
                    "ORDER BY fnet_id FOR UPDATE", (sorted(ids),))
        return [c for c in self._pending(cur, ids=list(by_id)) if by_id.get(c["fnet_id"]) == c]

    @staticmethod
    def _clear(cur: Any, ids: List[int], keep_prev: Optional[int]) -> None:
        """Replace only derived evidence in the same transaction as its receipt."""
        cur.execute(
            "DELETE FROM public.fnet_document_pair WHERE fnet_id = ANY(%s) "
            "AND prev_fnet_id IS DISTINCT FROM %s", (ids, keep_prev))
        cur.execute("DELETE FROM public.fnet_document_diff WHERE fnet_id = ANY(%s)", (ids,))

    def _wait(self, candidates: List[Dict[str, Any]]) -> None:
        # Never delete a comparison made while a waiter was queued. Keep the
        # original timestamp on an unchanged wait. Bound the number of locks.
        for offset in range(0, len(candidates), 250):
            with transaction(self._pg) as cur:
                current = self._recheck(cur, candidates[offset:offset + 250])
                if not current:
                    continue
                cur.execute("SELECT clock_timestamp()")
                observed_at = cur.fetchone()[0]
                rows = [_pair_row(c, c["reason"], compared_at=observed_at) for c in current]
                self._clear(cur, [w["fnet_id"] for w in rows], None)
                count = execute_upsert(cur, PAIR_TABLE, rows, PAIR_CONFLICT)
            self._stored += count

    # ── one document ─────────────────────────────────────────────────────

    async def _body(self, http: Any, fnet_id: int,
                    unavailable_bodies: Optional[Dict[int, str]]) -> Tuple[Body, Dict[str, Any]]:
        if fnet_id in self._cache:
            self._cache.move_to_end(fnet_id)
            return self._cache[fnet_id]
        if unavailable_bodies is not None and fnet_id in unavailable_bodies:
            raise FnetDocumentUnavailable(fnet_id, unavailable_bodies[fnet_id])
        try:
            content, ctype, filename = await self._fetcher.download(http, fnet_id)
        except FnetDocumentUnavailable as exc:
            if unavailable_bodies is not None:
                unavailable_bodies[fnet_id] = str(exc)
            raise
        sha = hashlib.sha256(content).hexdigest()
        parsed = fnet_xml.parse_body(content, ctype)
        # The cache is only a download cache. No hash decision or uncommitted
        # database state may survive a failed transaction.
        body = Body(parsed, sha), _body_row(fnet_id, content, ctype, filename, sha, parsed)
        self._cache[fnet_id] = body
        while len(self._cache) > _CACHE_SIZE:
            self._cache.popitem(last=False)
        return body

    @staticmethod
    def _store_body(cur: Any, body: Body, row: Dict[str, Any]) -> Tuple[Body, int]:
        cur.execute("SELECT sha256, canonical_sha256 FROM public.fnet_document_body "
                    "WHERE fnet_id = %s FOR UPDATE", (row["fnet_id"],))
        stored = cur.fetchone()
        if stored is None:
            return body, execute_upsert(cur, BODY_TABLE, [row], BODY_CONFLICT)
        if stored[0] == body.sha256:
            return body, 0
        same = "same" if stored[1] is not None and stored[1] == body.parsed.canonical_sha256 else "different"
        mismatch = (f"body {row['fnet_id']} re-fetched with sha256 {body.sha256}, stored {stored[0]} "
                    f"({same} canonical content)")
        logger.error("FNET diff: %s; the stored body row is kept", mismatch)
        return Body(body.parsed, body.sha256, mismatch), 0

    async def compare(self, http: Any, cand: Dict[str, Any], *,
                      unavailable_bodies: Optional[Dict[int, str]] = None) -> str:
        """Fetch outside locks, then publish one coherent comparison or nothing."""
        if cand["prev_fnet_id"] is None or cand["held_legacy"]:
            return "withheld"
        current_id, previous_id = cand["fnet_id"], cand["prev_fnet_id"]
        new_download = await self._body(http, current_id, unavailable_bodies)
        prev_download = await self._body(http, previous_id, unavailable_bodies)
        with transaction(self._pg) as cur:
            if not self._recheck(cur, [cand]):
                logger.info("FNET diff: selection or receipt changed for %s, skipping", current_id)
                return "superseded"
            new, n_new = self._store_body(cur, *new_download)
            prev, n_prev = self._store_body(cur, *prev_download)
            status, detail, diffs = judge(cand["cnpj"], cand["reference_raw"], new, prev)
            cols: Dict[str, Any] = {"detail": detail}
            if status == "compared":
                cols.update(fnet_xml.summarize(diffs))
                cols["identical_bytes"] = new.sha256 == prev.sha256
                cols["identical_canonical"] = new.parsed.canonical_sha256 == prev.parsed.canonical_sha256
            self._clear(cur, [current_id], previous_id)
            for row in diffs:
                row.update(fnet_id=current_id, prev_fnet_id=previous_id, diff_version=fnet_xml.DIFF_VERSION)
            count = n_new + n_prev + execute_upsert(cur, DIFF_TABLE, diffs, DIFF_CONFLICT)
            # now() is the transaction start, possibly before a long lock wait.
            cur.execute("SELECT clock_timestamp()")
            cols["compared_at"] = cur.fetchone()[0]
            count += execute_upsert(cur, PAIR_TABLE, [_pair_row(cand, status, **cols)], PAIR_CONFLICT)
        self._stored += count
        return status

    # ── the run ──────────────────────────────────────────────────────────

    async def run(self, start: date, end: date) -> int:
        """Work the queue for delivery days ``start..end``. Returns rows stored."""
        return (await self._run(start, end, defer_unavailable=False)).rows

    async def _run(self, start: date, end: date, *, defer_unavailable: bool) -> Outcome:
        self._stored = 0
        self._cache.clear()  # A later run must recheck the bytes, even on this same instance.
        waiting: List[Dict[str, Any]] = []
        work: List[Dict[str, Any]] = []
        held: Dict[str, int] = {}
        for c in self.queue(start, end):
            if c["held_legacy"] or (c["reason"] and c["reason"] not in WAITING):
                reason = "legacy_review" if c["held_legacy"] else c["reason"]
                held[reason] = held.get(reason, 0) + 1
                logger.debug("FNET diff: withholding %s (%s)", c["fnet_id"], reason)
            elif c["reason"] in WAITING:
                waiting.append(c)
            elif c["prev_fnet_id"] is not None:
                if c["version_gap"]:
                    logger.info("FNET diff %s: %s skipped version(s)", c["fnet_id"], c["version_gap"])
                work.append(c)
        if held:
            logger.info("FNET diff: retained without download or replacement: %s", held)
        # Preserve the original rule and timestamp of an unchanged wait.
        self._wait([c for c in waiting if c["diff_status"] != c["reason"]])

        todo = work[: self._max_docs] if self._max_docs else work
        deadline = self._clock() + self._budget
        statuses: Dict[str, int] = {}
        failed: List[str] = []
        deferred: List[str] = []
        unavailable_bodies: Optional[Dict[int, str]] = {} if defer_unavailable else None
        consecutive_unavailable: set[int] = set()
        streak = 0
        done = 0
        async with self._fetcher.client() as http:
            for c in todo:
                if self._clock() >= deadline:
                    logger.warning("FNET diff: the %.0f-minute budget is spent", self._budget / 60)
                    break
                try:
                    status = await self.compare(http, c, unavailable_bodies=unavailable_bodies)
                except Exception as exc:
                    pair = f"{c['fnet_id']} (prev {c['prev_fnet_id']})"
                    if defer_unavailable and isinstance(exc, FnetDocumentUnavailable):
                        deferred.append(f"{pair}: {exc}")
                        logger.warning("FNET diff %s deferred: %s", pair, exc)
                        if exc.fnet_id not in consecutive_unavailable:
                            consecutive_unavailable.add(exc.fnet_id)
                            streak += 1
                    else:
                        failed.append(f"{pair}: {exc!r}")
                        logger.error("FNET diff %s failed: %r", pair, exc)
                        streak += 1
                    if streak >= MAX_CONSECUTIVE_FAILURES:
                        logger.error("FNET diff: %d failures in a row; stopping this run", streak)
                        break
                    continue
                streak = 0
                consecutive_unavailable.clear()
                done += 1
                statuses[status] = statuses.get(status, 0) + 1
        left = len(work) - done
        logger.info(
            "FNET diff %s..%s: %d waiting (%s), %d pairable, %d judged %s, "
            "%d failed, %d deferred, %d left in the queue",
            start, end, len(waiting),
            ", ".join(f"{s} {sum(1 for w in waiting if w['reason'] == s)}" for s in WAITING),
            len(work), done, statuses, len(failed), len(deferred), left)
        deferred_note = f"Deferred {len(deferred)} pair(s): " + "; ".join(deferred) if deferred else None
        if failed or streak >= MAX_CONSECUTIVE_FAILURES:
            messages = failed + ([deferred_note] if deferred_note else [])
            raise FnetDiffIncomplete(
                f"FNET diff {start}..{end}: {len(failed) + len(deferred)} document(s) failed "
                f"({self._stored} rows stored from the rest; {left} left in the queue). " + "; ".join(messages),
                rows=self._stored,
            )
        # A run with only deferrals must keep the watchdog's error visible.
        audit_status = "error" if deferred and done == 0 else "ok"
        return Outcome(rows=self._stored, status=audit_status, error=deferred_note)

    async def update(self, start: date, end: date, *, defer_unavailable: bool = False) -> int:
        """Work the queue under one audit row (entity fnet, doc_type diff)."""
        return await audited(
            self._pg, LOG_ENTITY, DOC_DIFF,
            lambda: self._run(start, end, defer_unavailable=defer_unavailable),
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


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m src.pipeline.fnet_diff",
                                description="FNET restatement diffs (FIDC informe mensal).")
    p.add_argument("--from", dest="start", type=date.fromisoformat,
                   help="first delivery day (default FNET_DIFF_FROM or 2026-01-01)")
    p.add_argument("--to", dest="end", type=date.fromisoformat, help="last delivery day (default today)")
    p.add_argument("--max-docs", type=int, help="documents to download-and-diff this run; 0 = no cap")
    p.add_argument("--budget-minutes", type=float, help="stop taking new documents after this long")
    return p.parse_args(argv)


async def _main(argv: Optional[Sequence[str]] = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    args = _parse_args(argv)
    start = args.start or date.fromisoformat(os.getenv("FNET_DIFF_FROM", "").strip() or DEFAULT_FROM.isoformat())
    end = args.end or date.today()
    if start > end:
        raise SystemExit(f"--from {start} is after --to {end}")
    max_docs = args.max_docs if args.max_docs is not None else _env_number(
        "FNET_DIFF_MAX_DOCS", DEFAULT_MAX_DOCS, int)
    budget = args.budget_minutes if args.budget_minutes is not None else _env_number(
        "FNET_DIFF_BUDGET_MINUTES", DEFAULT_BUDGET_MINUTES, float)
    if max_docs < 0 or budget <= 0:
        raise SystemExit("--max-docs must be >= 0 and --budget-minutes > 0")
    # Daily ingest and the watchdog use the default window. Backfills name an
    # explicit range and still fail on every unavailable download.
    rows = await FnetDiffIngestor(max_docs=max_docs, budget_minutes=budget).update(
        start, end, defer_unavailable=args.start is None and args.end is None,
    )
    logger.info("FNET diff done: %d rows stored", rows)


if __name__ == "__main__":
    asyncio.run(_main())

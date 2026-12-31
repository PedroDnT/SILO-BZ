"""The one writer of ``cvm_ingest_log`` audit rows for every ingestor.

Integrity rule 3: every ingest writes exactly one audit row. By 2026-09-03
there were four hand-rolled copies of the start/finish helpers (CVM, B3,
ANBIMA, BACEN) with four different contracts on what happens when the audit
write itself fails, and drifting row shapes. This module is the single
contract:

* Ordinary ``start`` and ``finish`` are **best-effort**: a failed audit write is
  logged loudly and never fails the ingest. The audit table must not be able
  to stop ingesting (CVM's stance), and a landed source must never be
  reported as failed because the bookkeeping hiccupped. Because ``finish``
  is an upsert keyed on ``run_id``, a finish whose start never landed still
  inserts a row, so a transient blip at start does not lose the record.
  Transactional publishers pass their own writer to ``finish`` so the
  terminal success and the data commit together.
* ``audited`` brackets one unit of work: ``running`` → ``ok`` | ``error``.
  The finish row is written from a ``finally``, so cancellation and job
  timeouts (``BaseException``) leave an ``error`` row, not a permanent
  ``running`` one. The exception is re-raised unchanged; the audit never
  masks it.
* Writes go through ``asyncio.to_thread`` so the synchronous psycopg2 call
  (and ``upsert_rows``' blocking retry sleeps) never freeze the event loop
  that the sibling sources' HTTP fetches share.
* ``error_msg`` always carries the exception type (``describe``): ``str()``
  of an exception raised without arguments is empty, and an empty error
  column is a failure that is recorded but not diagnosable.
* A source that landed some rows before failing raises
  ``PartialIngestError(rows=n)`` and the error row records ``n``, so the
  audit reconciles against the landing table.
* A source that finishes without raising but wants a status other than
  ``ok`` (a month CVM has not published is ``skipped``; some issuers failed
  but the step stays green is ``error``) returns an ``Outcome`` instead of a
  bare row count. A bare ``int`` still means ``ok``.

Lineage (migration 44): every row this module writes — and CVM's own
writer in ``cvm_pipeline`` — carries ``git_sha`` and ``parser_version``
(``lineage()``), so ``api.coverage().landed_git_sha`` can say which code
produced the newest landed data. ``git_sha`` is ``GITHUB_SHA`` or NULL; it is
never invented.

Period convention for range-fetched sources (a trailing window, not a
filing month): ``period_year``/``period_month`` = the window's **start
month**. A daily 30-day refresh lands inside DB Health check 1's lookback
window; a 2019 backfill lands in the historical backlog — the same split
CVM slices get, so a daily ``ok`` can never "heal" a failed deep backfill.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional, Union

from src.store.pg_client import upsert_rows

# Every writer passes its own module's ``upsert_rows`` name (``upsert=``):
# tests mock that name per pipeline module, and audit rows must land in the
# same capture as the data rows or the mocks miss them and the real client's
# 75 s retry ladder runs against a MagicMock.
Upsert = Callable[..., int]

logger = logging.getLogger(__name__)

TABLE = "cvm_ingest_log"

#: Bump this whenever a parser or field map changes what a stored value
#: MEANS — a source column mapped to a different DB column, a unit or sign
#: convention, a validator that now drops rows it used to keep, a new rule for
#: which rows are kept. Do NOT bump it for refactors, logging or docs: the
#: commit sha already moves on every change, and this exists so that "which
#: rows were parsed under the old meaning" is ``WHERE parser_version::int <
#: <n>`` on ``cvm_ingest_log`` rather than an archaeology project over the
#: commit history. Text holding an integer. "1" = the parsers as of migration
#: 44 (2026-09-24); rows older than that carry NULL, not "0". "2" = SECURIT
#: keeps every filed row and maps the CRA/CRI securitizer (migration 52).
#: "3" was written for a few hours on 2026-11-28 by a change that was reverted
#: (#1115, #1211): no ITR or DFP row was stored under it.
#: "4" = cia_account stores the per-share accounts (3.99 and under) in reais
#: per share, no longer multiplied by ESCALA_MOEDA (#1115);
#: scripts/fix_cia_eps_scale.py reads this number to refuse a correction of
#: rows the fixed ingest already wrote.
#: "5" withholds fiscal root snapshots when a corporate principal identity is truncated.
#: "6" = listed indicative pages must contain a published PU; recognize the
#: debenture layout omitting only % PU Par.
#: "7" accepts revised inline recovery cards and rejects complete link loss
#: on the guarded site when documents were previously observed.
#: "8" = literal quotes preserve individual pay, related-party and director
#: records and their source ordinals in the yearly governance files (#1486).
#: "9" = the FRE debt-issue file is read line by line, literally where default
#: quoting gives the wrong field count, so a lone quote no longer swallows the
#: rows after it (#1510).
#: "10" preserves repeated quarterly register entries on one key (#1565)
#: and keeps verified native FRE sections distinct from CSV rows (#1533).
#: "11" validates and versions complete FI daily months with exact decimals.
PARSER_VERSION = "11"

# A git object name: SHA-1 (40 hex) or SHA-256 (64 hex). Abbreviated names
# are accepted from 7 so a locally exported short sha is not thrown away.
_SHA = re.compile(r"^[0-9a-f]{7,64}$")


def lineage() -> dict:
    """``{"git_sha": ..., "parser_version": ...}`` for this process's audit rows.

    ``git_sha`` is ``GITHUB_SHA`` — set by GitHub Actions on every workflow
    run — or ``None`` when it is unset (a local run). A value that is not a
    git object name is recorded as ``None`` with a warning rather than stored
    as a provenance claim nobody can check. Nothing here ever guesses a sha
    (no ``rev-parse`` of whatever checkout is on disk: the working tree can
    be dirty, so its HEAD is not necessarily the code that ran).
    """
    raw = (os.environ.get("GITHUB_SHA") or "").strip().lower()
    sha: Optional[str] = None
    if raw:
        if _SHA.match(raw):
            sha = raw
        else:
            logger.warning("GITHUB_SHA=%r is not a git object name; git_sha recorded as NULL", raw)
    return {"git_sha": sha, "parser_version": PARSER_VERSION}


class PartialIngestError(RuntimeError):
    """Some rows landed before the source failed; ``rows`` says how many."""

    def __init__(self, message: str, *, rows: int = 0) -> None:
        super().__init__(message)
        self.rows = int(rows)


STATUSES = ("ok", "skipped", "error")


@dataclass(frozen=True)
class Outcome:
    """How a unit of work that did NOT raise wants its audit row to end.

    ``audited`` treats a bare ``int`` as ``Outcome(rows)`` (status ``ok``).
    Return an ``Outcome`` when the work finishes normally but ``ok`` would be
    wrong: ``skipped`` for a slice the source has not published, ``error``
    for a run that recorded failures and still returns (the caller decides
    whether that fails the step; the audit row says what happened).

    ``error`` is the text written to ``error_msg``. On an ``ok`` row it is a
    note (the market ingest records dropped tickers and revisions there), not
    a failure.

    The status is checked on construction, so a typo such as ``"success"``
    (which coverage and staleness checks ignore) fails inside the work, is
    recorded as an ``error`` row and is re-raised, instead of being written.
    """

    rows: int = 0
    status: str = "ok"
    error: Optional[str] = None

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"Outcome status must be one of {STATUSES}, got {self.status!r}")


def describe(exc: BaseException) -> str:
    """Render an exception for a log line and the ``error_msg`` column.

    ``str(exc)`` is the empty string for any exception raised without args,
    so a real failure would write an empty error column. Always carry the
    type.
    """
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def start(
    client: Any,
    run_id: str,
    entity: str,
    doc_type: str,
    *,
    period_year: Optional[int] = None,
    period_month: Optional[int] = None,
    upsert: Optional[Upsert] = None,
) -> None:
    """Write the ``running`` row. Raises on failure; callers decide the stance."""
    (upsert or upsert_rows)(
        client,
        TABLE,
        [{
            "run_id":        run_id,
            "entity":        entity,
            "doc_type":      doc_type,
            "period_year":   period_year,
            "period_month":  period_month,
            "rows_upserted": 0,          # NOT NULL — finish overwrites it
            "status":        "running",
            "started_at":    datetime.now(timezone.utc),
            **lineage(),
        }],
        conflict_columns="run_id",
    )


def finish(
    client: Any,
    run_id: str,
    entity: str,
    doc_type: str,
    *,
    status: str,
    rows: int,
    error: Optional[str] = None,
    period_year: Optional[int] = None,
    period_month: Optional[int] = None,
    upsert: Optional[Upsert] = None,
    rows_deleted: Optional[int] = None,
) -> None:
    """Write the terminal row (``ok`` | ``error`` | ``skipped``). Raises on failure.

    ``started_at`` is deliberately NOT sent: ``ON CONFLICT DO UPDATE`` sets
    every column present, and resending it would make every run look
    instantaneous. When the start row never landed this INSERTs instead and
    the column takes its ``NOW()`` default — a slightly-late start beats no
    record at all.
    """
    row = {
        "run_id":        run_id,
        "entity":        entity,
        "doc_type":      doc_type,
        "status":        status,
        "rows_upserted": int(rows),
        "finished_at":   datetime.now(timezone.utc),
        "error_msg":     error,
        # Sent on finish too: when the start row never landed this INSERTs,
        # and the self-healed row must still say which code produced it.
        **lineage(),
    }
    # The period key is sent only when the caller supplies it: ON CONFLICT DO
    # UPDATE sets every column present, so a finish that always sent NULLs
    # would erase the key the start row wrote. Callers that pass it (BACEN)
    # get a self-healing INSERT with the key when the start never landed.
    if period_year is not None or period_month is not None:
        row["period_year"] = period_year
        row["period_month"] = period_month
    # Sent only by a slice that replaces rows (the monthly CDA blocks,
    # migration 68), so every other writer leaves the column NULL.
    if rows_deleted is not None:
        row["rows_deleted"] = int(rows_deleted)
    (upsert or upsert_rows)(client, TABLE, [row], conflict_columns="run_id")


def terminal_once(cur, table, rows, conflict_columns):
    """Finish a transactional slice without replacing a committed outcome.

    A lost COMMIT reply can send a successful publisher through its error
    handler. ON CONFLICT waits for that decision and changes only a running
    row. A missing start still self-heals on the same run_id.
    """
    row, = rows
    columns = ", ".join(row)
    placeholders = ", ".join(["%s"] * len(row))
    assignments = ", ".join(f"{col}=EXCLUDED.{col}" for col in row if col != "run_id")
    cur.execute(f"""
        INSERT INTO public.{table} AS audit ({columns}) VALUES ({placeholders})
        ON CONFLICT ({conflict_columns}) DO UPDATE SET {assignments}
        WHERE audit.status = 'running'
    """, tuple(row.values()))
    if cur.rowcount != 1:
        if row["status"] == "ok":
            raise ValueError("missing transactional terminal audit")
        logger.warning("Run %s already has a terminal audit. Check the committed result.", row["run_id"])
    return cur.rowcount


def update_finish(
    client: Any,
    run_id: str,
    *,
    status: str,
    rows: int,
    error: Optional[str] = None,
    entity: Optional[str] = None,
    doc_type: Optional[str] = None,
    period_year: Optional[int] = None,
    period_month: Optional[int] = None,
    rows_deleted: Optional[int] = None,
    upsert: Optional[Upsert] = None,
    preserve_terminal: bool = False,
) -> None:
    """Update a ``running`` row in place, reconnecting once on error.

    Used by ``CVMIngestor`` where the shared connection may have idled out
    during a long fetch. Reconnects once and retries so the audit log reflects
    what actually happened; still best-effort after that.

    When the ``UPDATE`` matches 0 rows (because the best-effort start write
    never landed) and ``entity``/``doc_type`` are known, falls back to
    :func:`finish` (an upsert keyed on ``run_id``) with the period key so the
    slice still leaves an audit row (integrity rule 3).
    """
    lin = lineage()
    # Preserve the ordinary update path. A publisher can already have a
    # committed success when its connection reports an error. Guard both
    # this update and the missing-start fallback against replacing it.
    guard = " AND status = 'running'" if preserve_terminal else ""
    for attempt in (1, 2):
        try:
            deleted_set = "" if rows_deleted is None else ", rows_deleted=%s"
            deleted_arg = () if rows_deleted is None else (rows_deleted,)
            with client.cursor() as cur:
                cur.execute(
                    f"UPDATE {TABLE} SET rows_upserted=%s, status=%s,"
                    " error_msg=%s, finished_at=%s, git_sha=%s, parser_version=%s"
                    + deleted_set +
                    " WHERE run_id=%s" + guard,
                    (
                        rows,
                        status,
                        error,
                        datetime.now(timezone.utc).isoformat(),
                        lin["git_sha"],
                        lin["parser_version"],
                        *deleted_arg,
                        run_id,
                    ),
                )
                landed = getattr(cur, "rowcount", None)
            if landed == 0:
                if entity is None or doc_type is None:
                    logger.warning("ingest_log finish: no start row and no slice for run %s", run_id)
                    return
                if preserve_terminal:
                    with client.cursor() as cur:
                        finish(cur, run_id, entity, doc_type, status=status, rows=rows, error=error,
                               period_year=period_year, period_month=period_month,
                               rows_deleted=rows_deleted, upsert=terminal_once)
                    return
                finish(
                    client, run_id, entity, doc_type,
                    status=status, rows=rows, error=error,
                    period_year=period_year, period_month=period_month,
                    upsert=upsert, rows_deleted=rows_deleted,
                )
            return
        except Exception as e:
            if attempt == 1:
                logger.warning(
                    "ingest_log finish failed (%s) — reconnecting to retry", e
                )
                try:
                    client.reconnect()
                except Exception as reconnect_exc:
                    logger.warning(
                        "ingest_log finish reconnect failed: %s", reconnect_exc
                    )
                    return
            else:
                logger.warning("ingest_log finish failed after reconnect: %s", e)


async def audited(
    client: Any,
    entity: str,
    doc_type: str,
    fn: Callable[[], Awaitable[Union[int, Outcome]]],
    *,
    period_year: Optional[int] = None,
    period_month: Optional[int] = None,
    upsert: Optional[Upsert] = None,
    run_id: Optional[str] = None,
) -> int:
    """Run ``fn()`` under an audit row: running → ok | skipped | error. Returns its rows.

    ``fn`` is a zero-arg factory, called only after the start row is
    attempted, so no coroutine is ever created and left un-awaited.
    The ingest exception — ``Exception`` or ``BaseException`` alike — is
    re-raised untouched; both audit writes are best-effort and off the loop.
    ``run_id`` is for work that must store its own run's id as provenance;
    left out, one is generated.
    """
    run_id = run_id or str(uuid.uuid4())
    key = f"{entity}/{doc_type}"
    try:
        await asyncio.to_thread(
            start, client, run_id, entity, doc_type,
            period_year=period_year, period_month=period_month, upsert=upsert,
        )
    except Exception as exc:  # noqa: BLE001 — audit must not stop ingest
        logger.warning("%s: could not write the running row (%s); continuing", key, describe(exc))

    status, rows, error = "error", 0, None
    try:
        result = await fn()
        if isinstance(result, Outcome):
            rows, status, error = int(result.rows), result.status, result.error
        else:
            rows, status = int(result or 0), "ok"
        return rows
    except BaseException as exc:
        rows = int(getattr(exc, "rows", 0) or 0)
        error = describe(exc)
        raise
    finally:
        try:
            await asyncio.to_thread(
                finish, client, run_id, entity, doc_type,
                status=status, rows=rows, error=error,
                period_year=period_year, period_month=period_month, upsert=upsert,
            )
        except Exception as log_exc:  # noqa: BLE001 — must not mask the ingest outcome
            logger.warning("%s: could not write the %s row (%s)", key, status, describe(log_exc))

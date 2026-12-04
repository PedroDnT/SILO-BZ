"""Shared transactional runner for debt-terms extraction pipelines.

Unifies the orchestration shared by ``fre_debt_terms_pipeline`` and
``escritura_debt_terms_pipeline``:

* LangExtract model call seam (``Extractor``, ``langextract_extractor``) and
  injectable document ``Downloader`` seam;
* Per-item atomic Postgres write inside ``pg_client.transaction()`` with
  ``pg_advisory_xact_lock``, race re-check (``done_sql``) unless ``--force``,
  atomic delete-then-upsert on ``--force`` (and clean rollback on write error);
* ``ingest_log.audited`` wrapping, dropped-span accounting, explicit error on
  unmatched CLI filters, and non-zero exit on ``--dry-run`` errors.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Sequence

from src.fetchers.rad_fetcher import Downloader
from src.parsers import fre_debt_terms as T
from src.pipeline import ingest_log
from src.store.pg_client import execute_upsert, get_pg_client, transaction, upsert_rows

logger = logging.getLogger(__name__)

Extractor = Callable[[str], list[T.Proposal]]


def split_csv_arg(value: Optional[str]) -> Optional[list[str]]:
    """Split a comma-separated CLI filter value into stripped non-empty tokens."""
    if not value:
        return None
    parts = [x.strip() for x in value.split(",") if x.strip()]
    return parts or None


def langextract_extractor(model_id: str, api_key: Optional[str] = None) -> Extractor:
    """The model call, isolated so tests replace it. Imports langextract lazily."""
    import langextract as lx  # requirements-extract.txt

    key = api_key or os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    examples = [
        lx.data.ExampleData(
            text=text,
            extractions=[
                lx.data.Extraction(cls, span, attributes=attrs)
                for cls, span, attrs in ext
            ],
        )
        for text, ext in T.EXAMPLES
    ]

    def extract(text: str) -> list[T.Proposal]:
        res = lx.extract(
            text_or_documents=text,
            prompt_description=T.PROMPT,
            examples=examples,
            model_id=model_id,
            api_key=key,
            fence_output=True,
            use_schema_constraints=False,
            max_char_buffer=3000,
            show_progress=False,
        )
        out = []
        for e in res.extractions or []:
            ci = e.char_interval
            out.append(
                T.Proposal(
                    e.extraction_class,
                    ci.start_pos if ci else None,
                    ci.end_pos if ci else None,
                    dict(e.attributes or {}),
                )
            )
        return out

    return extract


@dataclass(frozen=True)
class ExtractionSpec:
    """Static configuration for one debt-terms extraction pipeline."""

    entity: str
    doc_type: str
    table: str
    run_table: str
    conflict: str
    run_conflict: str
    prompt_version: str
    lock_sql: str
    done_sql: str
    replace_sql: str
    item_noun: str
    failure_noun: str
    filter_label: str


@dataclass
class ExtractedItem:
    """Result of preparing one source row/filing before the transactional write."""

    tag: str
    lock_params: tuple[Any, ...]
    done_params: tuple[Any, ...]
    replace_params: tuple[Any, ...]
    data_rows: list[dict[str, Any]]
    run_row: dict[str, Any]
    dropped: dict[str, int]
    dry_run_payload: dict[str, Any]
    status: Optional[str] = None
    allow_force_replace: bool = True
    extra_counters: dict[str, int] = field(default_factory=dict)


@dataclass
class RunStats:
    """Aggregated counters from one extraction run, passed to note formatters."""

    total_rows: int
    stored: int
    replaced: int
    kept: int
    raced: int
    model_id: str
    prompt_version: str
    status_count: dict[str, int]
    dropped: dict[str, int]
    extra_counters: dict[str, int]


def default_format_note(stats: RunStats) -> str:
    return (
        f"read {stats.total_rows} rows, stored {stats.stored} extractions, "
        f"model {stats.model_id}, prompt v{stats.prompt_version}, "
        f"replaced {stats.replaced}, read by another run {stats.raced}, "
        f"dropped {json.dumps(stats.dropped, sort_keys=True)}"
    )


class DebtTermsRunner:
    """Transactional runner shared by FRE and escritura debt-terms extractors.

    ``extractor`` and ``downloader`` are both injectable at this seam. Callers
    that patch ``execute_upsert`` / ``upsert_rows`` on their own module pass
    those functions in (matching ``ingest_log.audited``'s convention).
    """

    def __init__(
        self,
        spec: ExtractionSpec,
        *,
        conn: Any = None,
        extractor: Optional[Extractor] = None,
        downloader: Optional[Downloader] = None,
        model_id: str = T.DEFAULT_MODEL,
        format_note: Callable[[RunStats], str] = default_format_note,
    ) -> None:
        self.spec = spec
        self.conn = conn if conn is not None else get_pg_client()
        self.model_id = model_id
        self._extractor = extractor
        self._downloader = downloader
        self._format_note = format_note
        self.last_outcome: Optional[ingest_log.Outcome] = None

    def resolve_extractor(self) -> Extractor:
        return self._extractor or langextract_extractor(self.model_id)

    def resolve_downloader(self, default_factory: Callable[[], Downloader]) -> Downloader:
        return self._downloader or default_factory()

    def execute_run(
        self,
        rows: Sequence[Any],
        process_row: Callable[[Any, Extractor, datetime], ExtractedItem],
        *,
        tag_for_row: Callable[[Any], str],
        force: bool = False,
        dry_run: bool = False,
        filter_active: bool = False,
        execute_upsert_fn: Callable[..., int] = execute_upsert,
        transaction_fn: Callable[[Any], Any] = transaction,
        extractor: Optional[Extractor] = None,
    ) -> ingest_log.Outcome:
        ext = extractor or self.resolve_extractor()
        stored = 0
        replaced = 0
        kept = 0
        raced = 0
        status_count: dict[str, int] = {}
        dropped: dict[str, int] = {}
        extra_counters: dict[str, int] = {}
        failed: list[str] = []

        for row in rows:
            tag = tag_for_row(row)
            now = datetime.now(timezone.utc)
            try:
                item = process_row(row, ext, now)
            except Exception as exc:  # noqa: BLE001 — counted, named in the log note, run ends error
                logger.warning("%s: %s", tag, ingest_log.describe(exc))
                failed.append(f"{tag}:{ingest_log.describe(exc)[:80]}")
                continue

            for k, v in item.dropped.items():
                dropped[k] = dropped.get(k, 0) + v
            for k, v in item.extra_counters.items():
                extra_counters[k] = extra_counters.get(k, 0) + v
            if item.status is not None:
                status_count[item.status] = status_count.get(item.status, 0) + 1

            if dry_run:
                print(json.dumps(item.dry_run_payload, default=str, ensure_ascii=False))
                continue

            if force and not item.allow_force_replace:
                kept += 1
                logger.warning("%s: forced reread got %s; earlier reading kept", item.tag, item.status)
                continue

            n = 0
            gone = 0
            with transaction_fn(self.conn) as cur:
                cur.execute(self.spec.lock_sql, item.lock_params)
                done = False
                if not force:
                    cur.execute(self.spec.done_sql, item.done_params)
                    done = cur.fetchone() is not None
                if done:
                    raced += 1
                    logger.warning("%s: another run recorded it first; its reading kept", item.tag)
                else:
                    cur.execute(self.spec.replace_sql, item.replace_params)
                    gone = max(cur.rowcount or 0, 0)
                    n = execute_upsert_fn(
                        cur, self.spec.table, item.data_rows, conflict_columns=self.spec.conflict
                    )
                    execute_upsert_fn(
                        cur, self.spec.run_table, [item.run_row], conflict_columns=self.spec.run_conflict
                    )
            stored += n
            replaced += gone

        stats = RunStats(
            total_rows=len(rows),
            stored=stored,
            replaced=replaced,
            kept=kept,
            raced=raced,
            model_id=self.model_id,
            prompt_version=self.spec.prompt_version,
            status_count=status_count,
            dropped=dropped,
            extra_counters=extra_counters,
        )
        note = self._format_note(stats)
        if not rows and filter_active:
            return ingest_log.Outcome(
                0,
                "error",
                f"{note}; the {self.spec.filter_label} filter selected no pending {self.spec.item_noun} "
                "(no match, or already read under this prompt version)",
            )
        if failed:
            return ingest_log.Outcome(
                stored,
                "error",
                f"{note}; {len(failed)} {self.spec.failure_noun} failed: {'; '.join(failed[:10])}",
            )
        return ingest_log.Outcome(stored, "ok", note)

    async def ingest_audited(
        self,
        run_fn: Callable[[], ingest_log.Outcome],
        *,
        upsert_fn: Callable[..., int] = upsert_rows,
    ) -> int:
        async def work() -> ingest_log.Outcome:
            self.last_outcome = await asyncio.to_thread(run_fn)
            return self.last_outcome

        return await ingest_log.audited(
            self.conn, self.spec.entity, self.spec.doc_type, work, upsert=upsert_fn
        )


def run_cli(
    extractor_obj: Any,
    *,
    doc_type: str,
    dry_run: bool,
    **kw: Any,
) -> ingest_log.Outcome:
    """Execute a debt-terms extractor from a CLI entry point.

    In ``--dry-run`` mode, runs without writing to the database or audit log,
    still prints the summary note, and exits non-zero when ``status == "error"``.
    """
    if dry_run:
        out = extractor_obj.run(dry_run=True, **kw)
    else:
        asyncio.run(extractor_obj.ingest(dry_run=False, **kw))
        out = extractor_obj.last_outcome
    print(out.error)
    if out.status == "error":
        raise SystemExit(f"{doc_type} ended error (see cvm_ingest_log)")
    return out

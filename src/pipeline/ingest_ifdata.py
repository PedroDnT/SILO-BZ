"""BCB IF.data ingest: quarterly bank data into ``bcb_ifdata_institution``,
``bcb_ifdata_value`` (keys and values) and ``bcb_ifdata_account`` (column labels).

Fetch is src/fetchers/bcb_ifdata_fetcher.py, parse src/parsers/bcb_ifdata.py.
One ``cvm_ingest_log`` row per quarter (entity ``bcb_ifdata``, doc_type
``ifdata``, period = the quarter-end year and month), written by
``ingest_log.audited``:

* ``ok``      rows landed, or every slice the source has published was
              already stored (a daily no-op, 0 rows, with a note);
* ``skipped`` the source has published nothing for that quarter yet;
* ``error``   a fetch or parse failed. The error is re-raised; rows already
              upserted for the quarter are counted (``PartialIngestError``).

A failed Olinda call raises ``BacenFetchError`` (after the shared Olinda
retry); nothing is substituted for it.

Daily mode (``daily_update``) looks at the last two closed quarters. IF.data
publishes a quarter in pieces (the register first, then report by report) and
offers no row count, so the unit of "already have it" is one (institution
type, report) slice: a slice with any row stored for the quarter is not
fetched again, a slice that answers empty is not published yet. Once every
published slice is stored the run writes nothing.

Two cases refetch every slice of a quarter (``force``), because "any row
stored" cannot tell a whole slice from a cut one:

* the quarter's latest audit row is not ``ok`` or ``skipped`` (or there is
  none). Upsert chunks commit one by one, so a run that failed mid-slice left
  part of it stored; skipping that slice the next day would write an ``ok``
  row over a truncated slice.
* Monday (``FULL_REFRESH_WEEKDAY``): picks up source revisions and late filers
  in stored slices. The upsert rewrites only rows that changed.

Backfill mode (``backfill``) loads every quarter from 2014Q1 (or ``start``),
opt-in through ``run_backfill --ifdata-only``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import uuid
from datetime import date
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.fetchers import bcb_ifdata_fetcher as fetcher  # noqa: E402
from src.parsers.bcb_ifdata import (  # noqa: E402
    ACCOUNT_KEY, INSTITUTION_KEY, UNATTRIBUTED, VALUE_KEY, parse_cadastro, parse_valores,
)
from src.pipeline.ingest_log import Outcome, PartialIngestError, audited, describe  # noqa: E402
from src.store.pg_client import (  # noqa: E402
    _get_upsert_chunk_size, get_pg_client, replace_scoped_rows, upsert_rows,
)

_pg_upsert_rows = upsert_rows
_pg_replace_scoped_rows = replace_scoped_rows

logger = logging.getLogger(__name__)

INSTITUTION_TABLE = "bcb_ifdata_institution"
VALUE_TABLE = "bcb_ifdata_value"
ACCOUNT_TABLE = "bcb_ifdata_account"
# The columns of the named constraints uq_bcb_ifdata_institution,
# uq_bcb_ifdata_value and uq_bcb_ifdata_account (migration 108); ON CONFLICT infers the constraint from them.
INSTITUTION_CONFLICT = ",".join(INSTITUTION_KEY)
VALUE_CONFLICT = ",".join(VALUE_KEY)
ACCOUNT_CONFLICT = ",".join(ACCOUNT_KEY)
#: A refetched page replaces what it carries per institution and slice.
VALUE_SCOPE = ("ano_mes", "tipo_instituicao", "relatorio", "cod_inst")
LOG_ENTITY = "bcb_ifdata"
LOG_DOC_TYPE = "ifdata"
TOTALS_KEY = "bcb_ifdata"
#: date.weekday() of the weekly full refetch (0 = Monday).
FULL_REFRESH_WEEKDAY = 0
#: The last audit statuses after which daily may skip stored slices.
CLEAN_STATUSES = ("ok", "skipped")

FetchCadastro = Callable[[str], Awaitable[List[Dict[str, Any]]]]
FetchValores = Callable[[str, int, str], Awaitable[List[Dict[str, Any]]]]


class IfDataNoValidRows(RuntimeError):
    """A quarter published rows and every one of them failed validation."""


class IfDataRunFailed(RuntimeError):
    """One or more quarters failed; every other quarter still ran."""

    def __init__(self, failures: List[Tuple[str, BaseException]], rows: int) -> None:
        self.failures = failures
        self.rows = rows
        detail = "; ".join(f"{am}: {describe(exc)}" for am, exc in failures)
        super().__init__(f"IF.data failed for {len(failures)} quarter(s): {detail}")


class IfDataIngestor:
    """Downloads IF.data quarters and upserts them.

    Example::

        await IfDataIngestor().daily_update()
        await IfDataIngestor().backfill(start="201403")
    """

    def __init__(
        self,
        *,
        client: Optional[Any] = None,
        fetch_cadastro: Optional[FetchCadastro] = None,
        fetch_valores: Optional[FetchValores] = None,
    ) -> None:
        self._pg = client if client is not None else get_pg_client()
        self._fetch_cadastro = fetch_cadastro or fetcher.fetch_cadastro
        self._fetch_valores = fetch_valores or fetcher.fetch_valores

    def _upsert_one(self, table: str, rows: List[Dict[str, Any]], conflict_columns: str) -> int:
        if upsert_rows is _pg_upsert_rows and callable(
            getattr(type(self._pg), "upsert_rows", None)
        ):
            return self._pg.upsert_rows(table, rows, conflict_columns=conflict_columns)
        return upsert_rows(self._pg, table, rows, conflict_columns=conflict_columns)

    def _upsert(
        self, table: str, rows: List[Dict[str, Any]], conflict_columns: str, landed: List[int],
    ) -> None:
        """Upsert in chunks, adding each committed chunk to ``landed[0]`` as it lands.

        Chunks commit one by one, so a failure part way through a slice has
        already stored the earlier chunks; counting per chunk keeps the error
        audit row's ``rows_upserted`` equal to what is stored.
        """
        # pg_client's own chunk size, so each call here is one committed chunk.
        size = _get_upsert_chunk_size()
        for start in range(0, len(rows), size):
            landed[0] += self._upsert_one(table, rows[start:start + size], conflict_columns)

    def _replace_values(
        self, rows: List[Dict[str, Any]], landed: List[int], rejected: Set[str] = frozenset(),
    ) -> None:
        """Make each institution of the slice hold exactly the rows the page gives it.

        A revision can drop a balance or move it to another ``grupo``; an upsert
        alone would keep the old row beside the new one. Scope = one
        institution in one slice (``VALUE_SCOPE``): its stored rows whose key
        is not on the page are deleted, and the page's rows upserted, in one
        transaction (``pg_client.replace_scoped_rows``). An institution absent
        from the page is not touched, and this is only reached with a page
        that fetched and parsed and has valid rows, so a failure deletes
        nothing. An institution with any rejected row on the page is only
        upserted (``rejected``): its stored row for that key stays. Scopes are packed whole into batches of at most one chunk, so
        each call is one transaction, counted as it commits.
        """
        # A scope with a rejected row is upserted only, never replaced: its
        # stored row for the rejected key must not be deleted. A rejected row
        # with no usable code could belong to any institution, so then no
        # scope of the slice is replaced.
        if UNATTRIBUTED in rejected:
            keep, rows = rows, []
        else:
            keep = [r for r in rows if r["cod_inst"] in rejected]
            rows = [r for r in rows if r["cod_inst"] not in rejected]
        if keep:
            logger.warning(
                "IF.data %s: %d row(s) of institution(s) with rejected rows upserted without replace",
                VALUE_TABLE, len(keep),
            )
            self._upsert(VALUE_TABLE, keep, VALUE_CONFLICT, landed)
        size = _get_upsert_chunk_size()
        scopes: Dict[Tuple, List[Dict[str, Any]]] = {}
        for row in rows:
            scopes.setdefault(tuple(row[c] for c in VALUE_SCOPE), []).append(row)
        batch: List[Dict[str, Any]] = []
        for scope_rows in scopes.values():
            if batch and len(batch) + len(scope_rows) > size:
                landed[0] += self._replace_one(batch)
                batch = []
            batch.extend(scope_rows)
        if batch:
            landed[0] += self._replace_one(batch)

    def _replace_one(self, rows: List[Dict[str, Any]]) -> int:
        kw = dict(conflict_columns=VALUE_CONFLICT, nulls_distinct=False, scope_columns=VALUE_SCOPE)
        if replace_scoped_rows is _pg_replace_scoped_rows and callable(
            getattr(type(self._pg), "replace_scoped_rows", None)
        ):
            return self._pg.replace_scoped_rows(VALUE_TABLE, rows, **kw)
        return replace_scoped_rows(self._pg, VALUE_TABLE, rows, **kw)

    def landed_slices(self, ano_mes: str) -> Set[Tuple[int, str]]:
        """The (tipo_instituicao, relatorio) slices with rows stored for ``ano_mes``."""
        with self._pg.cursor() as cur:
            cur.execute(
                f"SELECT DISTINCT tipo_instituicao, relatorio FROM {VALUE_TABLE}"
                " WHERE ano_mes = %s",
                (ano_mes,),
            )
            return {(int(t), str(r)) for t, r in cur.fetchall() if t is not None}

    def institutions_landed(self, ano_mes: str) -> bool:
        """True when the register of ``ano_mes`` is stored."""
        with self._pg.cursor() as cur:
            cur.execute(
                f"SELECT 1 FROM {INSTITUTION_TABLE} WHERE ano_mes = %s LIMIT 1",
                (ano_mes,),
            )
            row = cur.fetchone()
            return bool(row and row[0] is not None)

    def last_status(self, ano_mes: str, *, exclude_run: str = "") -> Optional[str]:
        """The status of the newest audit row for ``ano_mes`` (not ``exclude_run``), or None."""
        with self._pg.cursor() as cur:
            cur.execute(
                "SELECT status FROM cvm_ingest_log"
                " WHERE entity = %s AND doc_type = %s AND period_year = %s AND period_month = %s"
                " AND run_id <> %s"
                " ORDER BY started_at DESC LIMIT 1",
                (LOG_ENTITY, LOG_DOC_TYPE, int(ano_mes[:4]), int(ano_mes[4:]), exclude_run),
            )
            row = cur.fetchone()
            return row[0] if row else None

    async def ingest_quarter(
        self, ano_mes: str, *, force: Optional[bool] = False, run_id: str = "",
    ) -> Outcome:
        """Fetch, parse and upsert one quarter. ``force`` refetches every slice.

        ``force=None`` decides from the quarter's previous audit row (any run
        but ``run_id``): every slice unless it ended ``ok`` or ``skipped``. It
        is read here, inside the audited work, so a failed lookup is recorded
        as this quarter's ``error`` row.
        """
        fetcher.check_ano_mes(ano_mes)
        landed_rows = [0]  # committed rows, counted chunk by chunk
        dropped = 0
        accepted = 0  # rows that passed validation (register + values)
        published = False
        try:
            if force is None:
                status = self.last_status(ano_mes, exclude_run=run_id)
                force = status not in CLEAN_STATUSES
                if force:
                    logger.info("IF.data %s: full refetch (last audit status %r)", ano_mes, status)
            landed = set() if force else self.landed_slices(ano_mes)
            have_register = False if force else self.institutions_landed(ano_mes)

            if not have_register:
                records = await self._fetch_cadastro(ano_mes)
                published = published or bool(records)
                rows, n_bad = parse_cadastro(records, ano_mes=ano_mes)
                dropped += n_bad
                accepted += len(rows)
                if rows:
                    self._upsert(INSTITUTION_TABLE, rows, INSTITUTION_CONFLICT, landed_rows)

            for tipo in fetcher.TIPOS:
                for relatorio in fetcher.RELATORIOS:
                    if (tipo, relatorio) in landed:
                        continue
                    records = await self._fetch_valores(ano_mes, tipo, relatorio)
                    if not records:
                        continue  # not published (or never published for this type)
                    published = True
                    rejected: Set[str] = set()
                    rows, accounts, n_bad = parse_valores(
                        records, ano_mes=ano_mes, tipo=tipo, relatorio=relatorio,
                        rejected=rejected,
                    )
                    dropped += n_bad
                    accepted += len(rows)
                    if n_bad:
                        logger.warning(
                            "IF.data %s tipo=%d relatorio=%s: %d row(s) failed validation, dropped",
                            ano_mes, tipo, relatorio, n_bad,
                        )
                    if rows:
                        # Labels first: a stored value always has its account row.
                        self._upsert(ACCOUNT_TABLE, accounts, ACCOUNT_CONFLICT, landed_rows)
                        self._replace_values(rows, landed_rows, rejected)
                        logger.info(
                            "IF.data %s tipo=%d relatorio=%s: %d rows",
                            ano_mes, tipo, relatorio, len(rows),
                        )
        except Exception as exc:
            if landed_rows[0]:
                raise PartialIngestError(
                    f"IF.data {ano_mes}: {describe(exc)} after {landed_rows[0]} rows",
                    rows=landed_rows[0],
                ) from exc
            raise
        total = landed_rows[0]

        note = f"{dropped} row(s) failed validation and were dropped" if dropped else None
        if published and not accepted:
            # Rows were published and every one was rejected: a source format
            # change, never a quiet "ok, 0 rows" (owner decision, #1464).
            raise IfDataNoValidRows(
                f"IF.data {ano_mes}: published rows, none passed validation "
                f"({dropped} dropped)"
            )
        if not published:
            if landed or have_register:
                return Outcome(0, "ok", "nothing new: every published slice is already stored")
            return Outcome(0, "skipped", f"IF.data has not published {ano_mes}")
        return Outcome(total, "ok", note)

    async def _run(self, plan: List[Tuple[str, Optional[bool]]], *, label: str) -> Dict[str, int]:
        """Run each (ano_mes, force) under its own audit row; raise after all ran."""
        total = 0
        failures: List[Tuple[str, BaseException]] = []
        for ano_mes, force in plan:
            run_id = str(uuid.uuid4())
            try:
                total += await audited(
                    self._pg, LOG_ENTITY, LOG_DOC_TYPE,
                    lambda am=ano_mes, fo=force, rid=run_id: self.ingest_quarter(
                        am, force=fo, run_id=rid,
                    ),
                    period_year=int(ano_mes[:4]), period_month=int(ano_mes[4:]),
                    run_id=run_id,
                )
            except Exception as exc:  # recorded by audited; raised below
                logger.error("IF.data %s %s failed: %s", label, ano_mes, describe(exc))
                failures.append((ano_mes, exc))
        logger.info("IF.data %s done: %d rows over %d quarter(s)", label, total, len(plan))
        if failures:
            raise IfDataRunFailed(failures, total)
        return {TOTALS_KEY: total}

    async def daily_update(self, today: Optional[date] = None) -> Dict[str, int]:
        """The last two closed quarters: new slices only, or all of them (see the module doc)."""
        today = today or date.today()
        # Monday: every slice. Otherwise None: ingest_quarter decides from the
        # quarter's previous audit row, inside its own audited work.
        force: Optional[bool] = True if today.weekday() == FULL_REFRESH_WEEKDAY else None
        plan = [(am, force) for am in fetcher.recent_quarters(today, 2)]
        return await self._run(plan, label="daily")

    async def backfill(
        self,
        start: str = fetcher.FIRST_ANO_MES,
        end: Optional[str] = None,
        today: Optional[date] = None,
    ) -> Dict[str, int]:
        """Every quarter from ``start`` to ``end`` (default: the last closed quarter), refetched."""
        last = end or fetcher.recent_quarters(today or date.today(), 1)[-1]
        plan = [(am, True) for am in fetcher.quarters_between(start, last)]
        return await self._run(plan, label="backfill")


def main() -> None:
    """Run the same two-quarter refresh as run_daily, with its normal audit and failures."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    asyncio.run(IfDataIngestor().daily_update())


if __name__ == "__main__":
    main()

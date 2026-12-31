"""
Postgres client wrapper for bulk upsert operations (Supabase-backed).

Requires:
  POSTGRES_URL — postgresql://user:pass@<supabase-host>/db?sslmode=require
"""

import io
import logging
import os
import threading
import time
from contextlib import AbstractContextManager, contextmanager
from datetime import date, datetime
from itertools import batched
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence, runtime_checkable

import psycopg2
import psycopg2.extras
import psycopg2.pool
from psycopg2.extras import Json

logger = logging.getLogger(__name__)

_DEFAULT_CHUNK_SIZE = 500
# See _get_pool_size() for why this is 4 and not max_connections.
_DEFAULT_POOL_SIZE = 4
_RETRY_DELAYS = (5, 10, 20, 40)

# libpq TCP keepalives. The ingest holds pooled connections idle for minutes
# (B3 corporate-events is one HTTP call per issuer — ~12 min of fetch before
# the upsert). Supabase's session pooler drops idle sockets well before the
# kernel default keepalive (2h), and the next write then hangs until
# `SSL SYSCALL error: EOF detected`. Probe after 30s idle so the pooler sees
# traffic and a dead peer is noticed in ~60s instead of ~15 min.
# Public: serve/pool.py passes the same settings to the read API's pool, where
# a connection can also sit idle between requests (#717).
KEEPALIVES = dict(
    keepalives=1,
    keepalives_idle=30,
    keepalives_interval=10,
    keepalives_count=3,
)

# Markers on psycopg2 errors that are safe to retry with a fresh connection.
# "connection" / "server closed" / statement_timeout were the original set;
# SSL SYSCALL EOF (run 33237536770, 2026-08-29) is the same class of death
# and was falling through to an immediate raise because none of those
# substrings appear in `SSL SYSCALL error: EOF detected`.
_TRANSIENT_DB_MARKERS = (
    "connection",
    "server closed",
    "57014",
    "statement timeout",
    "canceling statement",
    "ssl syscall",
    "eof detected",
    "ssl error",
    "broken pipe",
    "connection reset",
    "could not receive data",
    "could not send data",
    "terminating connection",
    "admin_shutdown",
    "crash shutdown",
    "57p01",
    "08006",
    "08003",
)


def _is_transient_db_error(exc: BaseException) -> bool:
    """True when the error is a dropped connection / cancelled statement."""
    msg = str(exc).lower()
    return any(marker in msg for marker in _TRANSIENT_DB_MARKERS)


def _norm_key(k: str) -> str:
    """Lowercase + strip underscores — collapses CSV header variants like
    'VL_TOTAL' / 'vl_total' / 'VlTotal' to a single canonical form."""
    return k.lower().replace("_", "")


# The typed CNPJ columns whose sibling source headers are dropped from `raw`.
# Explicit registry rather than an upward `store -> parsers` runtime crawl:
# `store` must not import `src.parsers.field_maps` or walk its modules.
# Call `register_typed_cnpj_source_keys()` to add new candidates at runtime;
# `tests/test_raw_cnpj_keys.py` pins these defaults to `src/parsers/field_maps`.
_TYPED_CNPJ_COLUMNS = ("cnpj", "cnpj_securit")
_DEFAULT_TYPED_CNPJ_SOURCE_KEYS: Dict[str, frozenset] = {
    # cnpjcompanhia: the VLMO tables (#1457), which key listed companies on cnpj.
    "cnpj": frozenset({"cnpjclasse", "cnpjcompanhia", "cnpjfundo", "cnpjfundoclasse"}),
    "cnpj_securit": frozenset({
        "cnpj", "cnpjemissora", "cnpjfundo", "cnpjsecurit", "cnpjsecuritizadora",
    }),
}
_typed_cnpj_source_keys_registry: Dict[str, set] = {
    col: set(keys) for col, keys in _DEFAULT_TYPED_CNPJ_SOURCE_KEYS.items()
}


def register_typed_cnpj_source_keys(column: str, source_keys: Iterable[str]) -> None:
    """Register CSV source headers that feed a typed CNPJ column.

    Normalized with ``_norm_key`` so callers may pass raw CSV headers
    (e.g. ``"CNPJ_FUNDO_CLASSE"``) or already-normalized keys.
    """
    bucket = _typed_cnpj_source_keys_registry.setdefault(column, set())
    bucket.update(_norm_key(str(k)) for k in source_keys)


def reset_typed_cnpj_source_keys() -> None:
    """Restore the typed CNPJ source-key registry to its built-in defaults."""
    _typed_cnpj_source_keys_registry.clear()
    for col, keys in _DEFAULT_TYPED_CNPJ_SOURCE_KEYS.items():
        _typed_cnpj_source_keys_registry[col] = set(keys)


def _typed_cnpj_source_keys() -> Dict[str, frozenset]:
    """{typed column: normalised CSV headers that feed it}.

    apply_map consumes only the candidate it chose, so a file that ships both
    CNPJ_FUNDO_CLASSE and the legacy CNPJ_FUNDO leaves the unchosen one in the
    residual. Those candidates are copies of the typed key and are dropped.
    Any other header that merely contains "cnpj" (CPF_CNPJ_EMISSOR_1,
    CPF_CNPJ_COMITENTE_1, ...) is source data the typed columns do not hold,
    and stays in `raw` exactly as the source gave it (#1122).
    """
    return {c: frozenset(v) for c, v in _typed_cnpj_source_keys_registry.items()}


def _strip_raw_duplicates(rows: List[Dict[str, Any]]) -> None:
    """Mutate `rows` in place: for each row that has a `raw` JSONB dict, drop
    any key whose case- and underscore-normalised form matches a sibling typed
    column. This eliminates the redundancy where every typed column has an
    identical copy inside raw (e.g. cvm_fi_diario row carrying both `vl_total`
    typed and `VL_TOTAL` in raw). Source-specific keys that don't collide
    (e.g. `TAB_IV_A_VL_PL`) are preserved for audit/re-mapping.

    When a `cnpj` / `cnpj_securit` typed column exists, also drops the raw keys
    that are that column's source candidates in the field maps (for example
    CNPJ_FUNDO beside CNPJ_FUNDO_CLASSE). No other key is dropped for
    containing "cnpj" (#1122)."""
    if not rows:
        return
    sample = rows[0]
    if "raw" not in sample:
        return
    typed_norm = {_norm_key(c) for c in sample.keys() if c != "raw"}
    source_keys = _typed_cnpj_source_keys()
    drop_norm = set(typed_norm)
    for col, keys in source_keys.items():
        if col in sample:
            drop_norm |= keys
    for row in rows:
        raw = row.get("raw")
        if not isinstance(raw, dict):
            continue
        kept = {k: v for k, v in raw.items() if _norm_key(k) not in drop_norm}
        # Keep as empty dict (not None) — several tables declare `raw JSONB NOT NULL`.
        row["raw"] = kept


def _get_upsert_chunk_size() -> int:
    raw = os.getenv("CVM_UPSERT_CHUNK_SIZE", str(_DEFAULT_CHUNK_SIZE)).strip()
    try:
        chunk_size = int(raw)
    except ValueError:
        logger.warning(
            "Invalid CVM_UPSERT_CHUNK_SIZE=%r; using default %d",
            raw,
            _DEFAULT_CHUNK_SIZE,
        )
        return _DEFAULT_CHUNK_SIZE
    if chunk_size < 1:
        logger.warning(
            "Non-positive CVM_UPSERT_CHUNK_SIZE=%r; using default %d",
            raw,
            _DEFAULT_CHUNK_SIZE,
        )
        return _DEFAULT_CHUNK_SIZE
    return chunk_size


def _get_pool_size() -> int:
    """How many Postgres connections the ingest may hold at once.

    Default 4, NOT the 160 max_connections the server allows (2026-10-14). The binding
    constraint is compute, not connection slots: the Supabase instance reports
    max_parallel_workers = 2 and max_worker_processes = 6 (a ~2 vCPU box), and
    the big writes go into single unpartitioned tables whose indexes every
    concurrent writer has to maintain. Past ~4 the writers mostly contend —
    on CPU, on the same B-tree pages, and on WAL — instead of adding
    throughput. Raise it only against a measured curve.
    """
    raw = os.getenv("CVM_DB_POOL_SIZE", str(_DEFAULT_POOL_SIZE)).strip()
    try:
        size = int(raw)
    except ValueError:
        logger.warning(
            "Invalid CVM_DB_POOL_SIZE=%r; using default %d", raw, _DEFAULT_POOL_SIZE
        )
        return _DEFAULT_POOL_SIZE
    if size < 1:
        logger.warning(
            "Non-positive CVM_DB_POOL_SIZE=%r; using default %d", raw, _DEFAULT_POOL_SIZE
        )
        return _DEFAULT_POOL_SIZE
    return size


def get_pool(dsn: str, *, minconn: int = 1, maxconn: int, **connect_kwargs: Any) -> Any:
    """Build a psycopg2 ``ThreadedConnectionPool``: the one pool factory.

    Every Postgres connection in ``src/`` and ``serve/`` comes from a pool
    this function builds: the ingest's ``_PgClient`` and the read-only
    ``serve.pool.ServePool``. A connection setting (SSL mode, keepalives,
    timeouts) is then fixed in one place. ``connect_kwargs`` go to libpq
    as-is; each caller keeps its own checkout and discard rules.
    """
    return psycopg2.pool.ThreadedConnectionPool(
        minconn, maxconn, dsn=dsn, **connect_kwargs
    )


def connect(dsn: str, **connect_kwargs: Any) -> Any:
    """Open ONE psycopg2 connection: the single-connection factory for scripts.

    One-off operator scripts (``scripts/``) need a plain connection, not a
    pool. They get it here so the libpq settings (``KEEPALIVES``) match the
    pool's. ``connect_kwargs`` go to libpq and win over the defaults (e.g.
    ``connect_timeout=20``). The DSN is used as given: reading env vars,
    stripping whitespace or swapping the pooler port stays in each script.
    """
    return psycopg2.connect(dsn, **{**KEEPALIVES, **connect_kwargs})


def _get_copy_threshold() -> Optional[int]:
    """Optional row-count threshold above which ``upsert_rows`` uses COPY staging.

    Controlled by ``CVM_COPY_THRESHOLD``. Unset or empty disables automatic
    switching (callers may still opt in with ``use_copy=True`` or
    ``copy_upsert_rows``).
    """
    raw = os.getenv("CVM_COPY_THRESHOLD", "").strip()
    if not raw:
        return None
    try:
        threshold = int(raw)
    except ValueError:
        logger.warning("Invalid CVM_COPY_THRESHOLD=%r; ignoring", raw)
        return None
    if threshold < 1:
        logger.warning("Non-positive CVM_COPY_THRESHOLD=%r; ignoring", raw)
        return None
    return threshold


@runtime_checkable
class Store(Protocol):
    """Persistence seam implemented by ``_PgClient`` and in-memory test fakes."""

    def cursor(self) -> AbstractContextManager[Any]: ...

    def upsert_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        conflict_columns: Optional[str] = None,
        *,
        use_copy: bool = False,
    ) -> int: ...

    def upsert_sgs_versions(self, rows: List[Dict[str, Any]]) -> int: ...

    def replace_scoped_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        conflict_columns: str,
        *,
        nulls_distinct: bool,
        scope_columns: Sequence[str] = ("cnpj", "period"),
        stats: Optional[Dict[str, int]] = None,
    ) -> int: ...


class _PgClient:
    """Pooled Postgres client for the ingest pipeline.

    Was a single connection guarded by an RLock. That made every write in the
    run serial: correct, and enough to stop the blocking upserts starving the
    asyncio event loop (the 2026-08-27 balancete failures), but it capped
    throughput at one writer no matter how many slices were in flight.

    Now a ``ThreadedConnectionPool``. Combined with ``CVMIngestor._store``
    running each parse+upsert through ``asyncio.to_thread``, N slices write
    genuinely in parallel while the loop stays free.

    Two details worth keeping:

    * **A semaphore fronts the pool.** ``ThreadedConnectionPool.getconn()``
      *raises* ``PoolError`` when every connection is checked out rather than
      waiting. Callers here would rather wait — an ingest slice that dies
      because the pool was momentarily busy is a fabricated failure. The
      semaphore makes "pool full" mean "block", which is what the single-lock
      version did.
    * **A connection that errored is discarded, not returned.** psycopg2 hands
      back a connection in a failed state after an exception; putting it
      straight back would deal the same broken connection to the next caller.
      ``cursor()`` closes it instead and the pool opens a fresh one — which is
      what makes ``reconnect()`` unnecessary as a separate step (see below).
    """

    def __init__(self, url: str, pool_size: Optional[int] = None) -> None:
        self._url = url
        self._size = pool_size or _get_pool_size()
        # minconn=1: open one eagerly so a bad POSTGRES_URL fails at startup
        # rather than on the first slice, an hour into a backfill.
        self._pool = get_pool(url, minconn=1, maxconn=self._size, **KEEPALIVES)
        self._slots = threading.Semaphore(self._size)
        logger.info("Postgres pool: %d connection(s)", self._size)

    @contextmanager
    def cursor(self):
        """Check a connection out of the pool and yield a cursor on it.

        Every caller uses ``with client.cursor() as cur:``, so the checkout is
        scoped exactly to the statements it serves. Holding it no longer than
        that is what keeps the pool from deadlocking under concurrency.
        """
        self._slots.acquire()
        conn = None
        broken = False
        try:
            conn = self._pool.getconn()
            # Idempotent and local — psycopg2 only touches the wire here if a
            # transaction is open, and the pool never hands one back mid-txn.
            conn.autocommit = True
            cur = conn.cursor()
            try:
                yield cur
            finally:
                try:
                    cur.close()
                except Exception:
                    # A cursor on an already-dead connection can raise on
                    # close. The connection is discarded below either way;
                    # masking the caller's real exception would be worse.
                    broken = True
        except Exception:
            broken = True
            raise
        finally:
            if conn is not None:
                try:
                    self._pool.putconn(conn, close=broken)
                except Exception:
                    logger.warning("failed returning a connection to the pool",
                                   exc_info=True)
            self._slots.release()

    def reconnect(self) -> None:
        """Retained for the upsert retry path; now close to a no-op.

        With one shared connection this had to physically reconnect. With a
        pool, ``cursor()`` has already discarded whatever connection failed, so
        the next checkout is a fresh one and there is nothing to reset here.
        Kept (and kept logging) because upsert_rows() calls it between retry
        attempts and the log line is a useful marker in a slow backfill.
        """
        logger.warning("Postgres retry: next checkout takes a fresh connection")

    def closeall(self) -> None:
        """Close every pooled connection. For tests and short-lived scripts."""
        try:
            self._pool.closeall()
        except Exception:
            logger.warning("failed closing the Postgres pool", exc_info=True)

    @property
    def pool_size(self) -> int:
        return self._size

    @property
    def url(self) -> str:
        return self._url

    def upsert_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        conflict_columns: Optional[str] = None,
        *,
        use_copy: bool = False,
    ) -> int:
        """Upsert rows into ``table`` using this pooled client."""
        return _upsert_rows_impl(
            self,
            table,
            rows,
            conflict_columns=conflict_columns,
            use_copy=use_copy,
        )

    def upsert_sgs_versions(self, rows: List[Dict[str, Any]]) -> int:
        """Persist current and superseded macro observations together."""
        return _upsert_sgs_versions(self, rows)

    def copy_upsert_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        conflict_columns: Optional[str] = None,
    ) -> int:
        """Upsert rows via ``COPY ... FROM STDIN`` into a TEMP staging table."""
        return _copy_upsert_rows_impl(
            self,
            table,
            rows,
            conflict_columns=conflict_columns,
        )

    def replace_scoped_rows(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        conflict_columns: str,
        *,
        nulls_distinct: bool,
        scope_columns: Sequence[str] = ("cnpj", "period"),
        stats: Optional[Dict[str, int]] = None,
    ) -> int:
        """Atomically replace each scope present in ``rows``."""
        return _replace_scoped_rows_impl(
            self,
            table,
            rows,
            conflict_columns,
            nulls_distinct=nulls_distinct,
            scope_columns=scope_columns,
            stats=stats,
        )


def get_pg_client() -> Any:
    """Return an initialised Postgres client (psycopg2-backed, pooled)."""
    url = os.environ.get("POSTGRES_URL")
    if not url:
        raise EnvironmentError("POSTGRES_URL must be set")
    url = "".join(url.split())
    return _PgClient(url)


def _has_store_method(client: Any, name: str) -> bool:
    """True when ``client``'s class explicitly defines method ``name``.

    Checking ``type(client)`` rather than ``hasattr(client, name)`` avoids
    tripping on ``MagicMock`` / ``NonCallableMock`` dynamic attributes while
    dispatching cleanly to ``_PgClient``, ``FakeStore``, and any other real
    ``Store`` implementation.
    """
    return callable(getattr(type(client), name, None))


def upsert_rows(
    client: Any,
    table: str,
    rows: List[Dict[str, Any]],
    conflict_columns: Optional[str] = None,
    *,
    use_copy: bool = False,
) -> int:
    """
    Upsert rows into a Postgres table in chunks.

    When `conflict_columns` is set, rows with duplicate conflict-key tuples are
    deduplicated (last write wins) before chunking — same behaviour as the
    previous PostgREST client.

    Delegates to ``client.upsert_rows(...)`` when ``client`` implements the
    ``Store`` seam (such as ``_PgClient`` or ``FakeStore``).

    Args:
        client:           _PgClient or Store instance
        table:            table name
        rows:             list of dicts to upsert
        conflict_columns: comma-separated column names for ON CONFLICT
        use_copy:         when True, stream chunks via COPY FROM STDIN staging

    Returns:
        Total number of rows processed.
    """
    if _has_store_method(client, "upsert_rows"):
        if use_copy:
            return client.upsert_rows(
                table, rows, conflict_columns=conflict_columns, use_copy=True
            )
        return client.upsert_rows(table, rows, conflict_columns=conflict_columns)
    return _upsert_rows_impl(
        client,
        table,
        rows,
        conflict_columns=conflict_columns,
        use_copy=use_copy,
    )


def copy_upsert_rows(
    client: Any,
    table: str,
    rows: List[Dict[str, Any]],
    conflict_columns: Optional[str] = None,
) -> int:
    """Upsert rows via ``COPY ... FROM STDIN`` staging into a TEMP table.

    Preserves all ``upsert_rows`` data-integrity guarantees (raw duplicate
    stripping, conflict-key last-write-wins dedup, ``IS DISTINCT FROM`` write
    suppression, and transient connection retries). Falls back cleanly to
    ``execute_values`` if the cursor does not expose ``copy_expert``.
    """
    if _has_store_method(client, "copy_upsert_rows"):
        return client.copy_upsert_rows(table, rows, conflict_columns=conflict_columns)
    return _copy_upsert_rows_impl(
        client,
        table,
        rows,
        conflict_columns=conflict_columns,
    )


def _upsert_rows_impl(
    client: Any,
    table: str,
    rows: List[Dict[str, Any]],
    conflict_columns: Optional[str] = None,
    *,
    use_copy: bool = False,
) -> int:
    if not rows:
        return 0

    threshold = _get_copy_threshold()
    if use_copy or (threshold is not None and len(rows) >= threshold):
        return _copy_upsert_rows_impl(
            client, table, rows, conflict_columns=conflict_columns
        )

    rows, cols, sql = _prepare_upsert(table, rows, conflict_columns)
    return _execute_values_upsert(client, table, rows, cols, sql)


def _execute_values_upsert(
    client: Any, table: str, rows: List[Dict[str, Any]], cols: List[str], sql: str, *, count_affected: bool = False
) -> int:
    chunk_size = _get_upsert_chunk_size()

    total = 0
    for i in range(0, len(rows), chunk_size):
        chunk = rows[i : i + chunk_size]
        values = [tuple(_adapt(r.get(c)) for c in cols) for r in chunk]

        def _write(cur, values=values):
            psycopg2.extras.execute_values(cur, sql, values, page_size=chunk_size)
            # Each chunk is one execute_values page, so rowcount covers the
            # whole chunk. Ordinary upserts still report rows processed.
            return cur.rowcount if count_affected else len(values)

        total += _with_retry(client, table, i, len(chunk), _write)

    return total


def upsert_compact_debenture_prices(client: Any, rows: List[Dict[str, Any]]) -> int:
    """Keep detailed observations intact when the incoming table omits their fields.

    A reduced table can also omit fields present in another reduced layout.
    Never attach a new receipt to old, non-NULL values from omitted columns.
    """
    if not rows:
        return 0
    table = "anbima_debenture_indicative"
    rows, cols, sql = _prepare_upsert(table, rows, "codigo,data_referencia")
    # A capture id identifies a run, so match the exact price receipt for the
    # existing instrument to confirm that its entire observation was compact.
    sql += """
        AND EXISTS (
            SELECT 1 FROM public.anbima_debenture_capture AS receipt
            WHERE receipt.capture_id = anbima_debenture_indicative.capture_id
              AND receipt.codigo = anbima_debenture_indicative.codigo
              AND receipt.page = 'precos'
              AND receipt.status = 'parsed'
              AND receipt.compact_prices
        )
        AND anbima_debenture_indicative.observed_at <= EXCLUDED.observed_at
    """
    # Both reduced layouts use compact_prices. Block a narrower observation
    # from updating a richer one when it would leave values from its receipt.
    for col in ("intervalo_min_pct", "intervalo_max_pct", "taxa_compra_pct",
                "taxa_venda_pct", "desvio_padrao", "pct_pu_par"):
        if col not in cols:
            sql += f" AND anbima_debenture_indicative.{col} IS NULL"
    return _execute_values_upsert(client, table, rows, cols, sql, count_affected=True)


def _escape_copy_text(value: str) -> str:
    """Escape a string for Postgres COPY TEXT format (tab-delimited, \\N NULL)."""
    return (
        value.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _format_copy_field(value: Any) -> str:
    """Serialize one Python value for Postgres COPY TEXT format."""
    if value is None:
        return "\\N"
    if isinstance(value, bool):
        return "t" if value else "f"
    # dict/list go through the same _adapt as execute_values, and a Json wrapper
    # is serialized with its own dumps (a caller's serializer for Decimal etc.),
    # so a batch writes the same JSON text whichever path it takes.
    value = _adapt(value)
    if isinstance(value, Json):
        return _escape_copy_text(value.dumps(value.adapted))
    if isinstance(value, (datetime, date)):
        return _escape_copy_text(value.isoformat())
    return _escape_copy_text(str(value))


def _serialize_copy_chunk(chunk: Sequence[Dict[str, Any]], cols: List[str]) -> io.StringIO:
    """Build a COPY TEXT stream for one chunk of rows."""
    buf = io.StringIO()
    for row in chunk:
        buf.write("\t".join(_format_copy_field(row.get(c)) for c in cols))
        buf.write("\n")
    buf.seek(0)
    return buf


def copy_to_stage(cur, table: str, cols: List[str], rows: Iterable[Dict[str, Any]]) -> int:
    """Stream validated rows into a caller-owned temporary table. Never commit a chunk."""
    from psycopg2 import sql

    statement = sql.SQL("COPY pg_temp.{} ({}) FROM STDIN").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, cols)),
    )
    total = 0
    for chunk in batched(rows, _get_upsert_chunk_size()):
        cur.copy_expert(statement, _serialize_copy_chunk(chunk, cols))
        if cur.rowcount != len(chunk):
            raise ValueError("incomplete COPY to staging table")
        total += len(chunk)
    return total


def _copy_upsert_rows_impl(
    client: Any,
    table: str,
    rows: List[Dict[str, Any]],
    conflict_columns: Optional[str] = None,
) -> int:
    if not rows:
        return 0

    rows, cols, conflict_clause = _dedup_and_prepare(table, rows, conflict_columns)
    col_list = ", ".join(cols)
    stage_table = "_copy_stage"
    create_sql = (
        f"CREATE TEMP TABLE {stage_table} ON COMMIT DROP AS"
        f" SELECT {col_list} FROM {table} WITH NO DATA"
    )
    copy_sql = f"COPY {stage_table} ({col_list}) FROM STDIN"
    merge_sql = (
        f"INSERT INTO {table} ({col_list})"
        f" SELECT {col_list} FROM {stage_table} {conflict_clause}"
    )
    fallback_sql = f"INSERT INTO {table} ({col_list}) VALUES %s {conflict_clause}"
    chunk_size = _get_upsert_chunk_size()

    total = 0
    for i in range(0, len(rows), chunk_size):
        chunk = rows[i : i + chunk_size]
        payload = _serialize_copy_chunk(chunk, cols)

        def _write(cur, chunk=chunk, payload=payload):
            if not callable(getattr(cur, "copy_expert", None)):
                values = [tuple(_adapt(r.get(c)) for c in cols) for r in chunk]
                psycopg2.extras.execute_values(
                    cur, fallback_sql, values, page_size=chunk_size
                )
                return

            cur.execute("BEGIN")
            try:
                cur.execute(create_sql)
                payload.seek(0)  # A retry must replay the whole chunk.
                cur.copy_expert(copy_sql, payload)
                cur.execute(merge_sql)
                cur.execute("COMMIT")
            except BaseException:
                try:
                    cur.execute("ROLLBACK")
                except Exception as rb_exc:
                    logger.warning("copy upsert %s: ROLLBACK failed: %s", table, rb_exc)
                raise

        _with_retry(client, table, i, len(chunk), _write)
        total += len(chunk)

    return total


def _adapt(v):
    if isinstance(v, (dict, list)):
        return Json(v)
    return v


def _conflict_keys(conflict_columns: Optional[str]) -> List[str]:
    return [c.strip() for c in (conflict_columns or "").split(",") if c.strip()]


def _dedup_and_prepare(
    table: str, rows: List[Dict[str, Any]], conflict_columns: Optional[str]
):
    """Strip raw duplicates, dedup on the conflict key, and build the conflict clause.

    Returns (rows, cols, conflict_clause). Shared by ``upsert_rows``,
    ``copy_upsert_rows``, and ``replace_scoped_rows``.
    """
    _strip_raw_duplicates(rows)

    keys = _conflict_keys(conflict_columns)
    if conflict_columns:
        # Replacing a value keeps the first occurrence's position in the batch.
        by_key = {tuple(row.get(k) for k in keys): row for row in rows}
        deduped = list(by_key.values())
        if len(deduped) < len(rows):
            logger.info(
                "upsert dedup: table=%s conflict=%s collapsed %d -> %d rows",
                table, conflict_columns, len(rows), len(deduped),
            )
        rows = deduped

    cols = list(rows[0].keys())
    if conflict_columns:
        # Only rewrite a row that actually changed. Without the WHERE, every
        # ON CONFLICT hit rewrites the row even when EXCLUDED is byte-identical,
        # and each rewrite is a new tuple version with a dead one left behind.
        # Measured 2026-09-01 (health diagnostic 14): cia_account_2019..2022 at
        # 55-78 updates per insert, cia_account_2026 at 47M updates on 1.2M
        # rows, cvm_fi_perfil at 31 — whole yearly files re-upserted daily,
        # unchanged. That is where the disk was going.
        #
        # Row-wise IS DISTINCT FROM treats NULL = NULL as "not distinct", so a
        # row whose only difference is a NULL still updates, and one with no
        # difference at all does not. The conflict key columns are left out of
        # the comparison: on the DO UPDATE path they are equal by definition.
        # jsonb `raw` compares by value, so key order inside it does not count
        # as a change.
        #
        # `total` is still len(rows): it is "rows processed", and _log_finish's
        # "fetched N but upserted 0" defect detector depends on that meaning.
        # It must not become an affected-row count, or an idle daily re-fetch
        # would read as every row having been dropped by validation.
        update_set = ", ".join(f"{c}=EXCLUDED.{c}" for c in cols)
        compared = [c for c in cols if c not in keys]
        if compared:
            lhs = ", ".join(f"{table}.{c}" for c in compared)
            rhs = ", ".join(f"EXCLUDED.{c}" for c in compared)
            conflict_clause = (
                f"ON CONFLICT ({conflict_columns}) DO UPDATE SET {update_set}"
                f" WHERE ({lhs}) IS DISTINCT FROM ({rhs})"
            )
        else:
            # Every supplied column is part of the key: a conflicting row is
            # already identical, and there is nothing to set.
            conflict_clause = f"ON CONFLICT ({conflict_columns}) DO NOTHING"
    else:
        conflict_clause = "ON CONFLICT DO NOTHING"

    return rows, cols, conflict_clause


def _prepare_upsert(
    table: str, rows: List[Dict[str, Any]], conflict_columns: Optional[str]
):
    """Dedup on the conflict key and build the INSERT ... ON CONFLICT statement.

    Returns (rows, cols, sql). Shared by upsert_rows and replace_scoped_rows so
    the two write exactly the same statement.
    """
    rows, cols, conflict_clause = _dedup_and_prepare(table, rows, conflict_columns)
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES %s {conflict_clause}"
    return rows, cols, sql


def _with_retry(client: Any, table: str, offset: int, size: int, work) -> Any:
    """Run `work(cur)` on a pooled cursor, retrying transient connection errors.

    A transient error (dropped connection, cancelled statement) is retried with
    a fresh connection after the _RETRY_DELAYS back-off; anything else raises at
    once, and so does the last transient error once the retries are spent.
    """
    started = time.monotonic()
    last_exc: Optional[Exception] = None
    for attempt, delay in enumerate((0, *_RETRY_DELAYS)):
        if delay:
            logger.warning(
                "upsert retry in %ds (table=%s chunk_offset=%d chunk_size=%d attempt=%d): %s",
                delay, table, offset, size, attempt, last_exc,
            )
            time.sleep(delay)
            client.reconnect()
        try:
            with client.cursor() as cur:
                result = work(cur)
            logger.debug(
                "upsert ok table=%s chunk_offset=%d rows=%d elapsed=%.2fs",
                table, offset, size, time.monotonic() - started,
            )
            return result
        except Exception as exc:
            if _is_transient_db_error(exc):
                last_exc = exc
            else:
                logger.error(
                    "Upsert failed table=%s chunk_offset=%d chunk_size=%d elapsed=%.2fs: %s",
                    table, offset, size, time.monotonic() - started, exc,
                )
                raise

    logger.error(
        "Upsert exhausted retries table=%s chunk_offset=%d chunk_size=%d elapsed=%.2fs: %s",
        table, offset, size, time.monotonic() - started, last_exc,
    )
    raise last_exc


@contextmanager
def transaction(client: Any):
    """Yield one pooled cursor inside ``BEGIN ... COMMIT``; ``ROLLBACK`` and re-raise on any error.

    For a caller whose statements must land together or not at all (several
    tables for one source unit). No retry: a failed transaction leaves nothing
    behind, and the caller decides. Write with ``execute_upsert`` inside it.
    """
    with client.cursor() as cur:
        cur.execute("BEGIN")
        try:
            yield cur
            cur.execute("COMMIT")
        except BaseException:
            try:
                cur.execute("ROLLBACK")
            except Exception as rb_exc:
                logger.warning("transaction: ROLLBACK failed: %s", rb_exc)
            raise


class SgsVersioningNotReady(RuntimeError):
    """The deployed current-value readers have not enabled SGS revisions."""


def upsert_sgs_versions(client: Any, rows: List[Dict[str, Any]]) -> int:
    """Write one new active version for each new or revised SGS observation."""
    if _has_store_method(client, "upsert_sgs_versions"):
        return client.upsert_sgs_versions(rows)
    return _upsert_sgs_versions(client, rows)


def _upsert_sgs_versions(client: Any, rows: List[Dict[str, Any]]) -> int:
    # Preserve the normal upsert's last-write-wins behavior within one payload.
    observations = {
        (row["series_code"], row["reference_date"]): row for row in rows
    }
    values = [
        (row["series_code"], row["series_name"], row["reference_date"], row["value"])
        for row in observations.values()
    ]
    if not values:
        return 0

    # Compare against the same numeric precision the migrations persist. A
    # value rounded by storage should not create a revision on every refresh.
    template = "(%s, %s, %s::date, %s::numeric(28,8))"
    incoming = "(VALUES %s) AS incoming(series_code, series_name, reference_date, value)"
    revision = """
        current.ativo
        AND current.series_code = incoming.series_code
        AND current.reference_date = incoming.reference_date
        AND current.value IS DISTINCT FROM incoming.value
    """
    find_revision = f"""
        SELECT 1 FROM public.bacen_sgs AS current JOIN {incoming} ON {revision} LIMIT 1
    """
    deactivate = f"""
        UPDATE public.bacen_sgs AS current SET ativo = FALSE
        FROM {incoming}
        WHERE {revision}
    """
    insert = """
        INSERT INTO public.bacen_sgs AS current (series_code, series_name, reference_date, value)
        VALUES %s
        ON CONFLICT (series_code, reference_date) WHERE ativo
        DO UPDATE SET series_name = EXCLUDED.series_name, value = EXCLUDED.value
        WHERE current.value IS DISTINCT FROM EXCLUDED.value
    """
    chunk_size = _get_upsert_chunk_size()
    written = 0
    with transaction(client) as cur:
        # Serialize SGS writers and prevent analytical activation from changing
        # the active key constraint mid-load. Readers can still use the table.
        cur.execute("LOCK TABLE public.bacen_sgs IN SHARE ROW EXCLUSIVE MODE")
        cur.execute("""
            SELECT EXISTS (
                SELECT 1 FROM pg_catalog.pg_constraint
                WHERE conrelid = 'public.bacen_sgs'::regclass
                  AND conname = 'uq_bacen_sgs'
            )
        """)
        legacy_key = cur.fetchone()[0]
        for offset in range(0, len(values), chunk_size):
            batch = values[offset:offset + chunk_size]
            if legacy_key:
                psycopg2.extras.execute_values(cur, find_revision, batch, template, page_size=chunk_size)
                if cur.fetchone() is not None:
                    raise SgsVersioningNotReady(
                        "SGS load contains a revision. Retry after applying the analytical readers."
                    )
            else:
                psycopg2.extras.execute_values(cur, deactivate, batch, template, page_size=chunk_size)
            psycopg2.extras.execute_values(cur, insert, batch, template, page_size=chunk_size)
            written += cur.rowcount
    return written


def execute_upsert(
    cur: Any, table: str, rows: List[Dict[str, Any]], conflict_columns: Optional[str] = None
) -> int:
    """The same ``INSERT ... ON CONFLICT DO UPDATE`` as ``upsert_rows``, on ``cur``, in one page.

    For use inside ``transaction``: it neither commits nor retries. Returns the
    rows processed, as ``upsert_rows`` does.
    """
    if not rows:
        return 0
    rows, cols, sql = _prepare_upsert(table, list(rows), conflict_columns)
    values = [tuple(_adapt(r.get(c)) for c in cols) for r in rows]
    psycopg2.extras.execute_values(cur, sql, values, page_size=len(values))
    return len(rows)


def replace_scoped_rows(
    client: Any,
    table: str,
    rows: List[Dict[str, Any]],
    conflict_columns: str,
    *,
    nulls_distinct: bool,
    scope_columns: Sequence[str] = ("cnpj", "period"),
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Make each scope present in `rows` hold exactly `rows`, then report.

    Delegates to ``client.replace_scoped_rows(...)`` when ``client`` implements
    the ``Store`` seam.

    A scope is one value of `scope_columns`: for the CDA blocks, one fund in
    one month. For every scope that appears in `rows`, the stored rows of that
    scope whose conflict key is not among the new rows are deleted, and the new
    rows are upserted exactly as upsert_rows would write them. A scope that
    does not appear in `rows` is not touched at all, so a partial or truncated
    file can never erase the funds it does not carry.

    The delete and the upsert of a scope run in ONE transaction, and a scope
    never straddles two: scopes are packed whole into batches of about the
    upsert chunk size (a scope bigger than that is a batch of its own). If a
    batch fails it rolls back whole and the stored rows of its scopes are as
    they were. A transient error retries the whole batch.

    `nulls_distinct` must match the arbiter of `conflict_columns`. A stored row
    survives exactly when the upsert will land on it: under NULLS DISTINCT a
    key with a NULL never conflicts, so such a row is compared with `=`, is
    deleted, and the new copy is inserted in its place (without this it would
    be re-inserted beside itself on every read). Under NULLS NOT DISTINCT the
    comparison is IS NOT DISTINCT FROM.

    `stats["rows_deleted"]` is increased after each committed batch, so a run
    that fails midway still reports what its committed batches removed.

    Returns the number of rows processed, as upsert_rows does.
    """
    if _has_store_method(client, "replace_scoped_rows"):
        return client.replace_scoped_rows(
            table,
            rows,
            conflict_columns,
            nulls_distinct=nulls_distinct,
            scope_columns=scope_columns,
            stats=stats,
        )
    return _replace_scoped_rows_impl(
        client,
        table,
        rows,
        conflict_columns,
        nulls_distinct=nulls_distinct,
        scope_columns=scope_columns,
        stats=stats,
    )


def _replace_scoped_rows_impl(
    client: Any,
    table: str,
    rows: List[Dict[str, Any]],
    conflict_columns: str,
    *,
    nulls_distinct: bool,
    scope_columns: Sequence[str] = ("cnpj", "period"),
    stats: Optional[Dict[str, int]] = None,
) -> int:
    if not rows:
        return 0
    keys = _conflict_keys(conflict_columns)
    missing = [c for c in scope_columns if c not in keys]
    if missing:
        raise ValueError(f"scope columns {missing} are not in the conflict key of {table}")

    rows, cols, upsert_sql = _prepare_upsert(table, rows, conflict_columns)
    for r in rows:
        if any(r.get(c) is None for c in scope_columns):
            raise ValueError(f"{table}: a row has no {'/'.join(scope_columns)}; refusing to replace")

    scopes: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in rows:
        scopes.setdefault(tuple(r.get(c) for c in scope_columns), []).append(r)

    chunk_size = _get_upsert_chunk_size()
    batches: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    for scope_rows in scopes.values():
        if current and len(current) + len(scope_rows) > chunk_size:
            batches.append(current)
            current = []
        current.extend(scope_rows)
    if current:
        batches.append(current)

    key_list = ", ".join(keys)
    scope_list = ", ".join(scope_columns)
    rest = [c for c in keys if c not in scope_columns]
    op = "=" if nulls_distinct else "IS NOT DISTINCT FROM"
    same_key = " AND ".join(
        [f"k.{c} = t.{c}" for c in scope_columns] + [f"k.{c} {op} t.{c}" for c in rest]
    )
    same_scope = " AND ".join(f"t.{c} = s.{c}" for c in scope_columns)
    create_sql = (
        f"CREATE TEMP TABLE _replace_keys ON COMMIT DROP AS"
        f" SELECT {key_list} FROM {table} WITH NO DATA"
    )
    keys_sql = f"INSERT INTO _replace_keys ({key_list}) VALUES %s"
    delete_sql = (
        f"DELETE FROM {table} AS t"
        f" USING (SELECT DISTINCT {scope_list} FROM _replace_keys) AS s"
        f" WHERE {same_scope}"
        f" AND NOT EXISTS (SELECT 1 FROM _replace_keys AS k WHERE {same_key})"
    )

    total = 0
    offset = 0
    for batch in batches:
        key_values = [tuple(_adapt(r.get(c)) for c in keys) for r in batch]
        values = [tuple(_adapt(r.get(c)) for c in cols) for r in batch]

        def _replace(cur, key_values=key_values, values=values):
            cur.execute("BEGIN")
            try:
                cur.execute(create_sql)
                psycopg2.extras.execute_values(
                    cur, keys_sql, key_values, page_size=len(key_values)
                )
                cur.execute("ANALYZE _replace_keys")
                cur.execute(delete_sql)
                deleted = cur.rowcount if isinstance(cur.rowcount, int) and cur.rowcount > 0 else 0
                psycopg2.extras.execute_values(cur, upsert_sql, values, page_size=len(values))
                cur.execute("COMMIT")
            except BaseException:
                # The pool discards this connection on the way out, which also
                # ends the transaction; the ROLLBACK just says so first. Its own
                # failure is logged, and the original error is what propagates.
                try:
                    cur.execute("ROLLBACK")
                except Exception as rb_exc:
                    logger.warning("replace %s: ROLLBACK failed: %s", table, rb_exc)
                raise
            return deleted

        deleted = _with_retry(client, table, offset, len(batch), _replace)
        if stats is not None:
            stats["rows_deleted"] = stats.get("rows_deleted", 0) + deleted
        if deleted:
            logger.info(
                "replace %s: removed %d stored row(s) the new file no longer carries"
                " (%d scope rows offset %d)", table, deleted, len(batch), offset,
            )
        total += len(batch)
        offset += len(batch)

    return total

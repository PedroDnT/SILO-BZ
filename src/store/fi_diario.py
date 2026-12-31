"""Atomic FI daily revisions. Readers keep the existing current projection."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from re import fullmatch

from psycopg2 import sql
from psycopg2.errors import UniqueViolation

from src.parsers.fi_diario import DailyMember, PARSER_VERSION, daily_rows, read_member
from src.parsers.field_maps.fi_diario import FIELD_MAP
from src.store.pg_client import copy_to_stage, transaction

_KEYS = "cnpj, dt_comptc, id_subclasse"
_VALUES = ("tp_fundo", "vl_total", "vl_quota", "vl_patrim_liq", "captc_dia", "resg_dia", "nr_cotst", "raw")
_COLUMNS = _KEYS + ", " + ", ".join(_VALUES)


@dataclass(frozen=True)
class CompleteRevision:
    """Independent review of a closed month's ZIP and every proposed retirement.

    A fresh 200 response or a matching *count* alone cannot distinguish an
    omission from a correction. The scheduled path supplies no removal plan.
    """

    period: date
    previous_id: int
    archive_sha256: str
    source_rows: int
    fund_count: int
    removed_keys: frozenset[tuple[str, date, str]]


@dataclass(frozen=True)
class Predecessor:
    """The receipt or, on first adoption, the unversioned month before download."""

    id: int
    projection_sha256: str | None


def lock_month(cur, period: date) -> None:
    """One transaction per FI month, also shared with the bank pilot."""
    cur.execute("SELECT pg_try_advisory_xact_lock(71527, %s)", (period.year * 100 + period.month,))
    if not cur.fetchone()[0]:
        raise ValueError("FI daily month is busy")


@dataclass(frozen=True)
class _Receipt:
    id: int
    previous_id: int
    archive_sha256: str
    member_sha256: str
    validated_through: datetime | None
    observed_at: datetime
    source_rows: int
    current_rows: int
    fund_count: int
    parser_version: int
    projection_sha256: str


def _latest(cur, period: date, *, lock=False) -> _Receipt | None:
    cur.execute("""
        SELECT id, coalesce(previous_id, 0), archive_sha256, member_sha256, validated_through,
               observed_at, source_rows, current_rows, fund_count, parser_version, projection_sha256
        FROM public.cvm_fi_diario_revision WHERE period = %s ORDER BY id DESC LIMIT 1
    """ + (" FOR UPDATE" if lock else ""), (period,))
    row = cur.fetchone()
    return _Receipt(*row) if row else None


def read_predecessor(client, period: date) -> Predecessor:
    """Pin the initial projection too. An empty month has a NULL fingerprint."""
    with client.cursor() as cur:
        latest = _latest(cur, period)
        if latest:
            return Predecessor(latest.id, latest.projection_sha256)
        # A concurrent adoption between these reads will also change the
        # receipt ID. Reject it under the month lock before publication.
        return Predecessor(0, _projection_sha256(cur, period))


def _lock_projection(cur, period: date) -> None:
    """Lock the actual leaf, including writes made outside the monthly ingestor."""
    # Concurrent sibling months can stage in parallel and queue for publication.
    # The advisory lock has already excluded a competing writer of this month.
    cur.execute("LOCK TABLE ONLY public.cvm_fi_diario IN ACCESS SHARE MODE")
    year = f"cvm_fi_diario_{period.year}"
    cur.execute("SELECT to_regclass(%s)", ("public." + year,))
    leaf = year if cur.fetchone()[0] else "cvm_fi_diario_future"
    cur.execute(sql.SQL("LOCK TABLE ONLY public.{} IN SHARE ROW EXCLUSIVE MODE").format(
        sql.Identifier(leaf)))
    cur.execute("""
        SELECT pg_get_expr(c.relpartbound, c.oid)
        FROM pg_inherits h JOIN pg_class c ON c.oid = h.inhrelid
        WHERE h.inhparent = 'public.cvm_fi_diario'::regclass
          AND pg_get_partkeydef(h.inhparent) = 'RANGE (dt_comptc)'
          AND h.inhrelid = %s::regclass AND NOT h.inhdetachpending
          AND c.relkind = 'r' AND c.relispartition
    """, ("public." + leaf,))
    row = cur.fetchone()
    # ISO DateStyle is transaction-local. The catch-all starts immediately
    # after the last annual leaf and is moved on each January rollover.
    annual = f"FOR VALUES FROM ('{period.year}-01-01') TO ('{period.year + 1}-01-01')"
    if not row or (leaf == year and row[0] != annual):
        raise ValueError("FI daily annual partition missing or misbound")
    if leaf != year:
        match = fullmatch(r"FOR VALUES FROM \('([0-9]{4})-01-01'\) TO \(MAXVALUE\)", row[0])
        if not match or period.year < int(match[1]):
            raise ValueError("FI daily future partition missing or misbound")


def _stage(cur, member: DailyMember) -> tuple[int, int, int]:
    cur.execute(f"""
        CREATE TEMP TABLE fi_daily_stage ON COMMIT DROP AS
        SELECT {_COLUMNS} FROM public.cvm_fi_diario WITH NO DATA
    """)
    source_rows = copy_to_stage(cur, "fi_daily_stage", [*FIELD_MAP, "raw"], daily_rows(member))
    # Deduplicate over the entire member, even across COPY boundaries. Only
    # the two known legacy / class pairs have a deterministic winner.
    # Identical copies have the same meaning. A third row is ambiguous.
    cur.execute(f"""
        SELECT 1 FROM pg_temp.fi_daily_stage GROUP BY {_KEYS}
        HAVING count(*) > 2 LIMIT 1
    """)
    if cur.fetchone():
        raise ValueError("FI daily ambiguous duplicate natural key")
    cur.execute("""
        DELETE FROM pg_temp.fi_daily_stage a USING pg_temp.fi_daily_stage b
        WHERE (a.cnpj, a.dt_comptc, a.id_subclasse) = (b.cnpj, b.dt_comptc, b.id_subclasse)
          AND ((a.tp_fundo, b.tp_fundo) IN (('FI', 'CLASSES - FIF'), ('FAPI', 'CLASSE FIF/FAPI'))
               OR (a.ctid > b.ctid AND a IS NOT DISTINCT FROM b))
    """)
    current_rows = source_rows - cur.rowcount
    try:
        cur.execute(f"CREATE UNIQUE INDEX ON pg_temp.fi_daily_stage ({_KEYS})")
    except UniqueViolation:
        # Never expose a holder's natural key in application logs.
        raise ValueError("FI daily ambiguous duplicate natural key") from None
    cur.execute("ANALYZE pg_temp.fi_daily_stage")
    cur.execute("SELECT count(*), count(DISTINCT cnpj) FROM pg_temp.fi_daily_stage")
    count, funds = cur.fetchone()
    if not count or count != current_rows:
        raise ValueError("FI daily stage did not reconcile")
    return source_rows, count, funds


def _changes(cur, period: date) -> tuple[int, int, int, bool]:
    """Compare just the requested partition slice, before touching any live row."""
    losses = " OR ".join(f"(d.{col} IS NOT NULL AND s.{col} IS NULL)" for col in _VALUES)
    old = ", ".join("d." + col for col in _VALUES)
    new = ", ".join("s." + col for col in _VALUES)
    cur.execute(f"""
        CREATE TEMP TABLE fi_daily_delta ON COMMIT DROP AS
        SELECT {_KEYS}, s.cnpj IS NULL AS removed,
               s.cnpj IS NOT NULL AND ({losses}) AS lost_value,
               CASE WHEN d.cnpj IS NOT NULL THEN to_jsonb(d) END AS prior
        FROM (
            SELECT * FROM public.cvm_fi_diario
            WHERE dt_comptc >= %s AND dt_comptc < (%s + interval '1 month')::date
        ) d FULL JOIN pg_temp.fi_daily_stage s USING ({_KEYS})
        WHERE d.cnpj IS NULL OR s.cnpj IS NULL OR ({old}) IS DISTINCT FROM ({new})
    """, (period, period))
    cur.execute(f"CREATE UNIQUE INDEX ON pg_temp.fi_daily_delta ({_KEYS})")
    cur.execute("ANALYZE pg_temp.fi_daily_delta")
    cur.execute("""
        SELECT count(*) FILTER (WHERE prior IS NULL), count(*) FILTER (WHERE removed),
               count(*) FILTER (WHERE prior IS NOT NULL AND NOT removed),
               coalesce(bool_or(lost_value), false)
        FROM pg_temp.fi_daily_delta
    """)
    return cur.fetchone()


def _projection_sha256(cur, period: date) -> str | None:
    """Detect out-of-band edits between receipts, including raw data and timestamps."""
    # record_send gives each typed field a length and a null marker and is
    # independent of the session's timezone, DateStyle, or JSON presentation.
    cur.execute("""
        SELECT encode(sha256(string_agg(sha256(record_send(d)), ''::bytea
            ORDER BY cnpj COLLATE "C", dt_comptc, id_subclasse COLLATE "C")), 'hex')
        FROM public.cvm_fi_diario d
        WHERE dt_comptc >= %s AND dt_comptc < (%s + interval '1 month')::date
    """, (period, period))
    return cur.fetchone()[0]


def _check_review(cur, member, previous, rows, funds, removed, review, *, replay_id=None):
    """Compare the independent plan to this exact delta or to its committed history."""
    if replay_id:
        cur.execute(f"""
            SELECT {_KEYS} FROM public.cvm_fi_diario_history
            WHERE period=%s AND revision_id=%s AND removed
        """, (member.period, replay_id))
    else:
        if len(review.removed_keys) != removed:
            raise ValueError("FI daily review differs from missing natural keys")
        cur.execute(f"SELECT {_KEYS} FROM pg_temp.fi_daily_delta WHERE removed")
    actual = CompleteRevision(member.period, previous, member.archive_sha256, rows, funds,
                              frozenset(cur.fetchall()))
    if review != actual:
        raise ValueError("FI daily revision does not match the reviewed edition or removal set")


def _check_coverage(cur, period, *, cold, removed, lost_value, reviewed):
    cur.execute("""
        SELECT date_trunc('month', clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date
    """)
    today, = cur.fetchone()
    if period > today:
        raise ValueError("FI daily future month")
    if cold and period < today and not reviewed:
        # On a cold closed-month load there is no stored coverage to compare
        # with. Even a syntactically complete one-row ZIP can be a truncation.
        raise ValueError("FI daily first closed-month load requires a reviewed baseline")
    if not removed and not lost_value:
        return
    if not reviewed:
        raise ValueError("FI daily incomplete or revised member: review missing natural keys or measurements")
    if period == today:
        raise ValueError("FI daily open month cannot retire keys or measurements")
    # A key-level review is not approval to lose an entire fund, reporting
    # date or previously populated column.
    empty_columns = " OR ".join(
        f"(bool_or(prior->>'{col}' IS NOT NULL) AND NOT EXISTS "
        f"(SELECT FROM pg_temp.fi_daily_stage WHERE {col} IS NOT NULL))"
        for col in _VALUES[1:-1])
    cur.execute(f"""
        SELECT 1 WHERE EXISTS (
            SELECT FROM pg_temp.fi_daily_delta d WHERE d.removed
              AND NOT EXISTS (SELECT FROM pg_temp.fi_daily_stage s WHERE s.cnpj = d.cnpj)
        ) OR EXISTS (
            SELECT FROM pg_temp.fi_daily_delta d WHERE d.removed
              AND NOT EXISTS (SELECT FROM pg_temp.fi_daily_stage s WHERE s.dt_comptc = d.dt_comptc)
        ) OR (SELECT {empty_columns} FROM pg_temp.fi_daily_delta WHERE prior IS NOT NULL)
    """)
    if cur.fetchone():
        raise ValueError("FI daily missing fund, reporting day or measurement column")


def _save_history(cur, period, revision_id, removed, changed):
    cur.execute("""
        INSERT INTO public.cvm_fi_diario_history
            (revision_id, period, cnpj, dt_comptc, id_subclasse, removed, prior)
        SELECT %s, %s, cnpj, dt_comptc, id_subclasse, removed, prior
        FROM pg_temp.fi_daily_delta WHERE prior IS NOT NULL
        ON CONFLICT ON CONSTRAINT uq_diario_history DO NOTHING
    """, (revision_id, period))
    if cur.rowcount != removed + changed:
        raise ValueError("FI daily history did not reconcile")
    cur.execute(f"""
        SELECT 1 FROM (
            SELECT * FROM public.cvm_fi_diario_history WHERE revision_id = %s
        ) h FULL JOIN (
            SELECT * FROM pg_temp.fi_daily_delta WHERE prior IS NOT NULL
        ) x USING ({_KEYS})
        WHERE (h.removed, h.prior) IS DISTINCT FROM (x.removed, x.prior)
        LIMIT 1
    """, (revision_id,))
    if cur.fetchone():
        raise ValueError("FI daily history differs from prior observations")


def _publish(cur, period, observed_at, added, removed, changed):
    cur.execute("""
        DELETE FROM public.cvm_fi_diario d USING pg_temp.fi_daily_delta x
        WHERE x.removed AND d.dt_comptc >= %s AND d.dt_comptc < (%s + interval '1 month')::date
          AND (d.cnpj, d.dt_comptc, d.id_subclasse) = (x.cnpj, x.dt_comptc, x.id_subclasse)
          AND to_jsonb(d) = x.prior
    """, (period, period))
    if cur.rowcount != removed:
        raise ValueError("FI daily retirements did not reconcile")
    assignments = ", ".join(f"{col} = EXCLUDED.{col}" for col in (*_VALUES, "fetched_at"))
    cur.execute(f"""
        INSERT INTO public.cvm_fi_diario ({_COLUMNS}, fetched_at)
        SELECT {_COLUMNS}, %s FROM pg_temp.fi_daily_stage JOIN pg_temp.fi_daily_delta
        USING ({_KEYS}) WHERE NOT removed
        ON CONFLICT ON CONSTRAINT uq_fi_diario DO UPDATE SET {assignments}
    """, (observed_at,))
    if cur.rowcount != added + changed:
        raise ValueError("FI daily changes did not reconcile")


def _verify_projection(cur, period, observed_at):
    """Affected row counts alone miss e.g. a value rewritten by a trigger."""
    old = ", ".join("d." + col for col in _VALUES)
    new = ", ".join("s." + col for col in _VALUES)
    # Every successful publish must check the whole month. LIMIT 1 can
    # select a nested loop that scans the delta for every unchanged row.
    cur.execute(f"""
        SELECT count(*) FROM (
            SELECT * FROM public.cvm_fi_diario
            WHERE dt_comptc >= %s AND dt_comptc < (%s + interval '1 month')::date
        ) d FULL JOIN pg_temp.fi_daily_stage s USING ({_KEYS})
        LEFT JOIN pg_temp.fi_daily_delta x USING ({_KEYS})
        WHERE d.cnpj IS NULL OR s.cnpj IS NULL OR ({old}) IS DISTINCT FROM ({new})
           OR d.fetched_at > %s OR (x.cnpj IS NOT NULL AND d.fetched_at <> %s)
    """, (period, period, observed_at, observed_at))
    if cur.fetchone()[0]:
        raise ValueError("FI daily final projection differs from stage")


def store_month(client, period: date, archive: bytes, source_url: str, modified: datetime | None,
                expected: Predecessor, review: CompleteRevision | None,
                check_count: Callable[[int, int], None],
                finish: Callable[[object, int, int], None]) -> tuple[int, int]:
    """Stage, verify, archive and publish on one connection. No automatic retries."""
    member = read_member(archive, period)
    if modified is not None and modified.utcoffset() is None:
        raise ValueError("FI daily Last-Modified has no time zone")
    with transaction(client) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cur.execute("SET LOCAL row_security = off")
        cur.execute("SET LOCAL search_path = pg_catalog, pg_temp")
        cur.execute("SET LOCAL DateStyle = 'ISO, YMD'")
        cur.execute("SET LOCAL lock_timeout = '2min'")
        lock_month(cur, period)
        if modified is not None:
            cur.execute("SELECT %s > clock_timestamp()", (modified,))
            if cur.fetchone()[0]:
                raise ValueError("FI daily future Last-Modified")
        last = _latest(cur, period, lock=True)
        if (last.id if last else 0) != expected.id:
            raise ValueError("FI daily stale predecessor")
        replay = last is not None and last.archive_sha256 == member.archive_sha256
        if last and not replay:
            if last.validated_through and (not modified or modified <= last.validated_through):
                raise ValueError("FI daily stale Last-Modified")
            if not last.validated_through and review is None:
                raise ValueError("FI daily incomparable edition requires review")

        source_rows, count, funds = _stage(cur, member)
        check_count(source_rows, count)
        _lock_projection(cur, period)
        if ((last and last.projection_sha256 != expected.projection_sha256)
                or _projection_sha256(cur, period) != expected.projection_sha256):
            raise ValueError("FI daily projection differs from its pre-download baseline")
        added, removed, changed, lost = _changes(cur, period)
        if replay:
            if (added or removed or changed or last.member_sha256 != member.member_sha256
                    or (last.source_rows, last.current_rows, last.fund_count, last.parser_version)
                    != (source_rows, count, funds, PARSER_VERSION)):
                raise ValueError("FI daily identical edition no longer reconciles")
            if review is not None:
                _check_review(cur, member, last.previous_id, source_rows, funds, 0, review, replay_id=last.id)
            if modified and (not last.validated_through or modified > last.validated_through):
                cur.execute("""
                    UPDATE public.cvm_fi_diario_revision SET validated_through = %s
                    WHERE id = %s AND (validated_through IS NULL OR validated_through < %s)
                """, (modified, last.id, modified))
                if cur.rowcount != 1:
                    raise ValueError("FI daily validator conflict")
            finish(cur, count, 0)
            return count, 0
        _check_coverage(cur, period, cold=count == added and not removed, removed=removed,
                        lost_value=lost, reviewed=review is not None)
        if review is not None:
            _check_review(cur, member, expected.id, source_rows, funds, removed, review)
        cur.execute("SELECT clock_timestamp()")
        observed_at, = cur.fetchone()
        if last and observed_at <= last.observed_at:
            raise ValueError("FI daily non-increasing observation time")
        _publish(cur, period, observed_at, added, removed, changed)
        _verify_projection(cur, period, observed_at)
        projection = _projection_sha256(cur, period)
        cur.execute("""
            INSERT INTO public.cvm_fi_diario_revision
                (period, previous_id, observed_at, source_url, source_last_modified, validated_through,
                 projection_sha256, archive_sha256, member_name, member_sha256, parser_version,
                 source_rows, current_rows, fund_count, removed_rows)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING RETURNING id
        """, (period, expected.id or None, observed_at, source_url, modified, modified, projection,
              member.archive_sha256, member.name, member.member_sha256, PARSER_VERSION,
              source_rows, count, funds, removed))
        receipt = cur.fetchone()
        if not receipt:
            raise ValueError("FI daily revision conflict")
        _save_history(cur, period, receipt[0], removed, changed)
        finish(cur, count, removed)
        return count, removed


def daily_as_of(client, cnpj: str, period: date, cutoff: datetime) -> list[dict]:
    """One fund's known month at an observation cutoff. No history is inferred
    before adoption. A version starts at fetched_at and ends at supersession.
    """
    if cutoff.utcoffset() is None or period.day != 1:
        raise ValueError("FI daily requires an offset-aware cutoff and first of month")
    with client.cursor() as cur:
        cur.execute("""
            WITH visible AS (
                SELECT 1 FROM public.cvm_fi_diario_revision
                WHERE period = %s AND observed_at <= %s LIMIT 1
            ), versions AS (
                SELECT d.* FROM public.cvm_fi_diario d
                WHERE d.cnpj = %s AND d.dt_comptc >= %s AND d.dt_comptc < (%s + interval '1 month')::date
                UNION ALL
                SELECT (jsonb_populate_record(NULL::public.cvm_fi_diario, h.prior)).*
                FROM public.cvm_fi_diario_history h
                JOIN public.cvm_fi_diario_revision r ON r.id = h.revision_id
                WHERE h.cnpj = %s AND h.period = %s AND r.observed_at > %s
            )
            SELECT v.* FROM versions v CROSS JOIN visible
            WHERE v.fetched_at <= %s ORDER BY v.dt_comptc, v.id_subclasse
        """, (period, cutoff, cnpj, period, period, cnpj, period, cutoff, cutoff))
        columns = [c.name for c in cur.description]
        return [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]

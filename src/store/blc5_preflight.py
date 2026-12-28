"""Verify the already deployed August pilot contract. Never provision it here."""

from datetime import date
from pathlib import Path


_POSITIONS = "cvm_fi_cda_bancos"
_RELEASE = "cvm_fi_cda_bancos_release"
_WITHDRAWAL = "cvm_fi_cda_bancos_withdrawal"
_FK = "FOREIGN KEY (release_id, period) REFERENCES public.cvm_fi_cda_bancos_release(id, period)"
_KEYS = {
    _POSITIONS: {
        (_POSITIONS + "_check", "CHECK (((date_trunc('month'::text, (dt_comptc)::timestamp without time zone))::date = period))"),
        (_POSITIONS + "_cnpj_check", "CHECK ((cnpj ~ '^[0-9]{14}$'::text))"),
        (_POSITIONS + "_cnpj_emissor_check", "CHECK ((cnpj_emissor ~ '^[0-9]{14}$'::text))"),
        (_POSITIONS + "_row_hash_check", "CHECK ((row_hash ~ '^[0-9a-f]{64}$'::text))"),
        (_POSITIONS + "_source_record_check", "CHECK ((source_record > 0))"),
        ("fk_bancos_release", _FK),
        ("uq_bancos_occurrence", "UNIQUE (release_id, source_record)"),
    },
    _RELEASE: {
        (_RELEASE + "_archive_sha256_check", "CHECK ((archive_sha256 ~ '^[0-9a-f]{64}$'::text))"),
        (_RELEASE + "_member_sha256_check", "CHECK ((member_sha256 ~ '^[0-9a-f]{64}$'::text))"),
        (_RELEASE + "_period_check", "CHECK (((EXTRACT(day FROM period) = (1)::numeric) AND (period >= '2023-01-01'::date)))"),
        (_RELEASE + "_check", "CHECK (((unresolved_rows >= 0) AND (unresolved_rows <= source_rows)))"),
        (_RELEASE + "_fund_count_check", "CHECK ((fund_count > 0))"),
        (_RELEASE + "_source_rows_check", "CHECK ((source_rows > 0))"),
        ("cvm_fi_cda_bancos_release_pkey", "PRIMARY KEY (id)"),
        ("uq_bancos_observation", "UNIQUE (period, first_observed_at)"),
        ("uq_bancos_release_period", "UNIQUE (id, period)"),
    },
    _WITHDRAWAL: {
        (_WITHDRAWAL + "_reason_check", "CHECK ((reason ~ '[^[:space:]]'::text))"),
        ("fk_bancos_withdrawal_release", _FK),
        ("uq_bancos_withdrawal", "UNIQUE (release_id)"),
        ("uq_bancos_withdrawal_approval", "UNIQUE (approval_id)"),
    },
}

# A load depends on an unambiguous chain of private FI receipts. A withdrawal
# must remain possible if that independent subsystem needs recovery.
_DAILY_KEYS = {
    "cvm_fi_diario_revision": {
        ("ck_diario_forward", "CHECK ((previous_id < id))"),
        ("uq_diario_successor", "UNIQUE NULLS NOT DISTINCT (period, previous_id)"),
        ("uq_diario_revision_time", "UNIQUE (period, observed_at)"),
        ("fk_diario_previous", "FOREIGN KEY (previous_id, period) REFERENCES public.cvm_fi_diario_revision(id, period)"),
    },
    "cvm_fi_diario_history": {
        ("uq_diario_history", "UNIQUE (cnpj, dt_comptc, id_subclasse, revision_id)"),
        ("fk_diario_history_revision", "FOREIGN KEY (revision_id, period) REFERENCES public.cvm_fi_diario_revision(id, period)"),
    },
}


def _check_value_columns(cur) -> None:
    """Verify unrounded numbers and full-precision dates, including absent defaults."""
    cur.execute("""
        SELECT c.relname, a.attname, a.atttypid = 'timestamptz'::regtype AS is_timestamp,
               a.attnotnull, pg_get_expr(d.adbin, d.adrelid)
        FROM pg_class c
        JOIN pg_attribute a ON a.attrelid = c.oid
        LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
        WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY(%s)
          AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
          AND a.atttypid IN ('timestamptz'::regtype, 'numeric'::regtype)
          AND a.atttypmod = -1
    """, (list(_KEYS),))
    values = cur.fetchall()
    if {(t, col, required, default) for t, col, is_time, required, default in values if is_time} != {
        (_RELEASE, "first_observed_at", True, None),
        (_RELEASE, "ingested_at", True, "clock_timestamp()"),
        (_RELEASE, "published_at", False, None),
        (_WITHDRAWAL, "withdrawn_at", True, "clock_timestamp()"),
    }:
        raise ValueError("BLC_5 timestamp preflight failed (type, nullability or default)")
    # All five fields are unconstrained NUMERIC. Even a widened NUMERIC(p,s)
    # can silently round a filed rate without affecting the BRL total.
    if {(t, col) for t, col, is_time, required, default in values
            if not is_time and not required and default is None} != {
        (_RELEASE, "reported_brl"),
        (_POSITIONS, "vl_merc_pos_final"),
        (_POSITIONS, "pr_indexador_posfx"),
        (_POSITIONS, "pr_cupom_posfx"),
        (_POSITIONS, "pr_taxa_prefx"),
    }:
        raise ValueError("BLC_5 numeric preflight failed (precision, nullability or default)")


def _check_storage(cur, load: bool) -> None:
    """Check inside the writer transaction at admission and before success."""
    cur.execute("SET LOCAL search_path = pg_catalog, pg_temp")
    _check_value_columns(cur)
    tables = list(_KEYS) + (list(_DAILY_KEYS) if load else [])
    cur.execute("""
        SELECT c.relname, k.conname, pg_get_constraintdef(k.oid)
        FROM pg_class c
        JOIN pg_constraint k ON k.conrelid = c.oid AND k.contype IN ('p','u','f','c')
        WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY(%s)
          AND c.relkind = 'r' AND c.relpersistence = 'p' AND c.relrowsecurity
          AND NOT c.relforcerowsecurity AND NOT c.relhasrules AND NOT c.relhassubclass AND NOT c.relispartition
          AND NOT EXISTS (SELECT FROM pg_policy WHERE polrelid = c.oid)
          AND NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid = c.oid
                          AND (NOT tgisinternal OR tgenabled <> 'O'))
          AND NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid = c.oid
                          AND (NOT convalidated OR condeferrable))
          AND NOT EXISTS (SELECT FROM pg_attrdef WHERE adrelid = c.oid
                          AND pg_get_expr(adbin, adrelid) <> 'clock_timestamp()')
          AND (c.relname <> 'cvm_fi_cda_bancos' OR EXISTS (
              SELECT FROM pg_index i
              WHERE i.indrelid = c.oid AND i.indexrelid = to_regclass('public.idx_bancos_holder')
                AND i.indnkeyatts = 3 AND pg_get_indexdef(i.indexrelid, 1, false) = 'cnpj'
                AND pg_get_indexdef(i.indexrelid, 2, false) = 'period'
                AND pg_get_indexdef(i.indexrelid, 3, false) = 'release_id'
          ))
          AND NOT EXISTS (SELECT FROM pg_index WHERE indrelid = c.oid
                          AND (NOT indisvalid OR NOT indisready OR indexprs IS NOT NULL
                               OR indpred IS NOT NULL))
          AND NOT EXISTS (
              SELECT FROM pg_roles r
              WHERE r.rolname IN ('anon','authenticated','api_gateway','silo_api')
                AND (has_any_column_privilege(r.oid, c.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
                     OR has_table_privilege(r.oid, c.oid, 'DELETE,TRUNCATE,TRIGGER'))
          )
    """, (tables,))
    actual = {table: set() for table in tables}
    for table, name, definition in cur.fetchall():
        actual[table].add((name, definition))
    for table, keys in _KEYS.items():
        if actual[table] != keys:
            raise ValueError(f"BLC_5 storage preflight failed for {table} (116/117, RLS or grants)")
    if load:
        for table, keys in _DAILY_KEYS.items():
            if not keys <= actual[table]:
                raise ValueError(f"FI daily preflight failed for {table} (125, RLS or grants)")


def preflight(cur, *, load: bool = True) -> None:
    """Reject a stale, modified or incorrectly granted analytical reader."""
    _check_storage(cur, load)
    cur.execute("""
        SELECT 1 FROM pg_class c WHERE c.oid = 'public.cvm_ingest_log'::regclass
          AND c.relkind = 'r' AND NOT c.relhasrules AND NOT c.relhassubclass
          AND NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid = c.oid AND NOT tgisinternal)
    """)
    if not cur.fetchone():
        raise ValueError("BLC_5 audit preflight failed")
    sql = Path(__file__).with_name("analytical").joinpath("31_api_portfolio.sql").read_text("utf-8")
    reader = sql.partition("CREATE OR REPLACE FUNCTION api.portfolio_lookthrough(")[2]
    body = reader.partition("AS $fn$")[2].partition("$fn$;")[0]
    cur.execute("""
        SELECT p.prosrc FROM pg_proc p
        WHERE p.oid = to_regprocedure('api.portfolio_lookthrough(text[],date,integer)')
          AND p.prosecdef AND p.provolatile = 's' AND p.proconfig = ARRAY['search_path=""','statement_timeout=8s']
          AND NOT EXISTS (
              SELECT FROM pg_class c JOIN pg_roles owner_role ON owner_role.oid = p.proowner
              WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY(%s)
                AND (NOT has_table_privilege(p.proowner, c.oid, 'SELECT')
                     OR NOT (owner_role.rolsuper OR owner_role.rolbypassrls OR c.relowner = p.proowner))
          )
          AND p.prolang = (SELECT oid FROM pg_language WHERE lanname = 'plpgsql')
          AND (SELECT count(*) FROM pg_roles r
               WHERE r.rolname IN ('anon','authenticated','api_gateway','silo_api')
                 AND has_function_privilege(r.oid, p.oid, 'EXECUTE') = (r.rolname IN ('api_gateway','silo_api'))
                 AND has_schema_privilege(r.oid, p.pronamespace, 'USAGE') = (r.rolname IN ('api_gateway','silo_api'))
              ) = 4
          AND NOT EXISTS (
              SELECT FROM aclexplode(p.proacl) a
              WHERE a.grantee <> p.proowner AND (a.is_grantable OR a.grantee NOT IN
                  (SELECT oid FROM pg_roles WHERE rolname IN ('api_gateway','silo_api')))
          )
    """, (list(_KEYS),))
    if _WITHDRAWAL not in body or cur.fetchone() != (body,):
        raise ValueError("BLC_5 reader preflight failed (withdrawal-aware look-through or grants)")


def lock_nav_inputs(cur) -> None:
    """Hold the August denominator inputs from final reconciliation to commit."""
    # An AccessShareLock on the matview does not block REFRESH CONCURRENTLY.
    # Freeze the FI branch's actual inputs, including direct partition writes.
    # Lock the projection before the receipt, matching the daily publisher.
    cur.execute("""
        LOCK TABLE ONLY public.cvm_fi_diario IN ACCESS SHARE MODE NOWAIT;
        LOCK TABLE public.cvm_fi_diario_2026, public.cvm_fi_diario_revision,
                   public.cvm_etf_registry IN SHARE MODE NOWAIT
    """)
    cur.execute("""
        SELECT 1 FROM pg_inherits h JOIN pg_class c ON c.oid = h.inhrelid
        WHERE h.inhparent = 'public.cvm_fi_diario'::regclass
          AND pg_get_partkeydef(h.inhparent) = 'RANGE (dt_comptc)'
          AND h.inhrelid = 'public.cvm_fi_diario_2026'::regclass
          AND NOT h.inhdetachpending AND c.relkind = 'r' AND c.relispartition
          AND pg_get_expr(c.relpartbound, c.oid) =
              format('FOR VALUES FROM (%L) TO (%L)', DATE '2026-01-01', DATE '2027-01-01')
    """)
    if not cur.fetchone():
        raise ValueError("August NAV preflight failed (daily partition)")
    # LOCK TABLE rejects materialized views. WITH NO DATA stops at the
    # analyzed query, acquiring the relation's ROW SHARE lock without
    # executing a row lock on the matview. Verify that behavior explicitly.
    # An ExclusiveLock refresh (even on an older snapshot) must now wait
    # for this transaction to end. The empty temp relation drops on commit.
    cur.execute("""
        CREATE TEMP TABLE blc5_nav_lock ON COMMIT DROP AS
        SELECT cnpj FROM public.fact_fund_monthly FOR SHARE WITH NO DATA
    """)
    _require_monthly_lock(cur)


def _require_monthly_lock(cur) -> None:
    cur.execute("""
        SELECT 1 FROM pg_locks
        WHERE pid = pg_backend_pid() AND locktype = 'relation' AND granted
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND relation = 'public.fact_fund_monthly'::regclass AND mode = 'RowShareLock'
    """)
    if not cur.fetchone():
        raise ValueError("August NAV preflight failed (monthly refresh lock unavailable)")


def check_nav_source(cur, period: date, revision_id: int, receipt: tuple) -> tuple[int, str]:
    """Load only. The caller holds the daily writer's month lock through commit."""
    cur.execute("""
        SELECT id, archive_sha256, member_name, member_sha256, parser_version,
               source_rows, current_rows, fund_count, observed_at <= statement_timestamp()
        FROM public.cvm_fi_diario_revision
        WHERE period = %s ORDER BY id DESC LIMIT 1
    """, (period,))
    if cur.fetchone() != (revision_id, *receipt, True):
        raise ValueError("August NAV preflight failed (missing or stale daily revision)")

    # Reading the matview retains AccessShareLock through the transaction,
    # preventing 04's DROP/swap. A concurrent refresh can take ExclusiveLock
    # alongside that read lock, so reject one in flight at each check.
    cur.execute("""SELECT cnpj, vl_patrim_liq FROM public.fact_fund_monthly
                   WHERE entity_type = 'fi' AND period = %s LIMIT 0""", (period,))
    # On PostgreSQL 16 a completed concurrent refresh replaces the pg_class
    # tuple even if the physical relation and all its rows stayed the same.
    cur.execute("""
        SELECT f.oid, f.xmin::text FROM pg_class f
        JOIN pg_proc reader ON reader.oid = to_regprocedure('api.portfolio_lookthrough(text[],date,integer)')
        JOIN pg_index i ON i.indrelid = f.oid AND i.indexrelid = to_regclass('public.ix_fact_fund_monthly_pk')
        WHERE f.oid = 'public.fact_fund_monthly'::regclass
          AND f.relkind = 'm' AND f.relpersistence = 'p' AND f.relispopulated
          AND has_table_privilege(reader.proowner, f.oid, 'SELECT')
          AND i.indisunique AND i.indisvalid AND i.indisready AND i.indpred IS NULL
          AND i.indnkeyatts = 3 AND pg_get_indexdef(i.indexrelid, 1, false) = 'cnpj'
          AND pg_get_indexdef(i.indexrelid, 2, false) = 'period'
          AND pg_get_indexdef(i.indexrelid, 3, false) = 'entity_type'
          AND NOT EXISTS (
              SELECT FROM pg_locks l
              WHERE l.locktype = 'relation' AND l.relation = f.oid
                AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())
                AND l.pid IS DISTINCT FROM pg_backend_pid()
                AND l.mode IN ('ExclusiveLock', 'AccessExclusiveLock')
          )
    """)
    version = cur.fetchone()
    if not version:
        raise ValueError("August NAV preflight failed (monthly facts, reader or refresh)")
    return version

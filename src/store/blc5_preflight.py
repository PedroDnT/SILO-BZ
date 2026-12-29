"""Verify the already deployed August pilot contract. Never provision it here."""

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


def _check_storage(cur) -> None:
    """Run inside the writer transaction, before staging or inserting anything."""
    cur.execute("SET LOCAL search_path = pg_catalog, pg_temp")
    _check_value_columns(cur)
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
    """, (list(_KEYS),))
    actual = {table: set() for table in _KEYS}
    for table, name, definition in cur.fetchall():
        actual[table].add((name, definition))
    for table, keys in _KEYS.items():
        if actual[table] != keys:
            raise ValueError(f"BLC_5 storage preflight failed for {table} (116/117, RLS or grants)")


def preflight(cur) -> None:
    """Reject a stale, modified or incorrectly granted analytical reader."""
    _check_storage(cur)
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

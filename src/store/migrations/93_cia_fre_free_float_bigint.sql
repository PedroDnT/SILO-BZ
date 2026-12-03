-- 93 — cia_fre_free_float.n_acionistas_pj: INT -> BIGINT (#1292)
--
-- WHY — the 2010 FRE distribuição do capital holds three rows whose
-- Quantidade_Acionistas_PJ is above the INT ceiling (2,147,483,647), so the
-- whole 2010 slice failed with "integer out of range" and the table started in
-- 2011. Read offline from fre_cia_aberta_2010.zip on 2026-12-03, every one at
-- Data_Referencia 2010-01-01:
--   02.302.100/0001-06  Versao 3   39,091,735,037
--   60.444.437/0001-46  Versao 3  203,934,060,011
--   61.084.984/0001-20  Versao 2    2,797,304,441
-- They look like share counts typed into the shareholder field, but they are
-- what the company filed, so they are stored as filed: never clamped, dropped
-- or changed. BIGINT holds the largest with room to spare. Only this column
-- overflowed; n_acionistas_pf and n_acionistas_inst stay INT.
--
-- COST — unlike migration 89, INT -> BIGINT is not binary coercible, so
-- PostgreSQL rewrites the table and its indexes. The table holds one row per
-- company per FRE version (651 in the 2010 file), so the rewrite is short,
-- but it takes an ACCESS EXCLUSIVE lock: apply it away from the daily run and
-- any CIA backfill.
--
-- READER — api.free_float (41_api_share_counts.sql) returns this column as
-- holders_corporate. A plpgsql RETURN QUERY with a BIGINT column under an INT
-- declaration errors on every call, and the daily run applies migrations
-- BEFORE the analytical layer, so widening first would break the endpoint
-- until the analytical apply. So the widening WAITS: it runs only when
-- api.free_float is absent (a fresh database) or already declares
-- holders_corporate BIGINT. The v95 function selects n_acionistas_pj::bigint,
-- so it works on the INT column too. Order on a live database:
--   1. schema apply: this migration sees the INT-returning function, skips
--      (NOTICE) and changes nothing;
--   2. analytical apply: api.free_float now returns BIGINT;
--   3. the next schema apply (the next daily run, or a backfill's
--      apply-schema job): this migration widens the column.
-- The endpoint never sees a mismatch. Re-run the 2010 slice after step 3.
--
-- Guarded: a replay finds the column already BIGINT and does nothing.

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name   = 'cia_fre_free_float'
          AND column_name  = 'n_acionistas_pj'
          AND data_type    = 'integer'
    ) THEN
        RETURN;  -- already widened (or no table): nothing to do
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        CROSS JOIN LATERAL unnest(p.proargnames, p.proallargtypes) AS a(arg_name, arg_type)
        WHERE n.nspname = 'api'
          AND p.proname = 'free_float'
          AND a.arg_name = 'holders_corporate'
          AND a.arg_type <> 'bigint'::regtype
    ) THEN
        RAISE NOTICE 'migration 93: api.free_float still returns holders_corporate as INT; apply the analytical layer, then re-apply the schema to widen cia_fre_free_float.n_acionistas_pj';
        RETURN;
    END IF;

    ALTER TABLE public.cia_fre_free_float ALTER COLUMN n_acionistas_pj TYPE bigint;
END $$;

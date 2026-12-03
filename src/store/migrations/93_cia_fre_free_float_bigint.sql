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
-- holders_corporate. Its RETURNS TABLE moves to BIGINT in the same change; a
-- plpgsql RETURN QUERY with a BIGINT column under an INT declaration errors on
-- every call, so re-apply the analytical layer right after this migration.
--
-- Guarded: a replay finds the column already BIGINT and does nothing.

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name   = 'cia_fre_free_float'
          AND column_name  = 'n_acionistas_pj'
          AND data_type    = 'integer'
    ) THEN
        ALTER TABLE public.cia_fre_free_float ALTER COLUMN n_acionistas_pj TYPE bigint;
    END IF;
END $$;

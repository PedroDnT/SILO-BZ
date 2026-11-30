-- 89 — cia_account.vl_conta: NUMERIC(28,2) -> unconstrained NUMERIC (#1223)
--
-- WHY — two decimals hold amounts in thousands of reais, but not earnings per
-- share, which the filings publish with up to 5 decimals. Measured on the 2025
-- annual filings with scale MIL: of 3,858 non-zero per-share rows, 2,738 need
-- more than 2 decimals and 1,374 need 5. Unconstrained numeric stores every
-- digit the source publishes, so no later filing can be rounded again. This
-- migration changes no stored value and no ingest code; #1115 does that after.
--
-- WHY IT IS CHEAP — dropping the typmod of a numeric column is binary
-- coercible: every stored value already fits, so PostgreSQL rewrites no heap
-- and rebuilds no index (no index covers vl_conta). Verified on a local copy
-- on PostgreSQL 16.15 (production runs 17.6, which was not available here),
-- built from migrations 04/05/29, 18 partitions, 200,000 rows (PR for #1223):
-- every partition's and index's pg_relation_filenode() was unchanged and every
-- vl_conta::text was identical after. A change of SCALE, e.g. numeric(28,5),
-- would rewrite all of it — the same check showed a new filenode — so do not
-- "tidy" this into a constrained type. No view, policy or BEGIN ATOMIC body
-- depends on the column (the api.* readers are string bodies), so the ALTER
-- does not fail on an existing analytical layer.
--
-- OPERATOR NOTE — the ALTER still takes an ACCESS EXCLUSIVE lock on the parent
-- and every partition for a moment, and it waits behind any open reader. Apply
-- it away from the daily run and any CIA backfill.
--
-- Guarded: a replay finds no typmod on the parent and does nothing.

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name   = 'cia_account'
          AND column_name  = 'vl_conta'
          AND data_type    = 'numeric'
          AND (numeric_precision IS NOT NULL OR numeric_scale IS NOT NULL)
    ) THEN
        ALTER TABLE public.cia_account ALTER COLUMN vl_conta TYPE numeric;
    END IF;
END $$;

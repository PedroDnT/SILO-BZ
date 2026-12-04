-- Migration 94: Point-in-time revision history for rolling CVM FIDC files.
-- Strictly additive, psql-clean, idempotent. Does not alter or mutate existing
-- cvm_fidc_* landing tables.
--
-- Why: CVM's monthly FIDC CSVs carry no `versao` column, so re-ingesting a
-- month during the rolling lookback window overwrites cvm_fidc_* in place.
-- This table records each distinct canonical payload hash observed for a
-- (source_table, cnpj, period, natural_key_extra) tuple along with its
-- first_ingested_at / last_ingested_at timestamps, preserving pre-restatement
-- snapshots and enabling exact restatement delta queries.

BEGIN;

CREATE TABLE IF NOT EXISTS public.cvm_fidc_pit_revision (
    id                 BIGSERIAL    PRIMARY KEY,
    source_table       TEXT         NOT NULL,
    cnpj               TEXT         NOT NULL CHECK (cnpj ~ '^\d{14}$'),
    period             DATE         NOT NULL,
    natural_key_extra  TEXT         NOT NULL DEFAULT '',
    payload_sha256     TEXT         NOT NULL CHECK (char_length(payload_sha256) = 64),
    vl_patrim_liq      NUMERIC(20,6),
    vl_total           NUMERIC(20,6),
    vl_inadimpl        NUMERIC(20,6),
    payload            JSONB        NOT NULL,
    first_ingested_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_ingested_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fidc_pit_revision
        UNIQUE (source_table, cnpj, period, natural_key_extra, payload_sha256)
);

CREATE INDEX IF NOT EXISTS idx_fidc_pit_revision_lookup
    ON public.cvm_fidc_pit_revision (source_table, cnpj, period DESC, first_ingested_at DESC);

CREATE INDEX IF NOT EXISTS idx_fidc_pit_revision_ingested
    ON public.cvm_fidc_pit_revision (first_ingested_at DESC);

COMMENT ON TABLE public.cvm_fidc_pit_revision IS
    'Append-only point-in-time revision history for rolling CVM FIDC monthly CSV ingests. One row per distinct canonical payload_sha256 observed for (source_table, cnpj, period, natural_key_extra). Re-ingesting an unchanged file updates only last_ingested_at and preserves first_ingested_at; a CVM restatement inserts a new row with the new payload_sha256. Internal landing table, no client grant.';

ALTER TABLE public.cvm_fidc_pit_revision ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.cvm_fidc_pit_revision FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.cvm_fidc_pit_revision FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;

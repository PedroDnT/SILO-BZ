-- 91_bacen_sgs_soft_versioning.sql
-- Add in-table soft-versioning to bacen_sgs so revised macro series
-- preserve history without churn on unchanged rows.

ALTER TABLE bacen_sgs
    ADD COLUMN IF NOT EXISTS ativo BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS loaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

ALTER TABLE bacen_sgs
    DROP CONSTRAINT IF EXISTS uq_bacen_sgs;

CREATE UNIQUE INDEX IF NOT EXISTS uq_bacen_sgs_active
    ON bacen_sgs (series_code, reference_date)
    WHERE ativo = TRUE;

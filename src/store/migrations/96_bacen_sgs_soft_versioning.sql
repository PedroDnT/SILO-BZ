-- Keep one active observation per key and preserve superseded values.
BEGIN;

ALTER TABLE bacen_sgs
    ADD COLUMN IF NOT EXISTS ativo BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS loaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

CREATE UNIQUE INDEX IF NOT EXISTS uq_bacen_sgs_active
    ON bacen_sgs (series_code, reference_date)
    WHERE ativo;

ALTER TABLE bacen_sgs
    DROP CONSTRAINT IF EXISTS uq_bacen_sgs;

COMMIT;

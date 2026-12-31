-- FI daily ZIP editions. The existing partitioned table remains the current
-- projection. A receipt records one observation, never a publication date.
CREATE TABLE IF NOT EXISTS public.cvm_fi_diario_revision (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    period DATE NOT NULL CHECK (extract(day FROM period) = 1 AND period >= DATE '2021-01-01'),
    previous_id BIGINT,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    source_url TEXT NOT NULL,
    source_last_modified TIMESTAMPTZ,
    -- A byte-identical reissue may advance only this HTTP watermark.
    validated_through TIMESTAMPTZ,
    projection_sha256 TEXT NOT NULL CHECK (projection_sha256 ~ '^[0-9a-f]{64}$'),
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    member_name TEXT NOT NULL,
    member_sha256 TEXT NOT NULL CHECK (member_sha256 ~ '^[0-9a-f]{64}$'),
    parser_version INTEGER NOT NULL CHECK (parser_version > 0),
    source_rows INTEGER NOT NULL CHECK (source_rows > 0),
    current_rows INTEGER NOT NULL CHECK (current_rows BETWEEN 1 AND source_rows),
    fund_count INTEGER NOT NULL CHECK (fund_count BETWEEN 1 AND current_rows),
    removed_rows INTEGER NOT NULL CHECK (removed_rows >= 0),
    CONSTRAINT uq_diario_revision_period UNIQUE (id, period),
    CONSTRAINT uq_diario_revision_time UNIQUE (period, observed_at),
    CONSTRAINT uq_diario_successor UNIQUE NULLS NOT DISTINCT (period, previous_id),
    CONSTRAINT fk_diario_previous FOREIGN KEY (previous_id, period)
        REFERENCES public.cvm_fi_diario_revision (id, period),
    CONSTRAINT ck_diario_forward CHECK (previous_id < id),
    CONSTRAINT ck_diario_observed CHECK (source_last_modified <= observed_at),
    CONSTRAINT ck_diario_validator CHECK (source_last_modified IS NULL OR
        (validated_through IS NOT NULL AND validated_through >= source_last_modified))
);

-- Save the *entire* previous row (including id, fetched_at, raw and exact
-- NUMERIC fields) for changes and retirements only. Legacy rows are preserved
-- on first adoption, without claiming to know their original archive.
CREATE TABLE IF NOT EXISTS public.cvm_fi_diario_history (
    revision_id BIGINT NOT NULL,
    period DATE NOT NULL,
    cnpj TEXT NOT NULL,
    dt_comptc DATE NOT NULL CHECK (date_trunc('month', dt_comptc::timestamp)::date = period),
    id_subclasse TEXT NOT NULL,
    removed BOOLEAN NOT NULL,
    prior JSONB NOT NULL CHECK (jsonb_typeof(prior) = 'object'),
    CONSTRAINT fk_diario_history_revision FOREIGN KEY (revision_id, period)
        REFERENCES public.cvm_fi_diario_revision (id, period),
    CONSTRAINT uq_diario_history UNIQUE (cnpj, dt_comptc, id_subclasse, revision_id)
);

CREATE INDEX IF NOT EXISTS idx_diario_history_revision ON public.cvm_fi_diario_history (revision_id);

ALTER TABLE public.cvm_fi_diario_revision ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cvm_fi_diario_history ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.cvm_fi_diario_revision, public.cvm_fi_diario_history FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.cvm_fi_diario_revision, public.cvm_fi_diario_history FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

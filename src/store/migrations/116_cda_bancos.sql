-- #1523. An accepted release owns the entire BLC_5 month. Never overwrite
-- earlier releases, including the first A when A -> B -> A.
CREATE TABLE IF NOT EXISTS public.cvm_fi_cda_bancos_release (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    period DATE NOT NULL CHECK (extract(day FROM period) = 1 AND period >= DATE '2023-01-01'),
    first_observed_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ, -- NULL unless independently verified
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    member_sha256 TEXT NOT NULL CHECK (member_sha256 ~ '^[0-9a-f]{64}$'),
    member_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    parser_version INTEGER NOT NULL,
    source_rows INTEGER NOT NULL CHECK (source_rows > 0),
    fund_count INTEGER NOT NULL CHECK (fund_count > 0),
    reported_brl NUMERIC,
    unresolved_rows INTEGER NOT NULL CHECK (unresolved_rows BETWEEN 0 AND source_rows),
    CONSTRAINT uq_bancos_observation UNIQUE (period, first_observed_at),
    CONSTRAINT uq_bancos_release_period UNIQUE (id, period)
);

CREATE TABLE IF NOT EXISTS public.cvm_fi_cda_bancos (
    release_id BIGINT NOT NULL,
    period DATE NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    cnpj TEXT NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    fund_as_filed TEXT NOT NULL,
    tp_fundo TEXT,
    dt_comptc DATE NOT NULL CHECK (date_trunc('month', dt_comptc::timestamp)::date = period),
    dt_confid_aplic DATE,
    cnpj_emissor TEXT CHECK (cnpj_emissor ~ '^[0-9]{14}$'),
    issuer_as_filed TEXT,
    emissor TEXT,
    tp_aplic TEXT, tp_ativo TEXT, tp_negoc TEXT, cd_ativo TEXT, cd_isin TEXT,
    vl_merc_pos_final NUMERIC, dt_venc DATE,
    titulo_posfx TEXT, cd_indexador_posfx TEXT, ds_indexador_posfx TEXT,
    pr_indexador_posfx NUMERIC, pr_cupom_posfx NUMERIC, pr_taxa_prefx NUMERIC,
    risco_emissor TEXT, ag_risco TEXT, dt_risco DATE, grau_risco TEXT,
    raw JSONB NOT NULL,
    CONSTRAINT fk_bancos_release FOREIGN KEY (release_id, period)
        REFERENCES public.cvm_fi_cda_bancos_release (id, period),
    CONSTRAINT uq_bancos_occurrence UNIQUE (release_id, source_record)
);
CREATE INDEX IF NOT EXISTS idx_bancos_holder ON public.cvm_fi_cda_bancos (cnpj, period, release_id);
ALTER TABLE public.cvm_fi_cda_bancos_release ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cvm_fi_cda_bancos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.cvm_fi_cda_bancos, public.cvm_fi_cda_bancos_release FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.cvm_fi_cda_bancos, public.cvm_fi_cda_bancos_release FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- #1525. Tenant sectors and contract descriptions of finished rental
-- properties, from the FII quarterly reports. A release is one observation of
-- both archive members. A filing row is written only when the filing changed,
-- so A -> B -> A keeps three states and an unchanged replay adds nothing.
-- Nothing here is ever updated or deleted. No row is loaded by any schedule.
CREATE TABLE IF NOT EXISTS public.cvm_fii_locacao_release (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    archive_year INTEGER NOT NULL CHECK (archive_year >= 2019),
    first_observed_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ, -- NULL unless independently verified
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    source_url TEXT NOT NULL,
    parser_version INTEGER NOT NULL,
    filings INTEGER NOT NULL CHECK (filings > 0),
    CONSTRAINT uq_fii_locacao_observation UNIQUE (archive_year, first_observed_at)
);

CREATE TABLE IF NOT EXISTS public.cvm_fii_locacao_member (
    release_id BIGINT NOT NULL REFERENCES public.cvm_fii_locacao_release (id),
    kind TEXT NOT NULL CHECK (kind IN ('inquilino', 'contrato')),
    member_name TEXT NOT NULL,
    member_sha256 TEXT NOT NULL CHECK (member_sha256 ~ '^[0-9a-f]{64}$'),
    member_bytes BIGINT NOT NULL CHECK (member_bytes > 0),
    source_rows INTEGER NOT NULL CHECK (source_rows > 0),
    accepted_rows INTEGER NOT NULL CHECK (accepted_rows >= 0),
    rejected_rows INTEGER NOT NULL CHECK (rejected_rows >= 0),
    CONSTRAINT uq_fii_locacao_member UNIQUE (release_id, kind),
    CONSTRAINT ck_fii_locacao_member_rows CHECK (source_rows = accepted_rows + rejected_rows)
);

CREATE TABLE IF NOT EXISTS public.cvm_fii_locacao_filing (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    release_id BIGINT NOT NULL REFERENCES public.cvm_fii_locacao_release (id),
    cnpj TEXT NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    data_referencia DATE NOT NULL,
    versao INTEGER NOT NULL CHECK (versao >= 1),
    tenant_rows INTEGER NOT NULL CHECK (tenant_rows >= 0),
    contract_rows INTEGER NOT NULL CHECK (contract_rows >= 0),
    content_sha256 TEXT NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT uq_fii_locacao_filing UNIQUE (release_id, cnpj, data_referencia),
    CONSTRAINT uq_fii_locacao_filing_version UNIQUE (id, cnpj, data_referencia, versao)
);
CREATE INDEX IF NOT EXISTS idx_fii_locacao_filing_fund
    ON public.cvm_fii_locacao_filing (cnpj, data_referencia, release_id);

CREATE TABLE IF NOT EXISTS public.cvm_fii_inquilino_setor (
    filing_id BIGINT NOT NULL,
    cnpj TEXT NOT NULL,
    data_referencia DATE NOT NULL,
    versao INTEGER NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    nome_imovel TEXT,
    setor_atuacao TEXT,
    pr_receita_imovel NUMERIC,
    pr_receitas_fii NUMERIC,
    CONSTRAINT fk_fii_inquilino_filing FOREIGN KEY (filing_id, cnpj, data_referencia, versao)
        REFERENCES public.cvm_fii_locacao_filing (id, cnpj, data_referencia, versao),
    CONSTRAINT uq_fii_inquilino_occurrence UNIQUE (filing_id, source_record)
);

CREATE TABLE IF NOT EXISTS public.cvm_fii_contrato_locacao (
    filing_id BIGINT NOT NULL,
    cnpj TEXT NOT NULL,
    data_referencia DATE NOT NULL,
    versao INTEGER NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    nome_endereco_imovel TEXT,
    caracteristicas_contratuais TEXT,
    CONSTRAINT fk_fii_contrato_filing FOREIGN KEY (filing_id, cnpj, data_referencia, versao)
        REFERENCES public.cvm_fii_locacao_filing (id, cnpj, data_referencia, versao),
    CONSTRAINT uq_fii_contrato_occurrence UNIQUE (filing_id, source_record)
);

-- Rows held back, by reason. No source text, so no malformed identifier is kept.
CREATE TABLE IF NOT EXISTS public.cvm_fii_locacao_reject (
    release_id BIGINT NOT NULL,
    kind TEXT NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    reason TEXT NOT NULL,
    cnpj TEXT NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    data_referencia DATE NOT NULL,
    CONSTRAINT fk_fii_locacao_reject_member FOREIGN KEY (release_id, kind)
        REFERENCES public.cvm_fii_locacao_member (release_id, kind),
    CONSTRAINT uq_fii_locacao_reject UNIQUE (release_id, kind, source_record)
);

COMMENT ON TABLE public.cvm_fii_inquilino_setor IS
    'FII quarterly report, tenant sectors per finished rental property, as filed. One row per source line of a filing version, identical lines included. Percentages are fractions as filed: the source dictionary gives no description. A sector is not a tenant. Internal, no client grant.';
COMMENT ON TABLE public.cvm_fii_contrato_locacao IS
    'FII quarterly report, contract characteristics per finished rental property, as filed. Free text only: the source publishes no term, area, amount or weight. One row is one description, not one lease. Internal, no client grant.';

DO $grants$
DECLARE
    tbl TEXT;
    role_name TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'cvm_fii_locacao_release', 'cvm_fii_locacao_member', 'cvm_fii_locacao_filing',
        'cvm_fii_inquilino_setor', 'cvm_fii_contrato_locacao', 'cvm_fii_locacao_reject'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC', tbl);
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api', 'api_gateway'] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
                EXECUTE format('REVOKE ALL ON public.%I FROM %I', tbl, role_name);
            END IF;
        END LOOP;
    END LOOP;
END
$grants$;

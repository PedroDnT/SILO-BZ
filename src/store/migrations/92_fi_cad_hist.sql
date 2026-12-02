-- Migration 92: legacy FI registry history from cad_fi_hist.zip (#1287).
-- The same DDL is in schema.sql. Append-only: a change is a new migration.

BEGIN;

-- Legacy FI registry history (cad_fi_hist.zip, #1287): one row per published
-- attribute value with its validity dates, so a past month reads the class,
-- declared benchmark (rentab), fees and status as they were then. Values are the
-- published text; fee parsing happens in the reader. dt_fim is NULL while a value
-- is open, and the fee members publish no end date at all. A fund can carry two
-- rows that differ only in dt_fim, so dt_fim is part of the key, and
-- NULLS NOT DISTINCT keeps an open row unique. detail holds the second column of
-- a member (gestor CPF or CNPJ, INF_TAXA_ADM, DS_TAXA_PERFM), so it is text.
CREATE TABLE IF NOT EXISTS cvm_fi_cad_hist (
    id          BIGSERIAL    PRIMARY KEY,
    cnpj        TEXT         NOT NULL CHECK (cnpj ~ '^\d{14}$'),
    dt_reg      DATE,
    attribute   TEXT         NOT NULL CHECK (attribute IN (
                    'classe', 'sit', 'fic', 'exclusivo', 'condom', 'rentab',
                    'publico_alvo', 'denom_social', 'gestor', 'taxa_adm', 'taxa_perfm')),
    value       TEXT,
    detail      TEXT,
    dt_ini      DATE         NOT NULL,
    dt_fim      DATE,
    raw         JSONB,
    fetched_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_cad_hist UNIQUE NULLS NOT DISTINCT
        (cnpj, dt_reg, attribute, dt_ini, value, detail, dt_fim)
);
CREATE INDEX IF NOT EXISTS idx_fi_cad_hist_attr_cnpj ON cvm_fi_cad_hist (attribute, cnpj, dt_ini);
COMMENT ON TABLE cvm_fi_cad_hist IS
    'CVM legacy FI registry history (cad_fi_hist.zip): attribute values with validity dates, as published. Internal landing table, no client grant.';
ALTER TABLE cvm_fi_cad_hist ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fi_cad_hist FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fi_cad_hist FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;

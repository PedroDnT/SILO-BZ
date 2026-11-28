-- Migration 88: debenture rate and indexer read from FRE free text (#1212).
-- The same DDL is in schema.sql. Append-only: a change is a new migration.

BEGIN;

-- One row per span a language model proposed and the fixed gates of
-- src/parsers/fre_debt_terms.py accepted. The source is the raw row
-- (id_documento, row_hash) of cvm_fre_outro_valor_mobiliario; span_text is the
-- source slice [char_start, char_end) of caracteristicas_divida, never the
-- model's copy. These are model readings of company text, not CVM fields.
CREATE TABLE IF NOT EXISTS cvm_fre_debt_terms_extracted (
    cnpj_cia          TEXT         NOT NULL CHECK (cnpj_cia ~ '^\d{14}$'),
    data_refer        DATE         NOT NULL,
    versao            INT          NOT NULL,
    id_documento      TEXT         NOT NULL,
    row_hash          TEXT         NOT NULL,
    prompt_version    TEXT         NOT NULL,
    extraction_class  TEXT         NOT NULL CHECK (extraction_class IN ('indexador', 'taxa')),
    char_start        INT          NOT NULL CHECK (char_start >= 0),
    char_end          INT          NOT NULL CHECK (char_end > char_start),
    span_text         TEXT         NOT NULL,
    serie             TEXT,
    indexer           TEXT         CHECK (indexer IN ('IPCA', 'DI', 'IGP-M', 'SELIC', 'PRE', 'USD')),
    rate_kind         TEXT         CHECK (rate_kind IN ('spread', 'percent_of_index', 'fixed')),
    rate_value        NUMERIC,
    rate_unit         TEXT         CHECK (rate_unit IN ('a.a.', 'a.m.')),
    conflict          BOOLEAN      NOT NULL DEFAULT FALSE,
    model_id          TEXT         NOT NULL,
    extracted_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_debt_terms_extracted
        UNIQUE (id_documento, row_hash, prompt_version, extraction_class, char_start, char_end)
);

CREATE INDEX IF NOT EXISTS idx_cvm_fre_debt_terms_cnpj
    ON cvm_fre_debt_terms_extracted (cnpj_cia, data_refer DESC, versao DESC);

COMMENT ON TABLE cvm_fre_debt_terms_extracted IS
    'Debenture rate and indexer READ BY A LANGUAGE MODEL from cvm_fre_outro_valor_mobiliario.caracteristicas_divida (#1212), one row per accepted span. Gates (src/parsers/fre_debt_terms.py): grounded span, rate value printed in its span, indexer named in its span, caps/swaps/penalties dropped, two indexers in one series set conflict. rate_kind is the model''s label and is not checked against the text. Null stays null: no row means the text stated nothing the gates accepted. Internal, no client grant.';

-- One row per source row read, also when nothing was accepted, so a rerun skips it.
CREATE TABLE IF NOT EXISTS cvm_fre_debt_terms_run (
    cnpj_cia        TEXT         NOT NULL CHECK (cnpj_cia ~ '^\d{14}$'),
    data_refer      DATE         NOT NULL,
    versao          INT          NOT NULL,
    id_documento    TEXT         NOT NULL,
    row_hash        TEXT         NOT NULL,
    prompt_version  TEXT         NOT NULL,
    model_id        TEXT         NOT NULL,
    proposed        INT          NOT NULL,
    accepted        INT          NOT NULL,
    dropped         JSONB        NOT NULL DEFAULT '{}'::jsonb,
    extracted_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_debt_terms_run UNIQUE (id_documento, row_hash, prompt_version)
);

COMMENT ON TABLE cvm_fre_debt_terms_run IS
    'Which FRE debt rows the rate/indexer extractor read (#1212), with model, prompt version and counts of proposed, accepted and dropped (by reason) spans. Internal, no client grant.';

ALTER TABLE cvm_fre_debt_terms_extracted ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_debt_terms_run ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_debt_terms_extracted FROM PUBLIC;
REVOKE ALL ON cvm_fre_debt_terms_run FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fre_debt_terms_extracted FROM %I', role_name);
            EXECUTE format('REVOKE ALL ON cvm_fre_debt_terms_run FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;

-- Migration 91: debenture rate and indexer read from IPE escritura PDFs (#1228).
-- The same DDL is in schema.sql. Append-only: a change is a new migration.

BEGIN;

-- One row per span a language model proposed in the remuneração / atualização
-- monetária clauses of a debenture escritura (or its amendment) filed on CVM's IPE,
-- and the gates of src/parsers/fre_debt_terms.py accepted. The source is the
-- cia_event filing (protocolo, versao); the text is the PDF's own text layer
-- (no OCR), and span_text is its slice [char_start, char_end), never the model's
-- copy. emissao is the issue number printed in cia_event.assunto, else null.
-- These are model readings of company text, not CVM fields.
CREATE TABLE IF NOT EXISTS cia_escritura_debt_terms_extracted (
    cd_cvm            TEXT         NOT NULL,
    cnpj_cia          TEXT         CHECK (cnpj_cia ~ '^\d{14}$'),
    protocolo         TEXT         NOT NULL,
    versao            INT          NOT NULL,
    emissao           INT          CHECK (emissao > 0),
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
    CONSTRAINT uq_cia_escritura_debt_terms_extracted
        UNIQUE (protocolo, versao, prompt_version, extraction_class, char_start, char_end)
);

CREATE INDEX IF NOT EXISTS idx_cia_escritura_debt_terms_cnpj
    ON cia_escritura_debt_terms_extracted (cnpj_cia, emissao);

COMMENT ON TABLE cia_escritura_debt_terms_extracted IS
    'Debenture rate and indexer READ BY A LANGUAGE MODEL from the text layer of escritura PDFs filed on IPE (cia_event, category Escrituras e aditamentos de debêntures; #1228), one row per accepted span, keyed on the IPE protocol. Same gates as cvm_fre_debt_terms_extracted (src/parsers/fre_debt_terms.py). char_start/char_end index the text pypdf extracted from the whole PDF (text_sha256 in cia_escritura_debt_terms_run). emissao is the number printed in cia_event.assunto, else null; no link to a series is synthesized. Internal, no client grant.';

-- One row per filing read, also when nothing was accepted or the PDF had no text,
-- so a rerun skips it.
CREATE TABLE IF NOT EXISTS cia_escritura_debt_terms_run (
    cd_cvm          TEXT         NOT NULL,
    cnpj_cia        TEXT         CHECK (cnpj_cia ~ '^\d{14}$'),
    protocolo       TEXT         NOT NULL,
    versao          INT          NOT NULL,
    emissao         INT          CHECK (emissao > 0),
    prompt_version  TEXT         NOT NULL,
    model_id        TEXT         NOT NULL,
    status          TEXT         NOT NULL CHECK (status IN ('read', 'no_text', 'no_clause', 'not_pdf')),
    pages           INT,
    text_chars      INT,
    text_sha256     TEXT,
    clause_chars    INT          NOT NULL DEFAULT 0,
    proposed        INT          NOT NULL DEFAULT 0,
    accepted        INT          NOT NULL DEFAULT 0,
    dropped         JSONB        NOT NULL DEFAULT '{}'::jsonb,
    extracted_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cia_escritura_debt_terms_run UNIQUE (protocolo, versao, prompt_version)
);

COMMENT ON TABLE cia_escritura_debt_terms_run IS
    'Which IPE escritura filings the rate/indexer extractor read (#1228): status read, no_text (PDF without a text layer, skipped, no OCR), no_clause (no remuneração / atualização monetária clause found, no model call) or not_pdf; with model, prompt version, page and character counts, the SHA-256 of the extracted text and counts of proposed, accepted and dropped (by reason) spans. Internal, no client grant.';

ALTER TABLE cia_escritura_debt_terms_extracted ENABLE ROW LEVEL SECURITY;
ALTER TABLE cia_escritura_debt_terms_run ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cia_escritura_debt_terms_extracted FROM PUBLIC;
REVOKE ALL ON cia_escritura_debt_terms_run FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cia_escritura_debt_terms_extracted FROM %I', role_name);
            EXECUTE format('REVOKE ALL ON cia_escritura_debt_terms_run FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;

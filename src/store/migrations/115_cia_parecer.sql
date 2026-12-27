-- ITR / DFP parecer (#1512, group C): the auditor's report and the directors'
-- and audit bodies' statements, member parecer of the yearly ITR and DFP ZIPs.
-- One row per published text item, as filed. No row id: ordinal is the row's
-- position within its document (cnpj_cia, doc_type, dt_refer, versao) in
-- source order. Landing table: RLS on, no client grant. Self-contained: it
-- references nothing another migration creates (115_* sorts before 11_*).
BEGIN;
CREATE TABLE IF NOT EXISTS cia_parecer (
    cnpj_cia         TEXT    NOT NULL CHECK (cnpj_cia ~ '^[0-9]{14}$'),
    doc_type         TEXT    NOT NULL CHECK (doc_type IN ('itr', 'dfp')),
    dt_refer         DATE    NOT NULL,
    versao           INT     NOT NULL CHECK (versao >= 1),
    ordinal          INT     NOT NULL CHECK (ordinal >= 1),
    denom_cia        TEXT,
    tp_relat         TEXT,
    tp_parecer_decl  TEXT,
    num_item         INT     CHECK (num_item >= 1),
    txt_parecer_decl TEXT,
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cia_parecer UNIQUE (cnpj_cia, doc_type, dt_refer, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cia_parecer_ref
    ON cia_parecer (doc_type, dt_refer);
COMMENT ON TABLE cia_parecer IS
    'CVM ITR / DFP parecer (<doc>_cia_aberta_parecer_<year>.csv, DFP 2010 on, ITR 2011 on): text of the auditor''s report and of the directors'' and audit bodies'' statements, one row per published item of at most 8,000 characters (a longer text continues in the next num_item). tp_relat is the auditor''s opinion type (TP_RELAT_AUD in the DFP, TP_RELAT_ESP in the ITR), blank on the other items. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

ALTER TABLE cia_parecer ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cia_parecer FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cia_parecer FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;
COMMIT;

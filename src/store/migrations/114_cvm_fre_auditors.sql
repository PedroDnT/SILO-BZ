-- CVM FRE filing index, auditors and signatories (#1473): three members of the
-- yearly FRE ZIP (CIA_ABERTA/DOC/FRE), as filed.
-- The index has one row per document version (cnpj_companhia, id_documento,
-- versao), every version; data_referencia is the date the form refers to and
-- data_recebimento the day CVM received the version (NULL: unknown). The two
-- other tables add a row key: id_auditor, and ordinal, the row's position.
-- Landing tables: RLS on, no client grant. Self-contained: it references
-- nothing another migration creates (114_* sorts before 11_*).
BEGIN;
CREATE TABLE IF NOT EXISTS cvm_fre_documento (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia  TEXT,
    cd_cvm              TEXT,
    categoria_documento TEXT,
    data_recebimento    DATE,
    link_documento      TEXT,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_documento UNIQUE (cnpj_companhia, id_documento, versao)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_documento_ref
    ON cvm_fre_documento (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_documento IS
    'CVM FRE filing index (fre_cia_aberta_<year>.csv, 2010 on): one row per document version, every version. data_referencia is the date the form refers to; data_recebimento is the day CVM received the version, the documented availability date, NULL when the source gives none (unknown, not available). The other cvm_fre_* tables hold only the versions that a read found in the archive, which keeps the newest one: for a past date, pick the version here and join it on (cnpj_companhia, id_documento, versao); no rows means unknown content, never the newest version. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_auditor (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia  TEXT,
    id_auditor                    BIGINT NOT NULL CHECK (id_auditor >= 1),
    auditor                       TEXT,
    cpf_auditor                   TEXT CHECK (cpf_auditor ~ '^[0-9]{11}$'),
    cnpj_auditor                  TEXT CHECK (cnpj_auditor ~ '^[0-9]{14}$'),
    codigo_cvm_auditor            TEXT,
    tipo_origem_auditor           TEXT,
    data_inicio_contratacao       DATE,
    data_fim_contratacao          DATE,
    data_inicio_prestacao_servico DATE,
    servico_contratado            TEXT,
    remuneracao_auditor           TEXT,
    justificativa_substituicao    TEXT,
    razao_apresentada             TEXT,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_auditor UNIQUE (cnpj_companhia, id_documento, versao, id_auditor)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_auditor_ref
    ON cvm_fre_auditor (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_auditor IS
    'CVM FRE auditores (fre_cia_aberta_auditor_<year>.csv, 2010 on): the independent auditors named in a document version, one row per ID_Auditor, as filed. cnpj_auditor and cpf_auditor only with valid check digits, else NULL. remuneracao_auditor is free text. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_responsavel (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia  TEXT,
    ordinal           INT  NOT NULL CHECK (ordinal >= 1),
    nome_responsavel  TEXT,
    cargo_responsavel TEXT,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_responsavel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_responsavel_ref
    ON cvm_fre_responsavel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_responsavel IS
    'CVM FRE responsáveis (fre_cia_aberta_responsavel_<year>.csv, 2010 on): the people who signed a document version, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

ALTER TABLE cvm_fre_documento ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_auditor ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_responsavel ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_documento, cvm_fre_auditor, cvm_fre_responsavel FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_documento',
        'cvm_fre_auditor',
        'cvm_fre_responsavel'
    ];
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            FOREACH tbl IN ARRAY tables LOOP
                EXECUTE format('REVOKE ALL ON %I FROM %I', tbl, role_name);
            END LOOP;
        END IF;
    END LOOP;
END
$grants$;
COMMIT;

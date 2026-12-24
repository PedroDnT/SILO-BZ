-- CVM FRE governance (#1471): seven more members of the yearly FRE ZIP
-- (CIA_ABERTA/DOC/FRE), as filed: committees, pay range, variable and
-- share-based pay, shares delivered, family ties, subordination ties.
-- Each table is keyed on the document (cnpj_companhia, id_documento, versao)
-- plus ordinal, the row's position. CPF is stored by owner decision (#1470),
-- TEXT, 11 digits or NULL; no birth date is stored.
-- Landing tables: RLS on, no client grant. Self-contained: it references
-- nothing another migration creates (112_* sorts before 11_*).
BEGIN;
CREATE TABLE IF NOT EXISTS cvm_fre_membro_comite (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                       INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                TEXT,
    nome                          TEXT,
    cpf                           TEXT    CHECK (cpf ~ '^[0-9]{11}$'),
    profissao                     TEXT,
    tipo_comite                   TEXT,
    descricao_outros_comites      TEXT,
    cargo_ocupado                 TEXT,
    descricao_outro_cargo_ocupado TEXT,
    data_eleicao                  DATE,
    data_posse                    DATE,
    data_inicio_primeiro_mandato  DATE,
    prazo_mandato                 TEXT,
    outro_cargo_funcao            TEXT,
    experiencia_profissional      TEXT,
    numero_mandatos_consecutivos  NUMERIC,
    pct_participacao_reunioes     NUMERIC,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_membro_comite UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_membro_comite_ref
    ON cvm_fre_membro_comite (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_membro_comite IS
    'CVM FRE membros de comitês (fre_cia_aberta_membro_comite_<year>.csv, 2010 on): members of the audit, risk, pay, finance and other committees of listed companies, as filed. cpf holds the CPF when it has 11 digits and valid check digits (owner decision 2026-12-18, #1470), else NULL; the source birth date is not stored. Names and free text are stored as filed (public in the FRE). No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_remuneracao_maxima_minima_media (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    orgao_administracao          TEXT,
    numero_membros               NUMERIC,
    numero_membros_remunerados   NUMERIC,
    valor_maior_remuneracao      NUMERIC,
    valor_menor_remuneracao      NUMERIC,
    valor_medio_remuneracao      NUMERIC,
    observacao                   TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_remuneracao_maxima_minima_media UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_remuneracao_maxima_minima_media_ref
    ON cvm_fre_remuneracao_maxima_minima_media (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_remuneracao_maxima_minima_media IS
    'CVM FRE remuneração máxima, mínima e média (fre_cia_aberta_remuneracao_maxima_minima_media_<year>.csv, 2010 on): highest, lowest and average individual pay per management body and fiscal year, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_remuneracao_variavel (
    cnpj_companhia                     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                    DATE    NOT NULL,
    versao                             INT     NOT NULL CHECK (versao >= 1),
    id_documento                       BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                            INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                     TEXT,
    data_inicio_exercicio_social       DATE,
    data_fim_exercicio_social          DATE,
    orgao_administracao                TEXT,
    qt_total_membros                   NUMERIC,
    qt_membros_remunerados             NUMERIC,
    bonus_valor_minimo                 NUMERIC,
    bonus_valor_maximo                 NUMERIC,
    bonus_valor_metas_atingidas        NUMERIC,
    bonus_valor_efetivo                NUMERIC,
    participacao_valor_minimo          NUMERIC,
    participacao_valor_maximo          NUMERIC,
    participacao_valor_metas_atingidas NUMERIC,
    participacao_valor_efetivo         NUMERIC,
    fetched_at                         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_remuneracao_variavel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_remuneracao_variavel_ref
    ON cvm_fre_remuneracao_variavel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_remuneracao_variavel IS
    'CVM FRE remuneração variável (fre_cia_aberta_remuneracao_variavel_<year>.csv, 2023 on): bonus and profit sharing (participacao_*) per management body and fiscal year: minimum, maximum, on target and effective, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_remuneracao_acao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    orgao_administracao          TEXT,
    qt_total_membros             NUMERIC,
    qt_membros_remunerados       NUMERIC,
    diluicao_potencial           NUMERIC,
    preco_medio_opcoes_em_aberto NUMERIC,
    preco_medio_opcoes_perdidas  NUMERIC,
    preco_medio_opcoes_exercidas NUMERIC,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_remuneracao_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_remuneracao_acao_ref
    ON cvm_fre_remuneracao_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_remuneracao_acao IS
    'CVM FRE remuneração baseada em ações (fre_cia_aberta_remuneracao_acao_<year>.csv, 2023 on): potential dilution and weighted average option prices per management body and fiscal year, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_acao_entregue (
    cnpj_companhia                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                   DATE    NOT NULL,
    versao                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                           INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                    TEXT,
    data_inicio_exercicio_social      DATE,
    data_fim_exercicio_social         DATE,
    orgao_administracao               TEXT,
    qt_total_membros                  NUMERIC,
    qt_membros_remunerados            NUMERIC,
    qt_acoes                          NUMERIC,
    preco_medio_aquisicao             NUMERIC,
    preco_medio_mercado               NUMERIC,
    valor_diferenca_aquisicao_mercado NUMERIC,
    fetched_at                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_acao_entregue UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_acao_entregue_ref
    ON cvm_fre_acao_entregue (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_acao_entregue IS
    'CVM FRE ações entregues (fre_cia_aberta_acao_entregue_<year>.csv, 2023 on): shares delivered to management per body and fiscal year, with the acquisition and market weighted average prices, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_relacao_familiar (
    cnpj_companhia                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                 DATE    NOT NULL,
    versao                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                  TEXT,
    nome_administrador              TEXT,
    cpf_administrador               TEXT    CHECK (cpf_administrador ~ '^[0-9]{11}$'),
    nome_emissor                    TEXT,
    cnpj_emissor                    TEXT    CHECK (cnpj_emissor ~ '^[0-9]{14}$'),
    cargo_administrador             TEXT,
    nome_pessoa_relacionada         TEXT,
    cpf_pessoa_relacionada          TEXT    CHECK (cpf_pessoa_relacionada ~ '^[0-9]{11}$'),
    nome_emissor_pessoa_relacionada TEXT,
    cnpj_emissor_pessoa_relacionada TEXT    CHECK (cnpj_emissor_pessoa_relacionada ~ '^[0-9]{14}$'),
    cargo_pessoa_relacionada        TEXT,
    tipo_parentesco                 TEXT,
    observacao                      TEXT,
    fetched_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_relacao_familiar UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_relacao_familiar_ref
    ON cvm_fre_relacao_familiar (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_relacao_familiar IS
    'CVM FRE relações familiares (fre_cia_aberta_relacao_familiar_<year>.csv, 2010 on): family ties of the managers of listed companies, as filed. cpf_* hold a CPF with 11 digits and valid check digits (owner decision 2026-12-18, #1470), cnpj_emissor* the company where each person holds the post, with valid check digits; anything else is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_relacao_subordinacao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    nome_administrador           TEXT,
    cpf_administrador            TEXT    CHECK (cpf_administrador ~ '^[0-9]{11}$'),
    cargo_administrador          TEXT,
    nome_pessoa_relacionada      TEXT,
    tipo_pessoa_relacionada      TEXT,
    cnpj_pessoa_relacionada      TEXT    CHECK (cnpj_pessoa_relacionada ~ '^[0-9]{14}$'),
    cpf_pessoa_relacionada       TEXT    CHECK (cpf_pessoa_relacionada ~ '^[0-9]{11}$'),
    cargo_pessoa_relacionada     TEXT,
    categoria_pessoa_relacionada TEXT,
    tipo_relacao                 TEXT,
    observacao                   TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_relacao_subordinacao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_relacao_subordinacao_ref
    ON cvm_fre_relacao_subordinacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_relacao_subordinacao IS
    'CVM FRE relações de subordinação, prestação de serviço ou controle (fre_cia_aberta_relacao_subordinacao_<year>.csv, 2010 on): ties between managers and controlled, controlling, supplier, client, creditor or debtor persons, per fiscal year, as filed. cpf_administrador holds a CPF with 11 digits and valid check digits (owner decision 2026-12-18, #1470). Documento_Pessoa_Relacionada is split by person type: a PJ''s CNPJ with valid check digits in cnpj_pessoa_relacionada, a PF''s valid CPF in cpf_pessoa_relacionada; anything else is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

ALTER TABLE cvm_fre_membro_comite ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_remuneracao_maxima_minima_media ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_remuneracao_variavel ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_remuneracao_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_acao_entregue ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_relacao_familiar ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_relacao_subordinacao ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_membro_comite,
    cvm_fre_remuneracao_maxima_minima_media,
    cvm_fre_remuneracao_variavel,
    cvm_fre_remuneracao_acao,
    cvm_fre_acao_entregue,
    cvm_fre_relacao_familiar,
    cvm_fre_relacao_subordinacao FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_membro_comite',
        'cvm_fre_remuneracao_maxima_minima_media',
        'cvm_fre_remuneracao_variavel',
        'cvm_fre_remuneracao_acao',
        'cvm_fre_acao_entregue',
        'cvm_fre_relacao_familiar',
        'cvm_fre_relacao_subordinacao'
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

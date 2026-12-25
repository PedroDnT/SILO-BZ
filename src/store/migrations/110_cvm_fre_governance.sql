-- CVM FRE governance (#1458): four more members of the yearly FRE ZIP
-- (CIA_ABERTA/DOC/FRE, 2010 on), as filed: shareholder positions, pay per
-- management body, related-party transactions, directors and fiscal council.
-- Each table is keyed on the document (cnpj_companhia, id_documento, versao)
-- plus a row key. No CPF and no birth date is stored anywhere: a person's
-- document cell is NULL, only a legal entity's CNPJ is kept.
-- Self-contained: it references nothing another migration creates, because
-- migrations apply in lexical order (110_* runs between 10_* and 11_*).
BEGIN;
CREATE TABLE IF NOT EXISTS cvm_fre_posicao_acionaria (
    cnpj_companhia                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                   DATE    NOT NULL,
    versao                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                    TEXT,
    id_acionista                      BIGINT  NOT NULL CHECK (id_acionista >= 1),
    acionista                         TEXT,
    tipo_pessoa_acionista             TEXT,
    cnpj_acionista                    TEXT    CHECK (cnpj_acionista ~ '^[0-9]{14}$'),
    id_acionista_relacionado          BIGINT,
    acionista_relacionado             TEXT,
    tipo_pessoa_acionista_relacionado TEXT,
    cnpj_acionista_relacionado        TEXT    CHECK (cnpj_acionista_relacionado ~ '^[0-9]{14}$'),
    qt_acao_ordinaria                 NUMERIC,
    pct_acao_ordinaria                NUMERIC,
    qt_acao_preferencial              NUMERIC,
    pct_acao_preferencial             NUMERIC,
    qt_total_acoes                    NUMERIC,
    pct_total_acoes                   NUMERIC,
    nacionalidade                     TEXT,
    sigla_uf                          TEXT,
    residente_exterior                TEXT,
    representante_legal               TEXT,
    tipo_pessoa_representante_legal   TEXT,
    cnpj_representante_legal          TEXT    CHECK (cnpj_representante_legal ~ '^[0-9]{14}$'),
    data_composicao_capital_social    DATE,
    data_ultima_alteracao             DATE,
    acionista_controlador             TEXT,
    participante_acordo_acionistas    TEXT,
    fetched_at                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_posicao_acionaria UNIQUE (cnpj_companhia, id_documento, versao, id_acionista)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_posicao_acionaria_ref
    ON cvm_fre_posicao_acionaria (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_posicao_acionaria IS
    'CVM FRE posição acionária (fre_cia_aberta_posicao_acionaria_<year>.csv, 2010 on): shareholders of listed companies and their positions, one row per ID_Acionista of a document version, as filed. id_acionista_relacionado points one level up the control chain within the document. cnpj_* holds a legal entity''s CNPJ only (valid check digits); a natural person''s CPF is never stored. The archive keeps the newest version of each document; older versions stay here. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_remuneracao_orgao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    total_remuneracao            NUMERIC,
    orgao_administracao          TEXT,
    numero_membros               NUMERIC,
    total_remuneracao_orgao      NUMERIC,
    numero_membros_remunerados   NUMERIC,
    salario                      NUMERIC,
    beneficios_diretos_indiretos NUMERIC,
    participacoes_comites        NUMERIC,
    outros_valores_fixos         NUMERIC,
    descricao_outros_fixos       TEXT,
    bonus                        NUMERIC,
    participacao_resultados      NUMERIC,
    participacao_reunioes        NUMERIC,
    outros_valores_variaveis     NUMERIC,
    comissoes                    NUMERIC,
    descricao_outros_variaveis   TEXT,
    pos_emprego                  NUMERIC,
    cessacao_cargo               NUMERIC,
    baseada_acoes                NUMERIC,
    observacao                   TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_remuneracao_orgao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_remuneracao_orgao_ref
    ON cvm_fre_remuneracao_orgao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_remuneracao_orgao IS
    'CVM FRE remuneração total por órgão (fre_cia_aberta_remuneracao_total_orgao_<year>.csv, 2010 on): pay per management body (board, statutory executives, fiscal council) and fiscal year, as filed; a document carries the last three fiscal years and the current one. total_remuneracao repeats the company total on each row of a year. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_transacao_parte_relacionada (
    cnpj_companhia                       TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                      DATE    NOT NULL,
    versao                               INT     NOT NULL CHECK (versao >= 1),
    id_documento                         BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                              INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                       TEXT,
    parte_relacionada                    TEXT,
    tipo_pessoa                          TEXT,
    cnpj_parte_relacionada               TEXT    CHECK (cnpj_parte_relacionada ~ '^[0-9]{14}$'),
    relacao_emissor                      TEXT,
    data_transacao                       DATE,
    objeto_contrato                      TEXT,
    montante_envolvido                   NUMERIC,
    saldo_existente                      TEXT,
    montante_interesse_parte_relacionada TEXT,
    garantia_seguro                      TEXT,
    duracao_transacao                    TEXT,
    emprestimo_divida                    TEXT,
    rescisao                             TEXT,
    natureza_razao_operacao              TEXT,
    taxa_juros                           TEXT,
    posicao_contratual_emissor           TEXT,
    especificacao_posicao_contratual     TEXT,
    fetched_at                           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_transacao_parte_relacionada UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_transacao_parte_relacionada_ref
    ON cvm_fre_transacao_parte_relacionada (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_transacao_parte_relacionada IS
    'CVM FRE transações com partes relacionadas (fre_cia_aberta_transacao_parte_relacionada_<year>.csv, 2010 on): related-party transactions of listed companies, as filed. montante_envolvido is a number; saldo_existente, montante_interesse_parte_relacionada and taxa_juros are free text in the source and kept as text. cnpj_parte_relacionada holds a legal entity''s CNPJ only; a CPF is never stored. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_administrador (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    orgao_administracao          TEXT,
    nome                         TEXT,
    profissao                    TEXT,
    cargo_eletivo_ocupado        TEXT,
    complemento_cargo            TEXT,
    data_eleicao                 DATE,
    data_posse                   DATE,
    data_inicio_primeiro_mandato DATE,
    prazo_mandato                TEXT,
    eleito_controlador           TEXT,
    outro_cargo_funcao           TEXT,
    experiencia_profissional     TEXT,
    numero_mandatos_consecutivos NUMERIC,
    pct_participacao_reunioes    NUMERIC,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_administrador UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_administrador_ref
    ON cvm_fre_administrador (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_administrador IS
    'CVM FRE administradores e membros do conselho fiscal (fre_cia_aberta_administrador_membro_conselho_fiscal_<year>.csv, 2010 on): directors, board and fiscal council members of listed companies, as filed. The source CPF and birth date are not stored; names are, as filed (public in the FRE). A free-text cell holding a CPF-shaped number is stored NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

ALTER TABLE cvm_fre_posicao_acionaria ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_remuneracao_orgao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_transacao_parte_relacionada ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_administrador ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_posicao_acionaria, cvm_fre_remuneracao_orgao,
    cvm_fre_transacao_parte_relacionada, cvm_fre_administrador FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fre_posicao_acionaria, cvm_fre_remuneracao_orgao, '
                           'cvm_fre_transacao_parte_relacionada, cvm_fre_administrador FROM %I',
                           role_name);
        END IF;
    END LOOP;
END
$grants$;
COMMIT;

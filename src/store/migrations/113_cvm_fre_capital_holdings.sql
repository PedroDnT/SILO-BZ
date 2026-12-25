-- CVM FRE capital and holdings (#1472): eight more members of the yearly FRE
-- ZIP (CIA_ABERTA/DOC/FRE), as filed: stakes in other companies, positions,
-- capital and free float per share class, convertible securities, securities
-- issued and traded abroad, number of holders.
-- Each table is keyed on the document (cnpj_companhia, id_documento, versao)
-- plus a row key: id_sociedade for the stakes, ordinal, the row's position,
-- for the others.
-- Landing tables: RLS on, no client grant. Self-contained: it references
-- nothing another migration creates (113_* sorts before 11_*).
BEGIN;
CREATE TABLE IF NOT EXISTS cvm_fre_participacao_sociedade (
    cnpj_companhia             TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia            DATE    NOT NULL,
    versao                     INT     NOT NULL CHECK (versao >= 1),
    id_documento               BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia             TEXT,
    id_sociedade               BIGINT  NOT NULL CHECK (id_sociedade >= 1),
    razao_social               TEXT,
    cnpj_sociedade             TEXT    CHECK (cnpj_sociedade ~ '^[0-9]{14}$'),
    tipo_sociedade             TEXT,
    descricao_atividades       TEXT,
    pais_sede                  TEXT,
    uf_sede                    TEXT,
    municipio_sede             TEXT,
    pct_participacao_emissor   NUMERIC,
    possui_registro_cvm        TEXT,
    cd_cvm                     TEXT,
    razao_aquisicao_manutencao TEXT,
    data_valor_mercado         DATE,
    data_valor_contabil        DATE,
    valor_mercado              NUMERIC,
    valor_contabil             NUMERIC,
    fetched_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_participacao_sociedade UNIQUE (cnpj_companhia, id_documento, versao, id_sociedade)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_participacao_sociedade_ref
    ON cvm_fre_participacao_sociedade (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_participacao_sociedade IS
    'CVM FRE participação em sociedades (fre_cia_aberta_participacao_sociedade_<year>.csv, 2010 on): companies in which a listed company holds a stake, one row per ID_Sociedade of a document version, as filed. cnpj_sociedade is the invested company''s CNPJ with valid check digits, else NULL; cd_cvm its CVM code without leading zeros. From 2023 only name, CNPJ and stake are filed (42 rows of 2023 excepted). Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_posicao_acionaria_classe_acao (
    cnpj_companhia   TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia  DATE    NOT NULL,
    versao           INT     NOT NULL CHECK (versao >= 1),
    id_documento     BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal          INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia   TEXT,
    id_acionista     BIGINT,
    tipo_classe_acao TEXT,
    qt_acoes         NUMERIC,
    pct_acoes        NUMERIC,
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_posicao_acionaria_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_posicao_acionaria_classe_acao_ref
    ON cvm_fre_posicao_acionaria_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_posicao_acionaria_classe_acao IS
    'CVM FRE posição acionária por classe (fre_cia_aberta_posicao_acionaria_classe_acao_<year>.csv, 2010 on): shares held by each shareholder per share class, as filed. id_acionista names the shareholder of the same document in cvm_fre_posicao_acionaria; about 5% of the rows have no shareholder row there in the source. Four rows in five have no class, most of them with a zero quantity. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_classe_acao (
    cnpj_companhia    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia   DATE    NOT NULL,
    versao            INT     NOT NULL CHECK (versao >= 1),
    id_documento      BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal           INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia    TEXT,
    id_capital_social BIGINT,
    tipo_classe_acao  TEXT,
    qt_acoes          NUMERIC,
    fetched_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_classe_acao_ref
    ON cvm_fre_capital_social_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_classe_acao IS
    'CVM FRE capital social por classe de ação (fre_cia_aberta_capital_social_classe_acao_<year>.csv, 2010 on): shares per class of each capital row, as filed. id_capital_social points at the capital row of the same document in cia_fre_capital, where the id is text. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_titulo_conversivel (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    id_capital_social   BIGINT,
    titulo_conversivel  TEXT,
    condicoes_conversao TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_titulo_conversivel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_titulo_conversivel_ref
    ON cvm_fre_capital_social_titulo_conversivel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_titulo_conversivel IS
    'CVM FRE títulos conversíveis em ações (fre_cia_aberta_capital_social_titulo_conversivel_<year>.csv, 2010 on): securities convertible into shares and their conversion terms, as filed, also when the filer writes that there is none. id_capital_social points at the capital row of the same document in cia_fre_capital, where the id is text. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_distribuicao_capital_classe_acao (
    cnpj_companhia       TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia      DATE    NOT NULL,
    versao               INT     NOT NULL CHECK (versao >= 1),
    id_documento         BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal              INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia       TEXT,
    sigla_classe_acao    TEXT,
    classe_acao          TEXT,
    qt_acoes_circulacao  NUMERIC,
    pct_acoes_circulacao NUMERIC,
    fetched_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_distribuicao_capital_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_distribuicao_capital_classe_acao_ref
    ON cvm_fre_distribuicao_capital_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_distribuicao_capital_classe_acao IS
    'CVM FRE distribuição do capital por classe (fre_cia_aberta_distribuicao_capital_classe_acao_<year>.csv, 2010 on): shares in circulation (free float) per share class, as filed; ordinary classes are filed here too. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_titulo_exterior (
    cnpj_companhia                 TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                DATE    NOT NULL,
    versao                         INT     NOT NULL CHECK (versao >= 1),
    id_documento                   BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                        INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                 TEXT,
    valor_mobiliario               TEXT,
    identificacao_valor_mobiliario TEXT,
    data_emissao                   DATE,
    data_vencimento                DATE,
    quantidade                     NUMERIC,
    valor_nominal                  NUMERIC,
    saldo_devedor                  NUMERIC,
    restricao_circulacao           TEXT,
    descricao_restricao_circulacao TEXT,
    conversibilidade               TEXT,
    condicao_conversibilidade      TEXT,
    possibilidade_resgate          TEXT,
    hipotese_calculo_resgate       TEXT,
    caracteristicas_divida         TEXT,
    condicao_alteracao_direitos    TEXT,
    outras_caracteristicas         TEXT,
    fetched_at                     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_titulo_exterior UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_titulo_exterior_ref
    ON cvm_fre_titulo_exterior (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_titulo_exterior IS
    'CVM FRE títulos emitidos no exterior (fre_cia_aberta_titulo_exterior_<year>.csv, 2016 on): securities a listed company issued abroad, with terms, as filed. There is no currency column: valor_nominal and saldo_devedor are in the currency the filer chose, which some name in the free text. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_mercado_estrangeiro (
    cnpj_companhia                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                   DATE    NOT NULL,
    versao                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                           INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                    TEXT,
    valor_mobiliario                  TEXT,
    identificacao_valor_mobiliario    TEXT,
    pais_negociacao                   TEXT,
    mercado                           TEXT,
    administradora                    TEXT,
    data_emissao                      DATE,
    data_inicio_listagem              DATE,
    percentual                        NUMERIC,
    descricao_segmento                TEXT,
    descricao_proporcao_certificado   TEXT,
    descricao_banco_depositario       TEXT,
    descricao_instituicao_custodiante TEXT,
    fetched_at                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_mercado_estrangeiro UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_mercado_estrangeiro_ref
    ON cvm_fre_mercado_estrangeiro (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_mercado_estrangeiro IS
    'CVM FRE negociação em mercados estrangeiros (fre_cia_aberta_mercado_estrangeiro_<year>.csv, 2019 on): securities of a listed company admitted to trading abroad: country, market, listing date, depositary and custodian, as filed. percentual is as filed; some filers write a quantity in it. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_titular_valor_mobiliario (
    cnpj_companhia     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia    DATE    NOT NULL,
    versao             INT     NOT NULL CHECK (versao >= 1),
    id_documento       BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal            INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia     TEXT,
    valor_mobiliario   TEXT,
    qt_pessoa_fisica   NUMERIC,
    qt_pessoa_juridica NUMERIC,
    qt_investidor      NUMERIC,
    fetched_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_titular_valor_mobiliario UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_titular_valor_mobiliario_ref
    ON cvm_fre_titular_valor_mobiliario (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_titular_valor_mobiliario IS
    'CVM FRE titulares de valores mobiliários (fre_cia_aberta_titular_valor_mobiliario_<year>.csv, 2018 on): number of holders of each security type other than shares: natural persons, legal entities and qt_investidor, which the source dictionary does not describe and is not the sum of the other two, as filed. No holder is named. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

ALTER TABLE cvm_fre_participacao_sociedade ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_posicao_acionaria_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_titulo_conversivel ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_distribuicao_capital_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_titulo_exterior ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_mercado_estrangeiro ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_titular_valor_mobiliario ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_participacao_sociedade,
    cvm_fre_posicao_acionaria_classe_acao,
    cvm_fre_capital_social_classe_acao,
    cvm_fre_capital_social_titulo_conversivel,
    cvm_fre_distribuicao_capital_classe_acao,
    cvm_fre_titulo_exterior,
    cvm_fre_mercado_estrangeiro,
    cvm_fre_titular_valor_mobiliario FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_participacao_sociedade',
        'cvm_fre_posicao_acionaria_classe_acao',
        'cvm_fre_capital_social_classe_acao',
        'cvm_fre_capital_social_titulo_conversivel',
        'cvm_fre_distribuicao_capital_classe_acao',
        'cvm_fre_titulo_exterior',
        'cvm_fre_mercado_estrangeiro',
        'cvm_fre_titular_valor_mobiliario'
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

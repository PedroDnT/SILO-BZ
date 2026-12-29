-- CVM FRE workforce and management diversity (#1512, group B): the eleven
-- current members of the yearly FRE ZIP (CIA_ABERTA/DOC/FRE) that were not
-- loaded, 2023 on, as filed: counts by gender, race, age band, region and
-- disability, for management bodies and employees. No personal data.
-- Each table is keyed on the document (cnpj_companhia, id_documento, versao)
-- plus ordinal, the row's position. Landing tables: RLS on, no client grant.
-- Self-contained: it references nothing another migration creates.
BEGIN;
CREATE TABLE IF NOT EXISTS cvm_fre_administrador_declaracao_genero (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    orgao_administracao TEXT,
    qt_feminino         NUMERIC CHECK (qt_feminino >= 0),
    qt_masculino        NUMERIC CHECK (qt_masculino >= 0),
    qt_nao_binario      NUMERIC CHECK (qt_nao_binario >= 0),
    qt_outros           NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta     NUMERIC CHECK (qt_sem_resposta >= 0),
    nao_aplicavel       TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_administrador_declaracao_genero UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_administrador_declaracao_genero_ref
    ON cvm_fre_administrador_declaracao_genero (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_administrador_declaracao_genero IS
    'CVM FRE diversidade de gênero da administração: self-declared gender per management body (fre_cia_aberta_administrador_declaracao_genero_<year>.csv, 2023 on), as filed. One row per management body. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_administrador_declaracao_raca (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    orgao_administracao TEXT,
    qt_amarelo          NUMERIC CHECK (qt_amarelo >= 0),
    qt_branco           NUMERIC CHECK (qt_branco >= 0),
    qt_preto            NUMERIC CHECK (qt_preto >= 0),
    qt_pardo            NUMERIC CHECK (qt_pardo >= 0),
    qt_indigena         NUMERIC CHECK (qt_indigena >= 0),
    qt_outros           NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta     NUMERIC CHECK (qt_sem_resposta >= 0),
    nao_aplicavel       TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_administrador_declaracao_raca UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_administrador_declaracao_raca_ref
    ON cvm_fre_administrador_declaracao_raca (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_administrador_declaracao_raca IS
    'CVM FRE diversidade racial da administração: self-declared race per management body (fre_cia_aberta_administrador_declaracao_raca_<year>.csv, 2023 on), as filed. One row per management body. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_administrador_pcd (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    orgao_administracao TEXT,
    qt_pcd              NUMERIC CHECK (qt_pcd >= 0),
    qt_nao_pcd          NUMERIC CHECK (qt_nao_pcd >= 0),
    qt_sem_resposta     NUMERIC CHECK (qt_sem_resposta >= 0),
    nao_aplicavel       TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_administrador_pcd UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_administrador_pcd_ref
    ON cvm_fre_administrador_pcd (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_administrador_pcd IS
    'CVM FRE administradores com deficiência: people with disabilities per management body (fre_cia_aberta_administrador_PCD_<year>.csv, 2023 on), as filed. One row per management body. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_local_declaracao_genero (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    local           TEXT,
    qt_feminino     NUMERIC CHECK (qt_feminino >= 0),
    qt_masculino    NUMERIC CHECK (qt_masculino >= 0),
    qt_nao_binario  NUMERIC CHECK (qt_nao_binario >= 0),
    qt_outros       NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_local_declaracao_genero UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_local_declaracao_genero_ref
    ON cvm_fre_empregado_local_declaracao_genero (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_local_declaracao_genero IS
    'CVM FRE empregados por gênero e região: employees by self-declared gender per region (fre_cia_aberta_empregado_local_declaracao_genero_<year>.csv, 2023 on), as filed. One row per region. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_local_declaracao_raca (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    local           TEXT,
    qt_amarelo      NUMERIC CHECK (qt_amarelo >= 0),
    qt_branco       NUMERIC CHECK (qt_branco >= 0),
    qt_preto        NUMERIC CHECK (qt_preto >= 0),
    qt_pardo        NUMERIC CHECK (qt_pardo >= 0),
    qt_indigena     NUMERIC CHECK (qt_indigena >= 0),
    qt_outros       NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_local_declaracao_raca UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_local_declaracao_raca_ref
    ON cvm_fre_empregado_local_declaracao_raca (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_local_declaracao_raca IS
    'CVM FRE empregados por raça e região: employees by self-declared race per region (fre_cia_aberta_empregado_local_declaracao_raca_<year>.csv, 2023 on), as filed. One row per region. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_local_faixa_etaria (
    cnpj_companhia   TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia  DATE    NOT NULL,
    versao           INT     NOT NULL CHECK (versao >= 1),
    id_documento     BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal          INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia   TEXT,
    local            TEXT,
    qt_ate_30_anos   NUMERIC CHECK (qt_ate_30_anos >= 0),
    qt_30_a_50_anos  NUMERIC CHECK (qt_30_a_50_anos >= 0),
    qt_acima_50_anos NUMERIC CHECK (qt_acima_50_anos >= 0),
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_local_faixa_etaria UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_local_faixa_etaria_ref
    ON cvm_fre_empregado_local_faixa_etaria (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_local_faixa_etaria IS
    'CVM FRE empregados por faixa etária e região: employees by age band per region (fre_cia_aberta_empregado_local_faixa_etaria_<year>.csv, 2023 on), as filed. One row per region. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_posicao_declaracao_genero (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    posicao         TEXT,
    qt_feminino     NUMERIC CHECK (qt_feminino >= 0),
    qt_masculino    NUMERIC CHECK (qt_masculino >= 0),
    qt_nao_binario  NUMERIC CHECK (qt_nao_binario >= 0),
    qt_outros       NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_posicao_declaracao_genero UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_posicao_declaracao_genero_ref
    ON cvm_fre_empregado_posicao_declaracao_genero (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_posicao_declaracao_genero IS
    'CVM FRE empregados por gênero e posição: employees by self-declared gender, leadership or not (fre_cia_aberta_empregado_posicao_declaracao_genero_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_posicao_declaracao_raca (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    posicao         TEXT,
    qt_amarelo      NUMERIC CHECK (qt_amarelo >= 0),
    qt_branco       NUMERIC CHECK (qt_branco >= 0),
    qt_preto        NUMERIC CHECK (qt_preto >= 0),
    qt_pardo        NUMERIC CHECK (qt_pardo >= 0),
    qt_indigena     NUMERIC CHECK (qt_indigena >= 0),
    qt_outros       NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_posicao_declaracao_raca UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_posicao_declaracao_raca_ref
    ON cvm_fre_empregado_posicao_declaracao_raca (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_posicao_declaracao_raca IS
    'CVM FRE empregados por raça e posição: employees by self-declared race, leadership or not (fre_cia_aberta_empregado_posicao_declaracao_raca_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_posicao_faixa_etaria (
    cnpj_companhia   TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia  DATE    NOT NULL,
    versao           INT     NOT NULL CHECK (versao >= 1),
    id_documento     BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal          INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia   TEXT,
    posicao          TEXT,
    qt_ate_30_anos   NUMERIC CHECK (qt_ate_30_anos >= 0),
    qt_30_a_50_anos  NUMERIC CHECK (qt_30_a_50_anos >= 0),
    qt_acima_50_anos NUMERIC CHECK (qt_acima_50_anos >= 0),
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_posicao_faixa_etaria UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_posicao_faixa_etaria_ref
    ON cvm_fre_empregado_posicao_faixa_etaria (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_posicao_faixa_etaria IS
    'CVM FRE empregados por faixa etária e posição: employees by age band, leadership or not (fre_cia_aberta_empregado_posicao_faixa_etaria_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_posicao_local (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    posicao         TEXT,
    qt_norte        NUMERIC CHECK (qt_norte >= 0),
    qt_nordeste     NUMERIC CHECK (qt_nordeste >= 0),
    qt_centro_oeste NUMERIC CHECK (qt_centro_oeste >= 0),
    qt_sudeste      NUMERIC CHECK (qt_sudeste >= 0),
    qt_sul          NUMERIC CHECK (qt_sul >= 0),
    qt_exterior     NUMERIC CHECK (qt_exterior >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_posicao_local UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_posicao_local_ref
    ON cvm_fre_empregado_posicao_local (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_posicao_local IS
    'CVM FRE empregados por região e posição: employees by region, leadership or not (fre_cia_aberta_empregado_posicao_local_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_pcd (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    codigo_posicao  TEXT,
    posicao         TEXT,
    qt_pcd          NUMERIC CHECK (qt_pcd >= 0),
    qt_nao_pcd      NUMERIC CHECK (qt_nao_pcd >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_pcd UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_pcd_ref
    ON cvm_fre_empregado_pcd (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_pcd IS
    'CVM FRE empregados com deficiência: employees with disabilities, leadership or not (fre_cia_aberta_empregado_PCD_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

ALTER TABLE cvm_fre_administrador_declaracao_genero ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_administrador_declaracao_raca ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_administrador_pcd ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_local_declaracao_genero ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_local_declaracao_raca ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_local_faixa_etaria ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_posicao_declaracao_genero ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_posicao_declaracao_raca ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_posicao_faixa_etaria ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_posicao_local ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_pcd ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON
    cvm_fre_administrador_declaracao_genero,
    cvm_fre_administrador_declaracao_raca,
    cvm_fre_administrador_pcd,
    cvm_fre_empregado_local_declaracao_genero,
    cvm_fre_empregado_local_declaracao_raca,
    cvm_fre_empregado_local_faixa_etaria,
    cvm_fre_empregado_posicao_declaracao_genero,
    cvm_fre_empregado_posicao_declaracao_raca,
    cvm_fre_empregado_posicao_faixa_etaria,
    cvm_fre_empregado_posicao_local,
    cvm_fre_empregado_pcd
    FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_administrador_declaracao_genero',
        'cvm_fre_administrador_declaracao_raca',
        'cvm_fre_administrador_pcd',
        'cvm_fre_empregado_local_declaracao_genero',
        'cvm_fre_empregado_local_declaracao_raca',
        'cvm_fre_empregado_local_faixa_etaria',
        'cvm_fre_empregado_posicao_declaracao_genero',
        'cvm_fre_empregado_posicao_declaracao_raca',
        'cvm_fre_empregado_posicao_faixa_etaria',
        'cvm_fre_empregado_posicao_local',
        'cvm_fre_empregado_pcd'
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

-- CVM FRE historical members (#1512, group A): the 25 members of the yearly
-- FRE ZIP (CIA_ABERTA/DOC/FRE) that the source stopped publishing in 2016, 2022
-- or 2023, as filed. Backfill only.
-- Each table is keyed on the document (cnpj_companhia, id_documento, versao)
-- plus the member's natural row key, or ordinal, the row's position, where the
-- source has none. Landing tables: RLS on, no client grant.
-- Self-contained: it references nothing another migration creates.
BEGIN;
CREATE TABLE IF NOT EXISTS cvm_fre_participacao_sociedade_valorizacao_acao (
    cnpj_companhia                      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                     DATE    NOT NULL,
    versao                              INT     NOT NULL CHECK (versao >= 1),
    id_documento                        BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                      TEXT,
    id_sociedade                        BIGINT  NOT NULL CHECK (id_sociedade >= 1),
    data_encerramento                   DATE    NOT NULL,
    variacao_percentual_valor_contabil  NUMERIC,
    variacao_percentual_valor_mercado   NUMERIC,
    valor_montante_dividendos_recebidos NUMERIC,
    fetched_at                          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_participacao_sociedade_valorizacao_acao UNIQUE (cnpj_companhia, id_documento, versao, id_sociedade, data_encerramento)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_participacao_sociedade_valorizacao_acao_ref
    ON cvm_fre_participacao_sociedade_valorizacao_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_participacao_sociedade_valorizacao_acao IS
    'CVM FRE change in value of, and dividends from, each stake per year end (fre_cia_aberta_participacao_sociedade_valorizacao_acao_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_sociedade, data_encerramento. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_ativo_intangivel (
    cnpj_companhia             TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia            DATE    NOT NULL,
    versao                     INT     NOT NULL CHECK (versao >= 1),
    id_documento               BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                    INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia             TEXT,
    tipo_ativo                 TEXT,
    descricao_ativo            TEXT,
    duracao                    TEXT,
    evento_perda_direito       TEXT,
    consequencia_perda_direito TEXT,
    fetched_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_ativo_intangivel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_ativo_intangivel_ref
    ON cvm_fre_ativo_intangivel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_ativo_intangivel IS
    'CVM FRE intangible assets: trademarks, patents, concessions and licences, with duration and loss events (fre_cia_aberta_ativo_intangivel_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_informacao_financeira (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE    NOT NULL,
    codigo_conta                 TEXT    NOT NULL,
    descricao_conta              TEXT,
    valor                        NUMERIC,
    informacao_financeira        TEXT,
    tipo_moeda                   TEXT,
    escala_moeda                 TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_informacao_financeira UNIQUE (cnpj_companhia, id_documento, versao, data_fim_exercicio_social, codigo_conta)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_informacao_financeira_ref
    ON cvm_fre_informacao_financeira (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_informacao_financeira IS
    'CVM FRE selected financial information per fiscal year (fre_cia_aberta_informacao_financeira_<year>.csv, 2010 to 2023), as filed. Row key within the document version: data_fim_exercicio_social, codigo_conta. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_ativo_imobilizado (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    descricao_bem_ativo TEXT,
    pais                TEXT,
    uf                  TEXT,
    municipio           TEXT,
    tipo_propriedade    TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_ativo_imobilizado UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_ativo_imobilizado_ref
    ON cvm_fre_ativo_imobilizado (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_ativo_imobilizado IS
    'CVM FRE relevant fixed assets by place and form of ownership (fre_cia_aberta_ativo_imobilizado_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_volume_valor_mobiliario (
    cnpj_companhia                   TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                  DATE    NOT NULL,
    versao                           INT     NOT NULL CHECK (versao >= 1),
    id_documento                     BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                          INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                   TEXT,
    data_inicio_exercicio_social     DATE,
    data_fim_exercicio_social        DATE,
    data_fim_trimestre               DATE,
    valor_mobiliario                 TEXT,
    mercado_valor_mobiliario         TEXT,
    entidade_administradora_mercado  TEXT,
    especie_acao                     TEXT,
    classe_acao_preferencial         TEXT,
    descricao_outro_valor_mobiliario TEXT,
    valor_volume_negociado           NUMERIC,
    valor_maior_cotacao              NUMERIC,
    valor_menor_cotacao              NUMERIC,
    escala_cotacao                   TEXT,
    valor_cotacao_media              NUMERIC,
    fetched_at                       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_volume_valor_mobiliario UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_volume_valor_mobiliario_ref
    ON cvm_fre_volume_valor_mobiliario (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_volume_valor_mobiliario IS
    'CVM FRE volume traded and price range of each security per quarter (fre_cia_aberta_volume_valor_mobiliario_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_distribuicao_dividendos_classe_acao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    especie_acao                 TEXT,
    classe_acao                  TEXT,
    dividendo_distribuido        TEXT,
    montante                     NUMERIC,
    data_pagamento_dividendo     DATE,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_distribuicao_dividendos_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_distribuicao_dividendos_classe_acao_ref
    ON cvm_fre_distribuicao_dividendos_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_distribuicao_dividendos_classe_acao IS
    'CVM FRE dividends and interest on equity per share class and payment date (fre_cia_aberta_distribuicao_dividendos_classe_acao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_aumento (
    cnpj_companhia                      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                     DATE    NOT NULL,
    versao                              INT     NOT NULL CHECK (versao >= 1),
    id_documento                        BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                      TEXT,
    id_capital_social_aumento           BIGINT  NOT NULL CHECK (id_capital_social_aumento >= 1),
    data_deliberacao                    DATE,
    orgao_deliberacao_aumento           TEXT,
    data_emissao                        DATE,
    valor_total_emissao                 NUMERIC,
    tipo_subscricao                     TEXT,
    quantidade_acoes_ordinarias         NUMERIC,
    quantidade_acoes_preferenciais      NUMERIC,
    quantidade_total_acoes              NUMERIC,
    subscricao_capital_anterior         NUMERIC,
    fator_cotacao                       TEXT,
    preco_emissao                       NUMERIC,
    criterio_determinacao_preco_emissao TEXT,
    forma_integralizacao                TEXT,
    fetched_at                          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_aumento UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_aumento)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_aumento_ref
    ON cvm_fre_capital_social_aumento (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_aumento IS
    'CVM FRE capital increases: date, amount, shares issued, price and form of payment (fre_cia_aberta_capital_social_aumento_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_capital_social_aumento. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_auditor_responsavel (
    cnpj_companhia                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                 DATE    NOT NULL,
    versao                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                  TEXT,
    id_auditor                      BIGINT  CHECK (id_auditor >= 1),
    data_inicio_responsavel_tecnico DATE,
    data_fim_responsavel_tecnico    DATE,
    responsavel_tecnico             TEXT,
    cpf_responsavel_tecnico         TEXT    CHECK (cpf_responsavel_tecnico ~ '^[0-9]{11}$'),
    fetched_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_auditor_responsavel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_auditor_responsavel_ref
    ON cvm_fre_auditor_responsavel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_auditor_responsavel IS
    'CVM FRE technical partner of the independent auditor, CPF stored, no contact data (fre_cia_aberta_auditor_responsavel_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. cpf_responsavel_tecnico holds only 11 digits with valid check digits, else NULL. The address, phone, fax and e-mail columns of the source are not stored. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_distribuicao_dividendos (
    cnpj_companhia                               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                              DATE    NOT NULL,
    versao                                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                               TEXT,
    data_inicio_exercicio_social                 DATE,
    data_fim_exercicio_social                    DATE    NOT NULL,
    lucro_liquido_ajustado                       NUMERIC,
    taxa_retorno_patrimonio_liquido_emissor      NUMERIC,
    lucro_liquido_retido                         NUMERIC,
    dividendo_distribuido_lucro_liquido_ajustado NUMERIC,
    dividendo_distribuido_total                  NUMERIC,
    data_aprovacao_retencao                      DATE,
    fetched_at                                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_distribuicao_dividendos UNIQUE (cnpj_companhia, id_documento, versao, data_fim_exercicio_social)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_distribuicao_dividendos_ref
    ON cvm_fre_distribuicao_dividendos (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_distribuicao_dividendos IS
    'CVM FRE net income, dividends and retained earnings per fiscal year (fre_cia_aberta_distribuicao_dividendos_<year>.csv, 2010 to 2023), as filed. Row key within the document version: data_fim_exercicio_social. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_obrigacao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    tipo_obrigacao               TEXT,
    tipo_garantia                TEXT,
    descricao_outras_garantias   TEXT,
    divida_inferior_1_ano        NUMERIC,
    divida_1a3anos               NUMERIC,
    divida_3a5anos               NUMERIC,
    divida_superior_5anos        NUMERIC,
    divida_total                 NUMERIC,
    observacao                   TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_obrigacao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_obrigacao_ref
    ON cvm_fre_obrigacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_obrigacao IS
    'CVM FRE debt by type, guarantee and maturity band (fre_cia_aberta_obrigacao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_grupo_economico_reestruturacao (
    cnpj_companhia     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia    DATE    NOT NULL,
    versao             INT     NOT NULL CHECK (versao >= 1),
    id_documento       BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal            INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia     TEXT,
    data_operacao      DATE,
    descricao_operacao TEXT,
    evento_societario  TEXT,
    fetched_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_grupo_economico_reestruturacao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_grupo_economico_reestruturacao_ref
    ON cvm_fre_grupo_economico_reestruturacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_grupo_economico_reestruturacao IS
    'CVM FRE corporate restructurings of the economic group (fre_cia_aberta_grupo_economico_reestruturacao_<year>.csv, 2010 to 2016), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_direito_acao (
    cnpj_companhia                                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                                 DATE    NOT NULL,
    versao                                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                                         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                                  TEXT,
    especie_acao                                    TEXT,
    classe_acao_preferencial                        TEXT,
    percentual_tag_along                            NUMERIC,
    direito_dividendo                               TEXT,
    direito_voto                                    TEXT,
    conversibilidade                                TEXT,
    descricao_voto_restrito                         TEXT,
    condicao_conversibilidade_efeito_capital_social TEXT,
    direito_reembolso_capital                       TEXT,
    restricao_circulacao                            TEXT,
    caracteristicas_reembolso_capital               TEXT,
    descricao_restricao_circulacao                  TEXT,
    resgatavel                                      TEXT,
    hipotese_resgate_formula_calculo                TEXT,
    condicao_alteracao_direitos                     TEXT,
    outras_caracteristicas_relevantes               TEXT,
    fetched_at                                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_direito_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_direito_acao_ref
    ON cvm_fre_direito_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_direito_acao IS
    'CVM FRE rights of each share class: tag along, dividends, vote, conversion and redemption (fre_cia_aberta_direito_acao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_endividamento (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    passivo                      NUMERIC,
    indice_endividamento         NUMERIC,
    tipo_indice                  TEXT,
    descricao_outro_indice       TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_endividamento UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_endividamento_ref
    ON cvm_fre_endividamento (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_endividamento IS
    'CVM FRE total liabilities and debt ratios per fiscal year (fre_cia_aberta_endividamento_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_politica_negociacao_cargo (
    cnpj_companhia         TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia        DATE    NOT NULL,
    versao                 INT     NOT NULL CHECK (versao >= 1),
    id_documento           BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia         TEXT,
    id_politica            BIGINT  CHECK (id_politica >= 1),
    cargo_pessoa_vinculada TEXT,
    fetched_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_politica_negociacao_cargo UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_politica_negociacao_cargo_ref
    ON cvm_fre_politica_negociacao_cargo (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_politica_negociacao_cargo IS
    'CVM FRE positions bound by each securities trading policy (fre_cia_aberta_politica_negociacao_cargo_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_historico_emissor (
    cnpj_companhia                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                 DATE    NOT NULL,
    versao                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                  TEXT,
    data_constituicao_emissor       DATE,
    forma_constituicao_emissor      TEXT,
    sigla_pais_constituicao_emissor TEXT,
    pais_constituicao_emissor       TEXT,
    prazo_duracao_emissor           DATE,
    data_registro_emissor           DATE,
    requisicao_registro_emissor     TEXT,
    fetched_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_historico_emissor UNIQUE (cnpj_companhia, id_documento, versao)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_historico_emissor_ref
    ON cvm_fre_historico_emissor (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_historico_emissor IS
    'CVM FRE issuer history: incorporation, country, duration and registration (fre_cia_aberta_historico_emissor_<year>.csv, 2010 to 2023), as filed. One row per document version. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                       INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                TEXT,
    valor_mobiliario              TEXT,
    especie_acao                  TEXT,
    tipo_classe_acao_preferencial TEXT,
    descricao_valor_mobiliario    TEXT,
    quantidade_valor_mobiliario   NUMERIC,
    valor_preco_medio             NUMERIC,
    data_aquisicao                DATE,
    percentual_circulacao         NUMERIC,
    escala_cotacao                TEXT,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio_ref
    ON cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio IS
    'CVM FRE securities held in treasury at the last year end (fre_cia_aberta_valor_mobiliario_tesouraria_ultimo_exercicio_<year>.csv, 2010 to 2016), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_valor_mobiliario_tesouraria_movimentacao (
    cnpj_companhia                                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                                   DATE    NOT NULL,
    versao                                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                                           INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                                    TEXT,
    data_inicio_exercicio_social                      DATE,
    data_fim_exercicio_social                         DATE,
    valor_mobiliario                                  TEXT,
    especie_acao                                      TEXT,
    tipo_classe_acao_preferencial                     TEXT,
    descricao_valor_mobiliario                        TEXT,
    escala_cotacao                                    TEXT,
    quantidade_inicial                                NUMERIC,
    valor_total_inicial                               NUMERIC,
    valor_preco_medio_inicial                         NUMERIC,
    quantidade_adquirida                              NUMERIC,
    valor_total_adquirido                             NUMERIC,
    valor_preco_medio_adquirido                       NUMERIC,
    quantidade_alienada                               NUMERIC,
    valor_total_alienado                              NUMERIC,
    valor_preco_medio_alienado                        NUMERIC,
    quantidade_cancelada                              NUMERIC,
    valor_total_cancelado                             NUMERIC,
    valor_preco_medio_cancelado                       NUMERIC,
    quantidade_final                                  NUMERIC,
    valor_total_final                                 NUMERIC,
    valor_preco_medio_final                           NUMERIC,
    percentual_relacao_valores_mobiliarios_circulacao NUMERIC,
    fetched_at                                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_valor_mobiliario_tesouraria_movimentacao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_valor_mobiliario_tesouraria_movimentacao_ref
    ON cvm_fre_valor_mobiliario_tesouraria_movimentacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_valor_mobiliario_tesouraria_movimentacao IS
    'CVM FRE treasury securities: opening balance, purchases, sales, cancellations and closing balance (fre_cia_aberta_valor_mobiliario_tesouraria_movimentacao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_politica_negociacao (
    cnpj_companhia                     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                    DATE    NOT NULL,
    versao                             INT     NOT NULL CHECK (versao >= 1),
    id_documento                       BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                     TEXT,
    id_politica                        BIGINT  NOT NULL CHECK (id_politica >= 1),
    data_aprovacao                     DATE,
    orgao_aprovacao                    TEXT,
    principais_caracteristicas         TEXT,
    vedacao_procedimentos_fiscalizacao TEXT,
    fetched_at                         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_politica_negociacao UNIQUE (cnpj_companhia, id_documento, versao, id_politica)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_politica_negociacao_ref
    ON cvm_fre_politica_negociacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_politica_negociacao IS
    'CVM FRE securities trading policies: approval, main features and blackout rules (fre_cia_aberta_politica_negociacao_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_politica. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_plano_recompra_classe_acao (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                       INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                TEXT,
    id_plano_recompra             BIGINT  CHECK (id_plano_recompra >= 1),
    especie_acao                  TEXT,
    tipo_classe_acao_preferencial TEXT,
    quantidade_adquirida          NUMERIC,
    escala_cotacao                TEXT,
    quantidade_prevista           NUMERIC,
    valor_preco_medio             NUMERIC,
    percentual_previsto           NUMERIC,
    percentual_adquirido          NUMERIC,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_plano_recompra_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_plano_recompra_classe_acao_ref
    ON cvm_fre_plano_recompra_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_plano_recompra_classe_acao IS
    'CVM FRE share buyback plans per share class: planned and bought (fre_cia_aberta_plano_recompra_classe_acao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_plano_recompra (
    cnpj_companhia                     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                    DATE    NOT NULL,
    versao                             INT     NOT NULL CHECK (versao >= 1),
    id_documento                       BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                     TEXT,
    id_plano_recompra                  BIGINT  NOT NULL CHECK (id_plano_recompra >= 1),
    data_deliberacao                   DATE,
    data_inicio_recompra               DATE,
    data_fim_recompra                  DATE,
    valor_reserva_disponivel_recompra  NUMERIC,
    outras_caracteristicas_importantes TEXT,
    fetched_at                         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_plano_recompra UNIQUE (cnpj_companhia, id_documento, versao, id_plano_recompra)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_plano_recompra_ref
    ON cvm_fre_plano_recompra (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_plano_recompra IS
    'CVM FRE share buyback plans: decision, period and reserves available (fre_cia_aberta_plano_recompra_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_plano_recompra. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_desdobramento (
    cnpj_companhia                                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                                 DATE    NOT NULL,
    versao                                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                                  TEXT,
    id_capital_social_desdobramento                 BIGINT  NOT NULL CHECK (id_capital_social_desdobramento >= 1),
    data_aprovacao                                  DATE,
    tipo_evento                                     TEXT,
    quantidade_acoes_ordinarias_antes_aprovacao     NUMERIC,
    quantidade_acoes_preferenciais_antes_aprovacao  NUMERIC,
    quantidade_total_acoes_antes_aprovacao          NUMERIC,
    quantidade_acoes_ordinarias_depois_aprovacao    NUMERIC,
    quantidade_acoes_preferenciais_depois_aprovacao NUMERIC,
    quantidade_total_acoes_depois_aprovacao         NUMERIC,
    fetched_at                                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_desdobramento UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_desdobramento)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_desdobramento_ref
    ON cvm_fre_capital_social_desdobramento (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_desdobramento IS
    'CVM FRE stock splits, reverse splits and bonus shares: share counts before and after (fre_cia_aberta_capital_social_desdobramento_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_capital_social_desdobramento. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_aumento_classe_acao (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                       INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                TEXT,
    id_capital_social_aumento     BIGINT  CHECK (id_capital_social_aumento >= 1),
    tipo_classe_acao_preferencial TEXT,
    quantidade_acoes              NUMERIC,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_aumento_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_aumento_classe_acao_ref
    ON cvm_fre_capital_social_aumento_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_aumento_classe_acao IS
    'CVM FRE capital increases per preferred share class (fre_cia_aberta_capital_social_aumento_classe_acao_<year>.csv, 2010 to 2022), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_reducao (
    cnpj_companhia                 TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                DATE    NOT NULL,
    versao                         INT     NOT NULL CHECK (versao >= 1),
    id_documento                   BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                 TEXT,
    id_capital_social_reducao      BIGINT  NOT NULL CHECK (id_capital_social_reducao >= 1),
    data_deliberacao               DATE,
    data_reducao                   DATE,
    valor_total_reducao            NUMERIC,
    quantidade_acoes_ordinarias    NUMERIC,
    quantidade_acoes_preferenciais NUMERIC,
    quantidade_total_acoes         NUMERIC,
    reducao_capital_anterior       NUMERIC,
    valor_restituido_por_acao      NUMERIC,
    forma_restituicao              TEXT,
    razao_reducao                  TEXT,
    fetched_at                     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_reducao UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_reducao)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_reducao_ref
    ON cvm_fre_capital_social_reducao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_reducao IS
    'CVM FRE capital reductions: date, amount, shares cancelled and reason (fre_cia_aberta_capital_social_reducao_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_capital_social_reducao. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_desdobramento_classe_acao (
    cnpj_companhia                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                   DATE    NOT NULL,
    versao                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                    TEXT,
    id_capital_social_desdobramento   BIGINT  NOT NULL CHECK (id_capital_social_desdobramento >= 1),
    tipo_classe_acao_preferencial     TEXT    NOT NULL,
    quantidade_acoes_antes_aprovacao  NUMERIC,
    quantidade_acoes_depois_aprovacao NUMERIC,
    fetched_at                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_desdobramento_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_desdobramento, tipo_classe_acao_preferencial)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_desdobramento_classe_acao_ref
    ON cvm_fre_capital_social_desdobramento_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_desdobramento_classe_acao IS
    'CVM FRE stock splits, reverse splits and bonus shares per preferred share class (fre_cia_aberta_capital_social_desdobramento_classe_acao_<year>.csv, 2010 to 2022), as filed. Row key within the document version: id_capital_social_desdobramento, tipo_classe_acao_preferencial. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_reducao_classe_acao (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                TEXT,
    id_capital_social_reducao     BIGINT  NOT NULL CHECK (id_capital_social_reducao >= 1),
    tipo_classe_acao_preferencial TEXT    NOT NULL,
    quantidade_acoes              NUMERIC,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_reducao_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_reducao, tipo_classe_acao_preferencial)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_reducao_classe_acao_ref
    ON cvm_fre_capital_social_reducao_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_reducao_classe_acao IS
    'CVM FRE capital reductions per preferred share class (fre_cia_aberta_capital_social_reducao_classe_acao_<year>.csv, 2010 to 2022), as filed. Row key within the document version: id_capital_social_reducao, tipo_classe_acao_preferencial. Landing table, no client grant.';

ALTER TABLE cvm_fre_participacao_sociedade_valorizacao_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_ativo_intangivel ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_informacao_financeira ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_ativo_imobilizado ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_volume_valor_mobiliario ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_distribuicao_dividendos_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_aumento ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_auditor_responsavel ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_distribuicao_dividendos ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_obrigacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_grupo_economico_reestruturacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_direito_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_endividamento ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_politica_negociacao_cargo ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_historico_emissor ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_valor_mobiliario_tesouraria_movimentacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_politica_negociacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_plano_recompra_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_plano_recompra ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_desdobramento ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_aumento_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_reducao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_desdobramento_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_reducao_classe_acao ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON
    cvm_fre_participacao_sociedade_valorizacao_acao,
    cvm_fre_ativo_intangivel,
    cvm_fre_informacao_financeira,
    cvm_fre_ativo_imobilizado,
    cvm_fre_volume_valor_mobiliario,
    cvm_fre_distribuicao_dividendos_classe_acao,
    cvm_fre_capital_social_aumento,
    cvm_fre_auditor_responsavel,
    cvm_fre_distribuicao_dividendos,
    cvm_fre_obrigacao,
    cvm_fre_grupo_economico_reestruturacao,
    cvm_fre_direito_acao,
    cvm_fre_endividamento,
    cvm_fre_politica_negociacao_cargo,
    cvm_fre_historico_emissor,
    cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio,
    cvm_fre_valor_mobiliario_tesouraria_movimentacao,
    cvm_fre_politica_negociacao,
    cvm_fre_plano_recompra_classe_acao,
    cvm_fre_plano_recompra,
    cvm_fre_capital_social_desdobramento,
    cvm_fre_capital_social_aumento_classe_acao,
    cvm_fre_capital_social_reducao,
    cvm_fre_capital_social_desdobramento_classe_acao,
    cvm_fre_capital_social_reducao_classe_acao
    FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_participacao_sociedade_valorizacao_acao',
        'cvm_fre_ativo_intangivel',
        'cvm_fre_informacao_financeira',
        'cvm_fre_ativo_imobilizado',
        'cvm_fre_volume_valor_mobiliario',
        'cvm_fre_distribuicao_dividendos_classe_acao',
        'cvm_fre_capital_social_aumento',
        'cvm_fre_auditor_responsavel',
        'cvm_fre_distribuicao_dividendos',
        'cvm_fre_obrigacao',
        'cvm_fre_grupo_economico_reestruturacao',
        'cvm_fre_direito_acao',
        'cvm_fre_endividamento',
        'cvm_fre_politica_negociacao_cargo',
        'cvm_fre_historico_emissor',
        'cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio',
        'cvm_fre_valor_mobiliario_tesouraria_movimentacao',
        'cvm_fre_politica_negociacao',
        'cvm_fre_plano_recompra_classe_acao',
        'cvm_fre_plano_recompra',
        'cvm_fre_capital_social_desdobramento',
        'cvm_fre_capital_social_aumento_classe_acao',
        'cvm_fre_capital_social_reducao',
        'cvm_fre_capital_social_desdobramento_classe_acao',
        'cvm_fre_capital_social_reducao_classe_acao'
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

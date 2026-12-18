-- 108_bcb_ifdata.sql — BCB IF.data quarterly bank data (#1456, spec docs/waves/specs/F2.md).
--
-- Three tables, mirrored verbatim into schema.sql (which stays canonical).
-- Idempotent (IF NOT EXISTS + named UNIQUE constraints), self-contained (no
-- dependency on any other migration) and psql-clean: CI applies with
-- -v ON_ERROR_STOP=1. Migrations apply in LEXICAL file order, so this file
-- runs right after 107_fnet_distribution.sql, between 09_ and 10_;
-- nothing here depends on where it lands. The fetch is
-- src/fetchers/bcb_ifdata_fetcher.py, the parse src/parsers/bcb_ifdata.py, the
-- ingest src/pipeline/ingest_ifdata.py (audit entity 'bcb_ifdata', doc_type
-- 'ifdata', one row per quarter).
--
-- bcb_ifdata_institution — IfDataCadastro(AnoMes): the institution register.
--   Grain: (cod_inst, ano_mes). cod_inst is the 8-character code as published.
--   ano_mes is the quarter-end YYYYMM as published (text, never a date).
--   cnpj_instituicao_lider is the 8-digit CNPJ root IF.data gives, never padded
--   to 14 digits and never completed; NULL when IF.data gives none.
CREATE TABLE IF NOT EXISTS bcb_ifdata_institution (
    id                           BIGSERIAL    PRIMARY KEY,
    cod_inst                     TEXT         NOT NULL CHECK (cod_inst ~ '^[A-Z0-9]{8}$'),
    ano_mes                      TEXT         NOT NULL CHECK (ano_mes ~ '^[0-9]{4}(03|06|09|12)$'),
    nome_instituicao             TEXT,
    data_inicio_atividade        INT,
    tcb                          TEXT,
    td                           TEXT,
    tc                           INT,
    segmento_tb                  TEXT,
    atividade                    TEXT,
    uf                           TEXT,
    municipio                    TEXT,
    sr                           TEXT,
    cod_conglomerado_financeiro  TEXT,
    cod_conglomerado_prudencial  TEXT,
    cnpj_instituicao_lider       TEXT         CHECK (cnpj_instituicao_lider ~ '^[0-9]{8}$'),
    situacao                     TEXT,
    fetched_at                   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bcb_ifdata_institution UNIQUE (cod_inst, ano_mes)
);

-- bcb_ifdata_account — the labels of each report column, per quarter.
--   Grain: (ano_mes, tipo_instituicao, relatorio, conta, grupo). nome_relatorio,
--   nome_coluna and descricao_coluna as published; the same on every
--   institution's row of a slice (measured on every slice of 2024Q2), so they
--   live here once instead of on ~800k fact rows per quarter. Kept per quarter
--   because a column's label can change between quarters.
CREATE TABLE IF NOT EXISTS bcb_ifdata_account (
    id                 BIGSERIAL    PRIMARY KEY,
    ano_mes            TEXT         NOT NULL CHECK (ano_mes ~ '^[0-9]{4}(03|06|09|12)$'),
    tipo_instituicao   SMALLINT     NOT NULL CHECK (tipo_instituicao BETWEEN 1 AND 4),
    relatorio          TEXT         NOT NULL CHECK (relatorio ~ '^[0-9]{1,2}$'),
    conta              TEXT         NOT NULL,
    grupo              TEXT,
    nome_relatorio     TEXT,
    nome_coluna        TEXT,
    descricao_coluna   TEXT,
    fetched_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bcb_ifdata_account UNIQUE NULLS NOT DISTINCT
        (ano_mes, tipo_instituicao, relatorio, conta, grupo)
);

-- bcb_ifdata_value — IfDataValores(AnoMes, TipoInstituicao, Relatorio): long fact.
--   Grain: (ano_mes, tipo_instituicao, relatorio, cod_inst, conta, grupo); keys
--   and saldo only, the labels are in bcb_ifdata_account (same key less
--   cod_inst). cod_inst holds institution codes (8 digits) and conglomerate
--   codes ("C" + 7 digits) as published, so there is no foreign key to
--   bcb_ifdata_institution. relatorio is NumeroRelatorio ('1'..'16'). grupo is
--   part of the key because report 2 (Ativo) publishes account 78196 twice per
--   institution, once with no group and once under "Arrendamento Mercantil"
--   (measured 2014Q1 and 2024Q2); NULLS NOT DISTINCT makes the NULL group one
--   key. saldo is NULL when IF.data publishes no value: never 0. No surrogate
--   id and no second index: the key leads with the slice, so its one index also
--   answers "which slices of a quarter are stored".
CREATE TABLE IF NOT EXISTS bcb_ifdata_value (
    ano_mes            TEXT         NOT NULL CHECK (ano_mes ~ '^[0-9]{4}(03|06|09|12)$'),
    tipo_instituicao   SMALLINT     NOT NULL CHECK (tipo_instituicao BETWEEN 1 AND 4),
    relatorio          TEXT         NOT NULL CHECK (relatorio ~ '^[0-9]{1,2}$'),
    cod_inst           TEXT         NOT NULL CHECK (cod_inst ~ '^[A-Z0-9]{8}$'),
    conta              TEXT         NOT NULL,
    grupo              TEXT,
    saldo              NUMERIC,
    CONSTRAINT uq_bcb_ifdata_value UNIQUE NULLS NOT DISTINCT
        (ano_mes, tipo_instituicao, relatorio, cod_inst, conta, grupo)
);

ALTER TABLE bcb_ifdata_institution ENABLE ROW LEVEL SECURITY;
ALTER TABLE bcb_ifdata_value ENABLE ROW LEVEL SECURITY;
ALTER TABLE bcb_ifdata_account ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bcb_ifdata_institution, bcb_ifdata_value, bcb_ifdata_account FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON bcb_ifdata_institution, bcb_ifdata_value, bcb_ifdata_account FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

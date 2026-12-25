-- CVM VLMO (#1457): monthly positions and trades of controllers, directors,
-- board and fiscal council members and related people of listed companies,
-- from CIA_ABERTA/DOC/VLMO (2018 on). Two landing tables, values as filed.
-- Self-contained: it references nothing another migration creates, because
-- migrations apply in lexical order (109_* runs between 09_* and 10_*).
BEGIN;
CREATE TABLE IF NOT EXISTS cvm_vlmo_filing (
    cnpj                  TEXT    NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    data_referencia       DATE    NOT NULL,
    versao                INT     NOT NULL CHECK (versao >= 1),
    nome_companhia        TEXT,
    cd_cvm                TEXT,
    categoria             TEXT,
    tipo                  TEXT,
    data_entrega          DATE,
    tipo_apresentacao     TEXT,
    motivo_reapresentacao TEXT,
    protocolo_entrega     TEXT,
    protocolos_entrega    JSONB,
    link_download         TEXT,
    is_current            BOOLEAN NOT NULL,
    fetched_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_vlmo_filing UNIQUE (cnpj, data_referencia, versao)
);
CREATE INDEX IF NOT EXISTS idx_cvm_vlmo_filing_current
    ON cvm_vlmo_filing (cnpj, data_referencia DESC) WHERE is_current;
COMMENT ON TABLE cvm_vlmo_filing IS
    'CVM VLMO filing index (vlmo_cia_aberta_<year>.csv, 2018 on): one row per monthly insider-holdings filing of a listed company and version, as filed. is_current marks the newest versao of each cnpj and data_referencia; older versions stay. The source repeats a few keys: the last row is kept and every distinct protocol is in protocolos_entrega (a JSON array, source order). No CPF or birth date; a free-text cell holding a CPF-shaped number is stored NULL. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_vlmo_movement (
    cnpj                            TEXT    NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    data_referencia                 DATE    NOT NULL,
    versao                          INT     NOT NULL CHECK (versao >= 1),
    ordinal                         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                  TEXT,
    tipo_empresa                    TEXT,
    empresa                         TEXT,
    tipo_cargo                      TEXT,
    tipo_movimentacao               TEXT,
    descricao_movimentacao          TEXT,
    tipo_operacao                   TEXT,
    tipo_ativo                      TEXT,
    caracteristica_valor_mobiliario TEXT,
    intermediario                   TEXT,
    data_movimentacao               DATE,
    quantidade                      NUMERIC,
    preco_unitario                  NUMERIC,
    volume                          NUMERIC,
    fetched_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_vlmo_movement UNIQUE (cnpj, data_referencia, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_vlmo_movement_ref
    ON cvm_vlmo_movement (data_referencia, cnpj, versao);
COMMENT ON TABLE cvm_vlmo_movement IS
    'CVM VLMO consolidated movements (vlmo_cia_aberta_con_<year>.csv, 2018 on): positions and trades of controllers, directors, board, fiscal council and related people, consolidated by group, every filing version, as filed (quantidade can be negative). The file has no row id: ordinal is the 1-based position of the row within its filing (cnpj, data_referencia, versao) in source order, counted before any dropped row. A re-read filing is replaced whole. Join to cvm_vlmo_filing on (cnpj, data_referencia, versao). Landing table, no client grant.';

ALTER TABLE cvm_vlmo_filing ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_vlmo_movement ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_vlmo_filing, cvm_vlmo_movement FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_vlmo_filing, cvm_vlmo_movement FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;
COMMIT;

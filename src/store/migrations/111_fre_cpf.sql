-- CVM FRE governance (#1470): store the CPF of natural persons, by owner
-- decision (2026-12-18). Birth date stays out: no column holds it.
-- A CPF column holds exactly 11 digits (valid check digits, checked by the
-- ingest; never padded) or NULL. It is TEXT, never a CNPJ (AGENTS.md rule 4).
-- The tables stay landing tables: RLS on (migration 110), no client grant.
-- Sorts after 110_ (which creates the tables) and before 11_.
BEGIN;
ALTER TABLE cvm_fre_administrador
    ADD COLUMN IF NOT EXISTS cpf TEXT CHECK (cpf ~ '^[0-9]{11}$');
ALTER TABLE cvm_fre_posicao_acionaria
    ADD COLUMN IF NOT EXISTS cpf_acionista TEXT CHECK (cpf_acionista ~ '^[0-9]{11}$'),
    ADD COLUMN IF NOT EXISTS cpf_acionista_relacionado TEXT CHECK (cpf_acionista_relacionado ~ '^[0-9]{11}$'),
    ADD COLUMN IF NOT EXISTS cpf_representante_legal TEXT CHECK (cpf_representante_legal ~ '^[0-9]{11}$');
ALTER TABLE cvm_fre_transacao_parte_relacionada
    ADD COLUMN IF NOT EXISTS cpf_parte_relacionada TEXT CHECK (cpf_parte_relacionada ~ '^[0-9]{11}$');
COMMENT ON TABLE cvm_fre_posicao_acionaria IS
    'CVM FRE posição acionária (fre_cia_aberta_posicao_acionaria_<year>.csv, 2010 on): shareholders of listed companies and their positions, one row per ID_Acionista of a document version, as filed. id_acionista_relacionado points one level up the control chain within the document. Each CPF_CNPJ cell is split by person type: a PJ''s CNPJ with valid check digits in cnpj_*, a PF''s CPF with 11 digits and valid check digits in cpf_* (owner decision 2026-12-18, #1470); anything else is NULL. The archive keeps the newest version of each document; older versions stay here. Landing table, no client grant.';
COMMENT ON TABLE cvm_fre_transacao_parte_relacionada IS
    'CVM FRE transações com partes relacionadas (fre_cia_aberta_transacao_parte_relacionada_<year>.csv, 2010 on): related-party transactions of listed companies, as filed. montante_envolvido is a number; saldo_existente, montante_interesse_parte_relacionada and taxa_juros are free text in the source and kept as text. Documento_Parte_Relacionada is split by person type: a PJ''s CNPJ with valid check digits in cnpj_parte_relacionada, a PF''s CPF with 11 digits and valid check digits in cpf_parte_relacionada (owner decision 2026-12-18, #1470). No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';
COMMENT ON TABLE cvm_fre_administrador IS
    'CVM FRE administradores e membros do conselho fiscal (fre_cia_aberta_administrador_membro_conselho_fiscal_<year>.csv, 2010 on): directors, board and fiscal council members of listed companies, as filed. cpf holds the CPF when it has 11 digits and valid check digits (owner decision 2026-12-18, #1470), else NULL; the source birth date is not stored. Names and free text are stored as filed (public in the FRE). No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';
COMMIT;

-- =============================================================================
-- 56_api_banks_insiders_governance.sql
-- Three read functions over the F2 to F4 landing tables (catalog v101, #1459,
-- spec docs/waves/specs/F5.md):
--
--   api.bank_financials(p_id, p_report, p_from, p_to)       BCB IF.data (migration 108)
--   api.insider_trades(p_id, p_from, p_to)                   CVM VLMO (migration 109)
--   api.company_governance(p_id, p_section, p_from, p_to)    CVM FRE governance (110, 111)
--
-- PERSONAL DATA. Migration 111 stores the CPF of natural persons and VLMO
-- stores its free text as published, a CPF in it included (owner decisions
-- 2026-12-18, #1470, #1474). Storing is not serving: this API is public (anon
-- key). No function here returns a cpf column, a birth date, or a free-text
-- column that can carry a CPF as published. Every output column is listed by
-- name, never a whole landing row, so a column added to a landing table later
-- is not served by accident.
--
-- FRE NAMES (catalog v102, #1478, owner decision 2026-12-21). The five name
-- columns are served as filed (acionista, acionista_relacionado,
-- representante_legal, parte_relacionada, nome), each through one filter: a
-- cell holding 11 or more digits in total, wherever they are and whatever
-- separates them, is served as NULL. A CPF has 11 digits, so any CPF in the
-- cell, in any punctuation, is caught; a real name does not carry that many
-- digits. The rule has no separator logic on purpose (#1479 review). It also
-- nulls a cell holding a CNPJ (14 digits). The stored cell is not changed.
-- The filter is a CASE, not a helper function, so it stays in the one SELECT
-- that serves the cell.
--
-- Left out on purpose:
--   VLMO   motivo_reapresentacao, descricao_movimentacao
--   FRE    pay: descricao_outros_fixos, descricao_outros_variaveis, observacao
--          related parties: relacao_emissor, objeto_contrato, saldo_existente,
--          montante_interesse_parte_relacionada, garantia_seguro,
--          duracao_transacao, emprestimo_divida, rescisao,
--          natureza_razao_operacao, taxa_juros, especificacao_posicao_contratual
--          board: outro_cargo_funcao, experiencia_profissional, profissao,
--          complemento_cargo, prazo_mandato
-- Every other TEXT column served is a code or a closed vocabulary (PF / PJ,
-- S / N, the management body, the coded office, country, UF, Credor /
-- Devedor), or a legal entity's CNPJ with valid check digits.
--
-- PRIVILEGES, ROW CAP: 43's. SECURITY DEFINER, empty pinned search_path, every
-- relation schema-qualified; EXECUTE revoked from PUBLIC, granted to anon /
-- authenticated, api_gateway and silo_api. One page plus one row, then
-- api.assert_row_cap REFUSES with 22023 above 1000 rows: narrow p_from / p_to.
-- The landing tables themselves are never granted.
--
-- Ordering: after 19 (api.assert_row_cap, api.company_ref).
-- =============================================================================

BEGIN;
SET statement_timeout = '30s';

DO $guard$
BEGIN
    IF to_regprocedure('api.assert_row_cap(bigint, boolean, text)') IS NULL
       OR to_regprocedure('api.company_ref(text)') IS NULL THEN
        RAISE EXCEPTION '56_api_banks_insiders_governance.sql needs api.assert_row_cap and api.company_ref from 19_api_contract.sql; apply 19 first';
    END IF;
    IF to_regclass('public.bcb_ifdata_value') IS NULL THEN
        RAISE EXCEPTION '56_api_banks_insiders_governance.sql serves bcb_ifdata_*; apply migration 108 first';
    END IF;
    IF to_regclass('public.cvm_vlmo_movement') IS NULL THEN
        RAISE EXCEPTION '56_api_banks_insiders_governance.sql serves cvm_vlmo_*; apply migration 109 first';
    END IF;
    IF to_regclass('public.cvm_fre_administrador') IS NULL THEN
        RAISE EXCEPTION '56_api_banks_insiders_governance.sql serves the FRE governance tables; apply migration 110 first';
    END IF;
END
$guard$;

-- -----------------------------------------------------------------------------
-- api.bank_financials — one institution's IF.data report values, per quarter.
--
-- ID. p_id is an IF.data institution code as published (bcb_ifdata_value.
-- cod_inst): 8 digits for an institution, "C" + 7 digits for a conglomerate.
-- No CNPJ is mapped to a code: nothing in the source states that mapping. An
-- id that matches no stored value returns no rows.
--
-- GRAIN. One row per (quarter, institution type, report, account, group) as
-- IF.data publishes it, value NULL when IF.data gave none, never 0. The labels
-- come from the same quarter's account table. Institution types are never
-- merged. As the fetcher documents them: 1 prudential conglomerates and
-- independent institutions, 2 financial conglomerates and independent
-- institutions, 3 individual institutions, 4 institutions with FX operations.
--
-- READ PATH. The value table's only index is its key, which leads with
-- (ano_mes, tipo_instituicao, relatorio, cod_inst). The read is driven from
-- those keys (every quarter-end month in the window from 2014-03, the four
-- types, the report or all sixteen) so each is an equality probe; a filter on
-- cod_inst alone would read every row of each quarter.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION api.bank_financials(
    p_id     TEXT,                  -- IF.data institution or conglomerate code (8 characters)
    p_report TEXT DEFAULT NULL,     -- IF.data report number '1'..'16'; NULL = every report
    p_from   DATE DEFAULT NULL,     -- first quarter: the quarter that holds this date; NULL = from 2014Q1
    p_to     DATE DEFAULT NULL      -- last quarter: the last quarter that ends on or before this date; NULL = to today
)
RETURNS TABLE (
    cod_inst           TEXT,      -- IF.data institution or conglomerate code, as published
    institution        TEXT,      -- NomeInstituicao from that quarter's register; NULL when the register has no such code
    period             DATE,      -- the quarter's last day
    ano_mes            TEXT,      -- the quarter as IF.data keys it, YYYYMM
    institution_type   SMALLINT,  -- TipoInstituicao 1..4, never merged
    report             TEXT,      -- NumeroRelatorio '1'..'16'
    report_name        TEXT,      -- NomeRelatorio, as published
    account            TEXT,      -- Conta, as published
    account_group      TEXT,      -- Grupo, as published; NULL when none
    column_name        TEXT,      -- NomeColuna, as published
    column_description TEXT,      -- DescricaoColuna, as published
    value              NUMERIC,   -- Saldo as published; NULL when IF.data gave none, never 0
    source             TEXT       -- bcb_ifdata
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
#variable_conflict use_column
DECLARE
    v_code   TEXT := upper(btrim(COALESCE(p_id, '')));
    v_report TEXT := NULLIF(btrim(COALESCE(p_report, '')), '');
    v_lo     DATE := GREATEST(COALESCE(p_from, DATE '2014-01-01'), DATE '2014-01-01');
    v_hi     DATE := COALESCE(p_to, CURRENT_DATE);
BEGIN
    IF v_code = '' THEN
        RAISE EXCEPTION 'bank_financials: p_id is required (an 8-character IF.data institution code)'
            USING ERRCODE = '22023';
    END IF;
    IF v_code !~ '^[A-Z0-9]{8}$' THEN
        RAISE EXCEPTION 'bank_financials: p_id % is not an 8-character IF.data institution code', p_id
            USING ERRCODE = '22023';
    END IF;
    IF v_report IS NOT NULL AND v_report !~ '^([1-9]|1[0-6])$' THEN
        RAISE EXCEPTION 'bank_financials: p_report % is not an IF.data report number (1..16)', p_report
            USING ERRCODE = '22023';
    END IF;
    IF p_from IS NOT NULL AND p_to IS NOT NULL AND p_from > p_to THEN
        RAISE EXCEPTION 'bank_financials: p_from (%) is after p_to (%)', p_from, p_to
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    WITH k AS MATERIALIZED (
        -- Every key prefix the window can hold: quarter-end months from the
        -- quarter of v_lo to the month of v_hi, types 1..4, the report(s).
        SELECT to_char(q, 'YYYYMM') AS ano_mes, t::smallint AS tipo, r.n AS relatorio
        FROM generate_series(date_trunc('quarter', v_lo) + interval '2 months',
                             date_trunc('month', v_hi), interval '3 months') q
        CROSS JOIN generate_series(1, 4) t
        CROSS JOIN LATERAL (
            SELECT x::text AS n FROM generate_series(1, 16) x
            WHERE v_report IS NULL OR x::text = v_report
        ) r
        -- A quarter is in the window only when its last day (the period a row
        -- reports) is on or before v_hi: p_to = March 15 excludes March 31.
        WHERE (q + interval '1 month' - interval '1 day')::date <= v_hi
    ),
    page AS (
        -- One page + one, then assert_row_cap REFUSES (22023). No cursor.
        -- OFFSET 0 keeps the LATERAL from being flattened into one join that
        -- the planner can run as a range scan filtered on cod_inst.
        SELECT v.ano_mes, v.tipo_instituicao, v.relatorio, v.cod_inst,
               v.conta, v.grupo, v.saldo
        FROM k
        CROSS JOIN LATERAL (
            SELECT x.ano_mes, x.tipo_instituicao, x.relatorio, x.cod_inst,
                   x.conta, x.grupo, x.saldo
            FROM public.bcb_ifdata_value x
            WHERE x.ano_mes = k.ano_mes AND x.tipo_instituicao = k.tipo
              AND x.relatorio = k.relatorio AND x.cod_inst = v_code
            OFFSET 0
        ) v
        ORDER BY v.ano_mes DESC, v.tipo_instituicao, v.relatorio::int, v.conta, v.grupo NULLS FIRST
        LIMIT 1001
    )
    SELECT g.cod_inst, i.nome_instituicao,
           (to_date(g.ano_mes, 'YYYYMM') + interval '1 month' - interval '1 day')::date,
           g.ano_mes, g.tipo_instituicao, g.relatorio, a.nome_relatorio,
           g.conta, g.grupo, a.nome_coluna, a.descricao_coluna, g.saldo,
           'bcb_ifdata'::text
    FROM page g
    LEFT JOIN public.bcb_ifdata_account a
           ON a.ano_mes = g.ano_mes AND a.tipo_instituicao = g.tipo_instituicao
          AND a.relatorio = g.relatorio AND a.conta = g.conta
          AND a.grupo IS NOT DISTINCT FROM g.grupo
    LEFT JOIN public.bcb_ifdata_institution i
           ON i.cod_inst = g.cod_inst AND i.ano_mes = g.ano_mes
    WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'bank_financials')
    ORDER BY g.ano_mes DESC, g.tipo_instituicao, g.relatorio::int, g.conta, g.grupo NULLS FIRST
    LIMIT 1000;
END;
$fn$;

REVOKE ALL ON FUNCTION api.bank_financials(TEXT, TEXT, DATE, DATE) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.bank_financials(TEXT, TEXT, DATE, DATE) TO anon, authenticated;
GRANT EXECUTE ON FUNCTION api.bank_financials(TEXT, TEXT, DATE, DATE) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.bank_financials(TEXT, TEXT, DATE, DATE) TO silo_api;

COMMENT ON FUNCTION api.bank_financials(TEXT, TEXT, DATE, DATE) IS
    'One institution''s quarterly BCB IF.data report values from 2014Q1, newest quarter first: one row per quarter, institution type, report, account and group as published, with the report and column labels of that quarter. value is the published saldo, NULL when IF.data gave none, never 0; nothing is derived, ranked or merged across institution types (1 prudential conglomerates and independent institutions, 2 financial conglomerates and independent institutions, 3 individual institutions, 4 institutions with FX operations). p_id is an IF.data code as published: 8 digits for an institution, C + 7 digits for a conglomerate; no CNPJ is mapped to a code; an id with no stored value returns no rows. p_report narrows to one report (1 Resumo .. 16); NULL is every report. p_from includes the quarter that holds it; p_to includes only quarters that end on or before it (NULL = from 2014Q1 / to today). More than 1000 rows RAISES 22023 (never trimmed): narrow the quarters or pick one report.';

-- -----------------------------------------------------------------------------
-- api.insider_trades — one listed company's VLMO positions and trades.
--
-- WHAT A ROW IS. One row of CVM's consolidated VLMO form (vlmo_cia_aberta_con):
-- a balance or a trade of a group (controllers, directors, board, fiscal
-- council, related people), consolidated by group as CVM publishes it. Nobody
-- is identified: the form has no person column.
--
-- VERSIONS. The current version of each reference month (cvm_vlmo_filing.
-- is_current, the newest versao stored), which is NOT point-in-time.
--
-- COMPANY. p_id resolves as api.financials resolves it (api.company_ref): a
-- ticker through CVM's FCA map, a 14-digit CNPJ or a CVM code, never a name.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION api.insider_trades(
    p_id   TEXT,                  -- ticker (FCA map, active listings), 14-digit CNPJ or CVM code
    p_from DATE DEFAULT NULL,     -- first reference month; NULL = no lower bound
    p_to   DATE DEFAULT NULL      -- last reference month, inclusive; NULL = no upper bound
)
RETURNS TABLE (
    cd_cvm             TEXT,      -- CVM code of the company
    cnpj               TEXT,      -- the company's CNPJ
    company            TEXT,      -- cia_company's registered name
    reference_date     DATE,      -- the form's reference month (first day), not a trade date
    version            INT,       -- the current (newest stored) versao of that month
    delivered_on       DATE,      -- data_entrega of that version
    presentation_type  TEXT,      -- tipo_apresentacao, as filed
    ordinal            INT,       -- the row's 1-based position within its filing, source order
    group_type         TEXT,      -- tipo_empresa, as filed
    group_company      TEXT,      -- empresa, as filed
    insider_group      TEXT,      -- tipo_cargo: controller, board, directors, fiscal council, ...
    movement_type      TEXT,      -- tipo_movimentacao, as filed
    operation          TEXT,      -- tipo_operacao, as filed
    asset_type         TEXT,      -- tipo_ativo, as filed
    security_detail    TEXT,      -- caracteristica_valor_mobiliario, as filed
    intermediary       TEXT,      -- intermediario, as filed
    trade_date         DATE,      -- data_movimentacao; NULL on a balance row
    quantity           NUMERIC,   -- as filed, can be negative (lent or sold options)
    unit_price         NUMERIC,   -- as filed; NULL on a balance row
    volume             NUMERIC,   -- as filed; NULL on a balance row
    source             TEXT       -- cvm_vlmo
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
#variable_conflict use_column
DECLARE
    v_id TEXT := NULLIF(btrim(COALESCE(p_id, '')), '');
BEGIN
    IF v_id IS NULL THEN
        RAISE EXCEPTION 'insider_trades: p_id is required (a ticker, a 14-digit CNPJ or a CVM code)'
            USING ERRCODE = '22023';
    END IF;
    IF p_from IS NOT NULL AND p_to IS NOT NULL AND p_from > p_to THEN
        RAISE EXCEPTION 'insider_trades: p_from (%) is after p_to (%)', p_from, p_to
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    WITH ref AS (
        SELECT r.cd_cvm, r.cnpj, r.company FROM api.company_ref(v_id) r
    ),
    -- One page + one, then assert_row_cap REFUSES (22023). No cursor.
    page AS (
        SELECT m.data_referencia, m.versao, f.data_entrega, f.tipo_apresentacao,
               m.ordinal, m.tipo_empresa, m.empresa, m.tipo_cargo,
               m.tipo_movimentacao, m.tipo_operacao, m.tipo_ativo,
               m.caracteristica_valor_mobiliario, m.intermediario,
               m.data_movimentacao, m.quantidade, m.preco_unitario, m.volume
        FROM public.cvm_vlmo_filing f
        JOIN public.cvm_vlmo_movement m
          ON m.cnpj = f.cnpj AND m.data_referencia = f.data_referencia AND m.versao = f.versao
        WHERE f.cnpj = (SELECT ref.cnpj FROM ref)
          AND f.is_current
          AND (p_from IS NULL OR f.data_referencia >= p_from)
          AND (p_to   IS NULL OR f.data_referencia <= p_to)
        ORDER BY m.data_referencia DESC, m.ordinal
        LIMIT 1001
    )
    SELECT ref.cd_cvm, ref.cnpj, ref.company, g.data_referencia, g.versao,
           g.data_entrega, g.tipo_apresentacao, g.ordinal, g.tipo_empresa,
           g.empresa, g.tipo_cargo, g.tipo_movimentacao, g.tipo_operacao,
           g.tipo_ativo, g.caracteristica_valor_mobiliario, g.intermediario,
           g.data_movimentacao, g.quantidade, g.preco_unitario, g.volume,
           'cvm_vlmo'::text
    FROM page g CROSS JOIN ref
    WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'insider_trades')
    ORDER BY g.data_referencia DESC, g.ordinal
    LIMIT 1000;
END;
$fn$;

REVOKE ALL ON FUNCTION api.insider_trades(TEXT, DATE, DATE) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.insider_trades(TEXT, DATE, DATE) TO anon, authenticated;
GRANT EXECUTE ON FUNCTION api.insider_trades(TEXT, DATE, DATE) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.insider_trades(TEXT, DATE, DATE) TO silo_api;

COMMENT ON FUNCTION api.insider_trades(TEXT, DATE, DATE) IS
    'One listed company''s CVM VLMO form (2018 on), newest reference month first: the monthly positions and trades of its controllers, directors, board, fiscal council and related people, CONSOLIDATED BY GROUP as CVM publishes it (insider_group says which group), so no person is identified. One row per row of the current version of each month (the newest versao stored, which is NOT point-in-time), in filing order (ordinal). quantity can be negative (lent or sold options); a balance row has no trade_date, unit_price or volume, and those are NULL, not zero. The form''s free-text description and re-filing reason are not served. p_id is required and resolves as api.financials resolves it (ticker through CVM''s FCA map, 14-digit CNPJ or CVM code, never a name); an id that resolves to nothing returns no rows. p_from / p_to bound the reference month (NULL = no bound). More than 1000 rows RAISES 22023 (never trimmed): narrow the months.';

-- -----------------------------------------------------------------------------
-- api.company_governance — one listed company's FRE governance sections.
--
-- SECTIONS (p_section, required): shareholders (posição acionária), pay
-- (remuneração total por órgão), related_party (transações com partes
-- relacionadas), board (administradores e conselho fiscal). One call reads
-- one section. The output is one row shape for all four: the columns a
-- section does not file are NULL on its rows, which means "not this section",
-- never a blank. `section` says which you have.
--
-- VERSIONS. The newest stored versao of each reference date, which is NOT
-- point-in-time; reference_date is not a filing date.
--
-- COMPANY. p_id resolves through api.company_ref, as api.debt_issues.
-- -----------------------------------------------------------------------------
-- v102 (#1478) added three output columns (name, related_name,
-- legal_representative_name); CREATE OR REPLACE cannot change a RETURNS TABLE,
-- so the old function is dropped first (same transaction). The REVOKE and
-- GRANTs below restore its privileges.
DROP FUNCTION IF EXISTS api.company_governance(TEXT, TEXT, DATE, DATE);
CREATE OR REPLACE FUNCTION api.company_governance(
    p_id      TEXT,                  -- ticker (FCA map, active listings), 14-digit CNPJ or CVM code
    p_section TEXT,                  -- shareholders | pay | related_party | board
    p_from    DATE DEFAULT NULL,     -- first FRE reference date; NULL = no lower bound
    p_to      DATE DEFAULT NULL      -- last FRE reference date, inclusive; NULL = no upper bound
)
RETURNS TABLE (
    cd_cvm                    TEXT,     -- CVM code of the company
    cnpj                      TEXT,     -- the company's CNPJ
    company                   TEXT,     -- cia_company's registered name
    section                   TEXT,     -- shareholders | pay | related_party | board
    reference_date            DATE,     -- the FRE's reference date, not a filing date
    version                   INT,      -- the newest versao held for the date
    document_id               BIGINT,   -- ID_Documento of that version
    row_key                   BIGINT,   -- shareholders: ID_Acionista; others: 1-based row position in the document
    name                      TEXT,     -- shareholders: Acionista; related_party: Parte_Relacionada; board: Nome; as filed, NULL when the cell holds 11 or more digits
    person_type               TEXT,     -- shareholders, related_party: PF / PJ as filed
    party_cnpj                TEXT,     -- shareholders, related_party: a legal entity's CNPJ (valid check digits), else NULL
    related_row_key           BIGINT,   -- shareholders: ID_Acionista_Relacionado, one level up the control chain
    related_name              TEXT,     -- shareholders: Acionista_Relacionado as filed, NULL when the cell holds 11 or more digits
    related_person_type       TEXT,     -- shareholders: PF / PJ as filed
    related_cnpj              TEXT,     -- shareholders: a legal entity's CNPJ, else NULL
    ordinary_shares           NUMERIC,  -- shareholders, as filed
    ordinary_pct              NUMERIC,  -- shareholders, percent as filed
    preferred_shares          NUMERIC,  -- shareholders, as filed
    preferred_pct             NUMERIC,  -- shareholders, percent as filed
    total_shares              NUMERIC,  -- shareholders, as filed
    total_pct                 NUMERIC,  -- shareholders, percent as filed
    nationality               TEXT,     -- shareholders: country, as filed
    state                     TEXT,     -- shareholders: Sigla_UF
    resident_abroad           TEXT,     -- shareholders: S / N as filed
    legal_representative_name TEXT,     -- shareholders: Representante_Legal as filed, NULL when the cell holds 11 or more digits
    legal_representative_type TEXT,     -- shareholders: PF / PJ as filed
    legal_representative_cnpj TEXT,     -- shareholders: a legal entity's CNPJ, else NULL
    capital_composition_date  DATE,     -- shareholders
    last_change_date          DATE,     -- shareholders
    controlling_shareholder   TEXT,     -- shareholders: S / N as filed
    shareholder_agreement     TEXT,     -- shareholders: Participante_Acordo_Acionistas, S / N as filed
    body                      TEXT,     -- pay, board: Orgao_Administracao, as filed
    fiscal_year_start         DATE,     -- pay
    fiscal_year_end           DATE,     -- pay
    company_total_pay         NUMERIC,  -- pay: the company total, repeated on each row of a year
    members                   NUMERIC,  -- pay, as filed (can be fractional: a yearly average)
    body_total_pay            NUMERIC,  -- pay, BRL
    paid_members              NUMERIC,  -- pay
    salary                    NUMERIC,  -- pay, BRL
    benefits                  NUMERIC,  -- pay, BRL
    committee_fees            NUMERIC,  -- pay, BRL
    other_fixed               NUMERIC,  -- pay, BRL
    bonus                     NUMERIC,  -- pay, BRL
    profit_sharing            NUMERIC,  -- pay, BRL
    meeting_fees              NUMERIC,  -- pay, BRL
    other_variable            NUMERIC,  -- pay, BRL
    commissions               NUMERIC,  -- pay, BRL
    post_employment           NUMERIC,  -- pay, BRL
    termination               NUMERIC,  -- pay, BRL
    share_based               NUMERIC,  -- pay, BRL
    transaction_date          DATE,     -- related_party
    amount                    NUMERIC,  -- related_party: Montante_Envolvido, BRL as filed
    issuer_position           TEXT,     -- related_party: Posicao_Contratual_Emissor (Credor, Devedor, ...) as filed
    office                    TEXT,     -- board: Cargo_Eletivo_Ocupado, coded as filed
    election_date             DATE,     -- board
    inauguration_date         DATE,     -- board: Data_Posse
    first_term_start          DATE,     -- board
    elected_by_controller     TEXT,     -- board: S / N as filed
    consecutive_terms         NUMERIC,  -- board, as filed
    meeting_attendance_pct    NUMERIC,  -- board, percent as filed
    source                    TEXT      -- cvm_fre
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
#variable_conflict use_column
DECLARE
    v_id      TEXT := NULLIF(btrim(COALESCE(p_id, '')), '');
    v_section TEXT := lower(btrim(COALESCE(p_section, '')));
    v_cnpj    TEXT;
    v_cd_cvm  TEXT;
    v_company TEXT;
BEGIN
    IF v_id IS NULL THEN
        RAISE EXCEPTION 'company_governance: p_id is required (a ticker, a 14-digit CNPJ or a CVM code)'
            USING ERRCODE = '22023';
    END IF;
    IF v_section NOT IN ('shareholders', 'pay', 'related_party', 'board') THEN
        RAISE EXCEPTION 'company_governance: p_section must be shareholders, pay, related_party or board (got %)', p_section
            USING ERRCODE = '22023';
    END IF;
    IF p_from IS NOT NULL AND p_to IS NOT NULL AND p_from > p_to THEN
        RAISE EXCEPTION 'company_governance: p_from (%) is after p_to (%)', p_from, p_to
            USING ERRCODE = '22023';
    END IF;

    SELECT r.cnpj, r.cd_cvm, r.company INTO v_cnpj, v_cd_cvm, v_company
    FROM api.company_ref(v_id) r;
    IF v_cnpj IS NULL THEN
        RETURN;
    END IF;

    IF v_section = 'shareholders' THEN
        RETURN QUERY
        WITH newest AS (
            SELECT t.data_referencia, max(t.versao) AS versao
            FROM public.cvm_fre_posicao_acionaria t
            WHERE t.cnpj_companhia = v_cnpj
              AND (p_from IS NULL OR t.data_referencia >= p_from)
              AND (p_to   IS NULL OR t.data_referencia <= p_to)
            GROUP BY t.data_referencia
        ),
        page AS (
            SELECT t.data_referencia, t.versao, t.id_documento, t.id_acionista, t.acionista, t.tipo_pessoa_acionista, t.cnpj_acionista, t.id_acionista_relacionado, t.acionista_relacionado, t.tipo_pessoa_acionista_relacionado, t.cnpj_acionista_relacionado, t.qt_acao_ordinaria, t.pct_acao_ordinaria, t.qt_acao_preferencial, t.pct_acao_preferencial, t.qt_total_acoes, t.pct_total_acoes, t.nacionalidade, t.sigla_uf, t.residente_exterior, t.representante_legal, t.tipo_pessoa_representante_legal, t.cnpj_representante_legal, t.data_composicao_capital_social, t.data_ultima_alteracao, t.acionista_controlador, t.participante_acordo_acionistas
            FROM public.cvm_fre_posicao_acionaria t
            JOIN newest n ON n.data_referencia = t.data_referencia AND n.versao = t.versao
            WHERE t.cnpj_companhia = v_cnpj
            ORDER BY t.data_referencia DESC, t.id_documento, t.id_acionista
            LIMIT 1001
        )
        SELECT v_cd_cvm, v_cnpj, v_company, 'shareholders'::text,
               g.data_referencia, g.versao, g.id_documento,
               g.id_acionista,
               CASE WHEN length(regexp_replace(g.acionista, '\D', '', 'g')) >= 11 THEN NULL ELSE g.acionista END,
               g.tipo_pessoa_acionista,
               g.cnpj_acionista,
               g.id_acionista_relacionado,
               CASE WHEN length(regexp_replace(g.acionista_relacionado, '\D', '', 'g')) >= 11 THEN NULL ELSE g.acionista_relacionado END,
               g.tipo_pessoa_acionista_relacionado,
               g.cnpj_acionista_relacionado,
               g.qt_acao_ordinaria,
               g.pct_acao_ordinaria,
               g.qt_acao_preferencial,
               g.pct_acao_preferencial,
               g.qt_total_acoes,
               g.pct_total_acoes,
               g.nacionalidade,
               g.sigla_uf,
               g.residente_exterior,
               CASE WHEN length(regexp_replace(g.representante_legal, '\D', '', 'g')) >= 11 THEN NULL ELSE g.representante_legal END,
               g.tipo_pessoa_representante_legal,
               g.cnpj_representante_legal,
               g.data_composicao_capital_social,
               g.data_ultima_alteracao,
               g.acionista_controlador,
               g.participante_acordo_acionistas,
               NULL::text,
               NULL::date,
               NULL::date,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::date,
               NULL::numeric,
               NULL::text,
               NULL::text,
               NULL::date,
               NULL::date,
               NULL::date,
               NULL::text,
               NULL::numeric,
               NULL::numeric,
               'cvm_fre'::text
        FROM page g
        WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'company_governance')
        ORDER BY g.data_referencia DESC, g.id_documento, g.id_acionista
        LIMIT 1000;
    ELSIF v_section = 'pay' THEN
        RETURN QUERY
        WITH newest AS (
            SELECT t.data_referencia, max(t.versao) AS versao
            FROM public.cvm_fre_remuneracao_orgao t
            WHERE t.cnpj_companhia = v_cnpj
              AND (p_from IS NULL OR t.data_referencia >= p_from)
              AND (p_to   IS NULL OR t.data_referencia <= p_to)
            GROUP BY t.data_referencia
        ),
        page AS (
            SELECT t.data_referencia, t.versao, t.id_documento, t.ordinal, t.orgao_administracao, t.data_inicio_exercicio_social, t.data_fim_exercicio_social, t.total_remuneracao, t.numero_membros, t.total_remuneracao_orgao, t.numero_membros_remunerados, t.salario, t.beneficios_diretos_indiretos, t.participacoes_comites, t.outros_valores_fixos, t.bonus, t.participacao_resultados, t.participacao_reunioes, t.outros_valores_variaveis, t.comissoes, t.pos_emprego, t.cessacao_cargo, t.baseada_acoes
            FROM public.cvm_fre_remuneracao_orgao t
            JOIN newest n ON n.data_referencia = t.data_referencia AND n.versao = t.versao
            WHERE t.cnpj_companhia = v_cnpj
            ORDER BY t.data_referencia DESC, t.id_documento, t.ordinal
            LIMIT 1001
        )
        SELECT v_cd_cvm, v_cnpj, v_company, 'pay'::text,
               g.data_referencia, g.versao, g.id_documento,
               g.ordinal::bigint,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::bigint,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::date,
               NULL::date,
               NULL::text,
               NULL::text,
               g.orgao_administracao,
               g.data_inicio_exercicio_social,
               g.data_fim_exercicio_social,
               g.total_remuneracao,
               g.numero_membros,
               g.total_remuneracao_orgao,
               g.numero_membros_remunerados,
               g.salario,
               g.beneficios_diretos_indiretos,
               g.participacoes_comites,
               g.outros_valores_fixos,
               g.bonus,
               g.participacao_resultados,
               g.participacao_reunioes,
               g.outros_valores_variaveis,
               g.comissoes,
               g.pos_emprego,
               g.cessacao_cargo,
               g.baseada_acoes,
               NULL::date,
               NULL::numeric,
               NULL::text,
               NULL::text,
               NULL::date,
               NULL::date,
               NULL::date,
               NULL::text,
               NULL::numeric,
               NULL::numeric,
               'cvm_fre'::text
        FROM page g
        WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'company_governance')
        ORDER BY g.data_referencia DESC, g.id_documento, g.ordinal
        LIMIT 1000;
    ELSIF v_section = 'related_party' THEN
        RETURN QUERY
        WITH newest AS (
            SELECT t.data_referencia, max(t.versao) AS versao
            FROM public.cvm_fre_transacao_parte_relacionada t
            WHERE t.cnpj_companhia = v_cnpj
              AND (p_from IS NULL OR t.data_referencia >= p_from)
              AND (p_to   IS NULL OR t.data_referencia <= p_to)
            GROUP BY t.data_referencia
        ),
        page AS (
            SELECT t.data_referencia, t.versao, t.id_documento, t.ordinal, t.parte_relacionada, t.tipo_pessoa, t.cnpj_parte_relacionada, t.data_transacao, t.montante_envolvido, t.posicao_contratual_emissor
            FROM public.cvm_fre_transacao_parte_relacionada t
            JOIN newest n ON n.data_referencia = t.data_referencia AND n.versao = t.versao
            WHERE t.cnpj_companhia = v_cnpj
            ORDER BY t.data_referencia DESC, t.id_documento, t.ordinal
            LIMIT 1001
        )
        SELECT v_cd_cvm, v_cnpj, v_company, 'related_party'::text,
               g.data_referencia, g.versao, g.id_documento,
               g.ordinal::bigint,
               CASE WHEN length(regexp_replace(g.parte_relacionada, '\D', '', 'g')) >= 11 THEN NULL ELSE g.parte_relacionada END,
               g.tipo_pessoa,
               g.cnpj_parte_relacionada,
               NULL::bigint,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::date,
               NULL::date,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::date,
               NULL::date,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               g.data_transacao,
               g.montante_envolvido,
               g.posicao_contratual_emissor,
               NULL::text,
               NULL::date,
               NULL::date,
               NULL::date,
               NULL::text,
               NULL::numeric,
               NULL::numeric,
               'cvm_fre'::text
        FROM page g
        WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'company_governance')
        ORDER BY g.data_referencia DESC, g.id_documento, g.ordinal
        LIMIT 1000;
    ELSE  -- board
        RETURN QUERY
        WITH newest AS (
            SELECT t.data_referencia, max(t.versao) AS versao
            FROM public.cvm_fre_administrador t
            WHERE t.cnpj_companhia = v_cnpj
              AND (p_from IS NULL OR t.data_referencia >= p_from)
              AND (p_to   IS NULL OR t.data_referencia <= p_to)
            GROUP BY t.data_referencia
        ),
        page AS (
            SELECT t.data_referencia, t.versao, t.id_documento, t.ordinal, t.nome, t.orgao_administracao, t.cargo_eletivo_ocupado, t.data_eleicao, t.data_posse, t.data_inicio_primeiro_mandato, t.eleito_controlador, t.numero_mandatos_consecutivos, t.pct_participacao_reunioes
            FROM public.cvm_fre_administrador t
            JOIN newest n ON n.data_referencia = t.data_referencia AND n.versao = t.versao
            WHERE t.cnpj_companhia = v_cnpj
            ORDER BY t.data_referencia DESC, t.id_documento, t.ordinal
            LIMIT 1001
        )
        SELECT v_cd_cvm, v_cnpj, v_company, 'board'::text,
               g.data_referencia, g.versao, g.id_documento,
               g.ordinal::bigint,
               CASE WHEN length(regexp_replace(g.nome, '\D', '', 'g')) >= 11 THEN NULL ELSE g.nome END,
               NULL::text,
               NULL::text,
               NULL::bigint,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::text,
               NULL::date,
               NULL::date,
               NULL::text,
               NULL::text,
               g.orgao_administracao,
               NULL::date,
               NULL::date,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::numeric,
               NULL::date,
               NULL::numeric,
               NULL::text,
               g.cargo_eletivo_ocupado,
               g.data_eleicao,
               g.data_posse,
               g.data_inicio_primeiro_mandato,
               g.eleito_controlador,
               g.numero_mandatos_consecutivos,
               g.pct_participacao_reunioes,
               'cvm_fre'::text
        FROM page g
        WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'company_governance')
        ORDER BY g.data_referencia DESC, g.id_documento, g.ordinal
        LIMIT 1000;
    END IF;
END;
$fn$;

REVOKE ALL ON FUNCTION api.company_governance(TEXT, TEXT, DATE, DATE) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.company_governance(TEXT, TEXT, DATE, DATE) TO anon, authenticated;
GRANT EXECUTE ON FUNCTION api.company_governance(TEXT, TEXT, DATE, DATE) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.company_governance(TEXT, TEXT, DATE, DATE) TO silo_api;

COMMENT ON FUNCTION api.company_governance(TEXT, TEXT, DATE, DATE) IS
    'One listed company''s CVM FRE governance, yearly from 2010, one section per call (p_section, required): shareholders (positions, percentages and the control chain by row key; a legal entity''s CNPJ only), pay (total pay per management body and fiscal year, BRL as filed; company_total_pay repeats the company total on each row of a year), related_party (person type, a legal entity''s CNPJ only, date, amount, issuer''s contractual position) or board (body, coded office, dates, terms and attendance of directors, board and fiscal council members). Names are served as filed in name (shareholder, related party or board member), related_name and legal_representative_name, except that a name cell holding 11 or more digits in total (a CPF in any punctuation, or a CNPJ) is NULL. No CPF, birth date or free text is served: every other text column is a code or a closed vocabulary. One row shape for all four sections: a column the section does not file is NULL on its rows (not a blank), and section says which you have. The newest stored version of each reference date is served, which is NOT point-in-time; reference_date is not a filing date. Older FRE versions are kept only where SILO stored them. p_id is required and resolves as api.financials resolves it (ticker through CVM''s FCA map, 14-digit CNPJ or CVM code, never a name); an id that resolves to nothing returns no rows. p_from / p_to bound the reference date (NULL = no bound). Newest reference date first. More than 1000 rows RAISES 22023 (never trimmed): narrow the dates.';

COMMIT;

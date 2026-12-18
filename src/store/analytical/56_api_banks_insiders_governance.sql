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
-- is not served by accident. Left out on purpose:
--   VLMO   motivo_reapresentacao, descricao_movimentacao
--   FRE    pay: descricao_outros_fixos, descricao_outros_variaveis, observacao
--          related parties: relacao_emissor, objeto_contrato, saldo_existente,
--          montante_interesse_parte_relacionada, garantia_seguro,
--          duracao_transacao, emprestimo_divida, rescisao,
--          natureza_razao_operacao, taxa_juros, especificacao_posicao_contratual
--          board: outro_cargo_funcao, experiencia_profissional
-- Names (directors, shareholders, related parties, legal representatives) are
-- served as filed: they are public in the FRE.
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
-- ID. p_id is an IF.data institution code as published: 8 characters, digits
-- for an individual institution or "C" + 7 digits for a conglomerate. IF.data
-- codes an individual institution by its 8-digit CNPJ root (CodInst equals
-- CnpjInstituicaoLider on the register), so a 14-digit CNPJ, punctuation
-- allowed, is read as its first 8 digits. A conglomerate is reached only by
-- its C code. An id that matches no stored value returns no rows.
--
-- GRAIN. One row per (quarter, institution type, report, account, group) as
-- IF.data publishes it, value NULL when IF.data gave none, never 0. The labels
-- come from the same quarter's account table. Institution types are never
-- merged: tipo 1 and 2 are the prudential and financial conglomerates, 3 the
-- individual institutions, 4 the FX institutions (as IF.data numbers them).
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION api.bank_financials(
    p_id     TEXT,                  -- IF.data institution code (8 characters), or a 14-digit CNPJ
    p_report TEXT DEFAULT NULL,     -- IF.data report number '1'..'16'; NULL = every report
    p_from   DATE DEFAULT NULL,     -- first quarter (its month); NULL = no lower bound
    p_to     DATE DEFAULT NULL      -- last quarter (its month), inclusive; NULL = no upper bound
)
RETURNS TABLE (
    cod_inst           TEXT,      -- IF.data institution or conglomerate code, as published
    institution        TEXT,      -- NomeInstituicao from that quarter's register; NULL for a conglomerate code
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
    v_raw    TEXT := upper(btrim(COALESCE(p_id, '')));
    v_digits TEXT := regexp_replace(COALESCE(p_id, ''), '[^0-9]', '', 'g');
    v_code   TEXT;
    v_report TEXT := NULLIF(btrim(COALESCE(p_report, '')), '');
    v_lo     TEXT := to_char(p_from, 'YYYYMM');
    v_hi     TEXT := to_char(p_to, 'YYYYMM');
BEGIN
    IF v_raw = '' THEN
        RAISE EXCEPTION 'bank_financials: p_id is required (an IF.data institution code or a 14-digit CNPJ)'
            USING ERRCODE = '22023';
    END IF;
    IF v_raw ~ '^[A-Z0-9]{8}$' THEN
        v_code := v_raw;
    ELSIF length(v_digits) = 14 AND v_raw ~ '^[0-9./ -]+$' THEN
        v_code := left(v_digits, 8);
    ELSE
        RAISE EXCEPTION 'bank_financials: p_id % is neither an 8-character IF.data code nor a 14-digit CNPJ', p_id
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
    WITH page AS (
        -- One page + one, then assert_row_cap REFUSES (22023). No cursor.
        SELECT v.ano_mes, v.tipo_instituicao, v.relatorio, v.cod_inst,
               v.conta, v.grupo, v.saldo
        FROM public.bcb_ifdata_value v
        WHERE v.cod_inst = v_code
          AND (v_report IS NULL OR v.relatorio = v_report)
          AND (v_lo IS NULL OR v.ano_mes >= v_lo)
          AND (v_hi IS NULL OR v.ano_mes <= v_hi)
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
    'One bank''s quarterly BCB IF.data report values from 2014Q1, newest quarter first: one row per quarter, institution type, report, account and group as published, with the report and column labels of that quarter. value is the published saldo, NULL when IF.data gave none, never 0; nothing is derived, ranked or merged across institution types (1 and 2 conglomerates, 3 individual institutions, 4 FX institutions). p_id is an 8-character IF.data code (digits for an individual institution, which IF.data codes by its CNPJ root, or C + 7 digits for a conglomerate) or a 14-digit CNPJ, read as its 8-digit root; a conglomerate is reached only by its C code; an id with no stored value returns no rows. p_report narrows to one report (1 Resumo .. 16); NULL is every report. p_from / p_to bound the quarter by its month (NULL = no bound). More than 1000 rows RAISES 22023 (never trimmed): narrow the quarters or pick one report.';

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
CREATE OR REPLACE FUNCTION api.company_governance(
    p_id      TEXT,                  -- ticker (FCA map, active listings), 14-digit CNPJ or CVM code
    p_section TEXT,                  -- shareholders | pay | related_party | board
    p_from    DATE DEFAULT NULL,     -- first FRE reference date; NULL = no lower bound
    p_to      DATE DEFAULT NULL      -- last FRE reference date, inclusive; NULL = no upper bound
)
RETURNS TABLE (
    cd_cvm                        TEXT,     -- CVM code of the company
    cnpj                          TEXT,     -- the company's CNPJ
    company                       TEXT,     -- cia_company's registered name
    section                       TEXT,     -- shareholders | pay | related_party | board
    reference_date                DATE,     -- the FRE's reference date, not a filing date
    version                       INT,      -- the newest versao held for the date
    document_id                   BIGINT,   -- ID_Documento of that version
    row_key                       BIGINT,   -- shareholders: ID_Acionista; others: 1-based row position in the document
    name                          TEXT,     -- shareholders: Acionista; related_party: Parte_Relacionada; board: Nome; as filed
    person_type                   TEXT,     -- shareholders, related_party: PF / PJ as filed
    party_cnpj                    TEXT,     -- shareholders, related_party: a legal entity's CNPJ (valid check digits), else NULL
    related_row_key               BIGINT,   -- shareholders: ID_Acionista_Relacionado, one level up the control chain
    related_name                  TEXT,     -- shareholders: Acionista_Relacionado
    related_person_type           TEXT,     -- shareholders
    related_cnpj                  TEXT,     -- shareholders: a legal entity's CNPJ, else NULL
    ordinary_shares               NUMERIC,  -- shareholders, as filed
    ordinary_pct                  NUMERIC,  -- shareholders, percent as filed
    preferred_shares              NUMERIC,  -- shareholders, as filed
    preferred_pct                 NUMERIC,  -- shareholders, percent as filed
    total_shares                  NUMERIC,  -- shareholders, as filed
    total_pct                     NUMERIC,  -- shareholders, percent as filed
    nationality                   TEXT,     -- shareholders
    state                         TEXT,     -- shareholders: Sigla_UF
    resident_abroad               TEXT,     -- shareholders, as filed
    legal_representative          TEXT,     -- shareholders: Representante_Legal, as filed
    legal_representative_type     TEXT,     -- shareholders: PF / PJ as filed
    legal_representative_cnpj     TEXT,     -- shareholders: a legal entity's CNPJ, else NULL
    capital_composition_date      DATE,     -- shareholders
    last_change_date              DATE,     -- shareholders
    controlling_shareholder       TEXT,     -- shareholders, as filed
    shareholder_agreement         TEXT,     -- shareholders: Participante_Acordo_Acionistas, as filed
    body                          TEXT,     -- pay, board: Orgao_Administracao, as filed
    fiscal_year_start             DATE,     -- pay
    fiscal_year_end               DATE,     -- pay
    company_total_pay             NUMERIC,  -- pay: the company total, repeated on each row of a year
    members                       NUMERIC,  -- pay, as filed (can be fractional: a yearly average)
    body_total_pay                NUMERIC,  -- pay, BRL
    paid_members                  NUMERIC,  -- pay
    salary                        NUMERIC,  -- pay, BRL
    benefits                      NUMERIC,  -- pay, BRL
    committee_fees                NUMERIC,  -- pay, BRL
    other_fixed                   NUMERIC,  -- pay, BRL
    bonus                         NUMERIC,  -- pay, BRL
    profit_sharing                NUMERIC,  -- pay, BRL
    meeting_fees                  NUMERIC,  -- pay, BRL
    other_variable                NUMERIC,  -- pay, BRL
    commissions                   NUMERIC,  -- pay, BRL
    post_employment               NUMERIC,  -- pay, BRL
    termination                   NUMERIC,  -- pay, BRL
    share_based                   NUMERIC,  -- pay, BRL
    transaction_date              DATE,     -- related_party
    amount                        NUMERIC,  -- related_party: Montante_Envolvido, BRL as filed
    issuer_position               TEXT,     -- related_party: Posicao_Contratual_Emissor, as filed
    profession                    TEXT,     -- board, as filed
    office                        TEXT,     -- board: Cargo_Eletivo_Ocupado, as filed
    office_detail                 TEXT,     -- board: Complemento_Cargo_Eletivo_Ocupado, as filed
    election_date                 DATE,     -- board
    inauguration_date             DATE,     -- board: Data_Posse
    first_term_start              DATE,     -- board
    term                          TEXT,     -- board: Prazo_Mandato, as filed
    elected_by_controller         TEXT,     -- board, as filed
    consecutive_terms             NUMERIC,  -- board, as filed
    meeting_attendance_pct        NUMERIC,  -- board, percent as filed
    source                        TEXT      -- cvm_fre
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
            SELECT t.data_referencia, t.versao, t.id_documento, t.id_acionista,
                   t.acionista, t.tipo_pessoa_acionista, t.cnpj_acionista,
                   t.id_acionista_relacionado, t.acionista_relacionado,
                   t.tipo_pessoa_acionista_relacionado, t.cnpj_acionista_relacionado,
                   t.qt_acao_ordinaria, t.pct_acao_ordinaria, t.qt_acao_preferencial,
                   t.pct_acao_preferencial, t.qt_total_acoes, t.pct_total_acoes,
                   t.nacionalidade, t.sigla_uf, t.residente_exterior,
                   t.representante_legal, t.tipo_pessoa_representante_legal,
                   t.cnpj_representante_legal, t.data_composicao_capital_social,
                   t.data_ultima_alteracao, t.acionista_controlador,
                   t.participante_acordo_acionistas
            FROM public.cvm_fre_posicao_acionaria t
            JOIN newest n ON n.data_referencia = t.data_referencia AND n.versao = t.versao
            WHERE t.cnpj_companhia = v_cnpj
            ORDER BY t.data_referencia DESC, t.id_documento, t.id_acionista
            LIMIT 1001
        )
        SELECT v_cd_cvm, v_cnpj, v_company, 'shareholders'::text,
               g.data_referencia, g.versao, g.id_documento, g.id_acionista,
               g.acionista, g.tipo_pessoa_acionista, g.cnpj_acionista,
               g.id_acionista_relacionado, g.acionista_relacionado,
               g.tipo_pessoa_acionista_relacionado, g.cnpj_acionista_relacionado,
               g.qt_acao_ordinaria, g.pct_acao_ordinaria, g.qt_acao_preferencial,
               g.pct_acao_preferencial, g.qt_total_acoes, g.pct_total_acoes,
               g.nacionalidade, g.sigla_uf, g.residente_exterior,
               g.representante_legal, g.tipo_pessoa_representante_legal,
               g.cnpj_representante_legal, g.data_composicao_capital_social,
               g.data_ultima_alteracao, g.acionista_controlador,
               g.participante_acordo_acionistas,
               NULL::text, NULL::date, NULL::date, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric,
               NULL::date, NULL::numeric, NULL::text,
               NULL::text, NULL::text, NULL::text, NULL::date, NULL::date,
               NULL::date, NULL::text, NULL::text, NULL::numeric, NULL::numeric,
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
            SELECT t.data_referencia, t.versao, t.id_documento, t.ordinal,
                   t.orgao_administracao, t.data_inicio_exercicio_social,
                   t.data_fim_exercicio_social, t.total_remuneracao,
                   t.numero_membros, t.total_remuneracao_orgao,
                   t.numero_membros_remunerados, t.salario,
                   t.beneficios_diretos_indiretos, t.participacoes_comites,
                   t.outros_valores_fixos, t.bonus, t.participacao_resultados,
                   t.participacao_reunioes, t.outros_valores_variaveis,
                   t.comissoes, t.pos_emprego, t.cessacao_cargo, t.baseada_acoes
            FROM public.cvm_fre_remuneracao_orgao t
            JOIN newest n ON n.data_referencia = t.data_referencia AND n.versao = t.versao
            WHERE t.cnpj_companhia = v_cnpj
            ORDER BY t.data_referencia DESC, t.id_documento, t.ordinal
            LIMIT 1001
        )
        SELECT v_cd_cvm, v_cnpj, v_company, 'pay'::text,
               g.data_referencia, g.versao, g.id_documento, g.ordinal::bigint,
               NULL::text, NULL::text, NULL::text,
               NULL::bigint, NULL::text, NULL::text, NULL::text,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::text, NULL::text, NULL::text,
               NULL::text, NULL::text, NULL::text, NULL::date, NULL::date,
               NULL::text, NULL::text,
               g.orgao_administracao, g.data_inicio_exercicio_social,
               g.data_fim_exercicio_social, g.total_remuneracao,
               g.numero_membros, g.total_remuneracao_orgao,
               g.numero_membros_remunerados, g.salario,
               g.beneficios_diretos_indiretos, g.participacoes_comites,
               g.outros_valores_fixos, g.bonus, g.participacao_resultados,
               g.participacao_reunioes, g.outros_valores_variaveis,
               g.comissoes, g.pos_emprego, g.cessacao_cargo, g.baseada_acoes,
               NULL::date, NULL::numeric, NULL::text,
               NULL::text, NULL::text, NULL::text, NULL::date, NULL::date,
               NULL::date, NULL::text, NULL::text, NULL::numeric, NULL::numeric,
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
            SELECT t.data_referencia, t.versao, t.id_documento, t.ordinal,
                   t.parte_relacionada, t.tipo_pessoa, t.cnpj_parte_relacionada,
                   t.data_transacao, t.montante_envolvido, t.posicao_contratual_emissor
            FROM public.cvm_fre_transacao_parte_relacionada t
            JOIN newest n ON n.data_referencia = t.data_referencia AND n.versao = t.versao
            WHERE t.cnpj_companhia = v_cnpj
            ORDER BY t.data_referencia DESC, t.id_documento, t.ordinal
            LIMIT 1001
        )
        SELECT v_cd_cvm, v_cnpj, v_company, 'related_party'::text,
               g.data_referencia, g.versao, g.id_documento, g.ordinal::bigint,
               g.parte_relacionada, g.tipo_pessoa, g.cnpj_parte_relacionada,
               NULL::bigint, NULL::text, NULL::text, NULL::text,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::text, NULL::text, NULL::text,
               NULL::text, NULL::text, NULL::text, NULL::date, NULL::date,
               NULL::text, NULL::text,
               NULL::text, NULL::date, NULL::date, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric,
               g.data_transacao, g.montante_envolvido, g.posicao_contratual_emissor,
               NULL::text, NULL::text, NULL::text, NULL::date, NULL::date,
               NULL::date, NULL::text, NULL::text, NULL::numeric, NULL::numeric,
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
            SELECT t.data_referencia, t.versao, t.id_documento, t.ordinal,
                   t.nome, t.orgao_administracao, t.profissao,
                   t.cargo_eletivo_ocupado, t.complemento_cargo, t.data_eleicao,
                   t.data_posse, t.data_inicio_primeiro_mandato, t.prazo_mandato,
                   t.eleito_controlador, t.numero_mandatos_consecutivos,
                   t.pct_participacao_reunioes
            FROM public.cvm_fre_administrador t
            JOIN newest n ON n.data_referencia = t.data_referencia AND n.versao = t.versao
            WHERE t.cnpj_companhia = v_cnpj
            ORDER BY t.data_referencia DESC, t.id_documento, t.ordinal
            LIMIT 1001
        )
        SELECT v_cd_cvm, v_cnpj, v_company, 'board'::text,
               g.data_referencia, g.versao, g.id_documento, g.ordinal::bigint,
               g.nome, NULL::text, NULL::text,
               NULL::bigint, NULL::text, NULL::text, NULL::text,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::text, NULL::text, NULL::text,
               NULL::text, NULL::text, NULL::text, NULL::date, NULL::date,
               NULL::text, NULL::text,
               g.orgao_administracao, NULL::date, NULL::date, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric, NULL::numeric, NULL::numeric,
               NULL::numeric, NULL::numeric,
               NULL::date, NULL::numeric, NULL::text,
               g.profissao, g.cargo_eletivo_ocupado, g.complemento_cargo,
               g.data_eleicao, g.data_posse, g.data_inicio_primeiro_mandato,
               g.prazo_mandato, g.eleito_controlador,
               g.numero_mandatos_consecutivos, g.pct_participacao_reunioes,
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
    'One listed company''s CVM FRE governance, yearly from 2010, one section per call (p_section, required): shareholders (positions and the control chain, a legal entity''s CNPJ only), pay (total pay per management body and fiscal year, BRL as filed; company_total_pay repeats the company total on each row of a year), related_party (counterparty, person type, a legal entity''s CNPJ only, date, amount, issuer''s contractual position) or board (directors, board and fiscal council members, as filed). Names are served as filed (public in the FRE); no CPF, no birth date and none of the narrative free-text columns are served. One row shape for all four sections: a column the section does not file is NULL on its rows (not a blank), and section says which you have. The newest stored version of each reference date is served, which is NOT point-in-time; reference_date is not a filing date. Older FRE versions are kept only where SILO stored them. p_id is required and resolves as api.financials resolves it (ticker through CVM''s FCA map, 14-digit CNPJ or CVM code, never a name); an id that resolves to nothing returns no rows. p_from / p_to bound the reference date (NULL = no bound). Newest reference date first. More than 1000 rows RAISES 22023 (never trimmed): narrow the dates.';

COMMIT;

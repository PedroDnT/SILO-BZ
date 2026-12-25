-- Executed checks for api.share_counts and api.free_float
-- (41_api_share_counts.sql, catalog v86, #1161; unit evidence v94, #1284;
-- BIGINT holders_corporate v95, #1292). The Python tests pin the SQL
-- text; this proves the functions DO the right thing on rows. A synthetic
-- company (CVM code 99901), inside a transaction that is rolled back:
--
--   psql "$POSTGRES_URL" -v ON_ERROR_STOP=1 -f tests/sql/share_counts_behaviour.sql

BEGIN;

INSERT INTO cia_company (cd_cvm, cnpj_cia, denom_cia, raw)
VALUES ('99901', '11222333000181', 'SHRA SA', '{}');

-- An active listing: the FCA map plus 5 recent sessions on the tape.
INSERT INTO cia_ticker (cnpj_cia, data_refer, versao, codneg, raw)
VALUES ('11222333000181', '2026-01-01', 1, 'SHRA3', '{}');
INSERT INTO b3_cotahist
    (codneg, trade_date, tpmerc, codbdi, especi, preco_fechamento, fator_cotacao, negocios, isin, raw)
SELECT 'SHRA3', CURRENT_DATE - k, '010', '02', 'ON NM', 10, 1, 5, 'BRSHRAACNOR1', '{}'
FROM generate_series(1, 6) k;

-- Quarterly counts: 2025-03-31 refiled (version 2 wins); a DFP year end.
INSERT INTO cia_share_count
    (cnpj_cia, doc_type, dt_refer, versao, qt_ordin, qt_pref, qt_total,
     qt_ordin_tesouro, qt_pref_tesouro, qt_total_tesouro)
VALUES
    ('11222333000181', 'itr', '2025-03-31', 1, 100, 50, 150, 1, 0, 1),
    ('11222333000181', 'itr', '2025-03-31', 2, 110, 50, 160, 2, 0, 2),
    ('11222333000181', 'dfp', '2024-12-31', 1, 100, 50, 150, NULL, NULL, NULL);

-- FRE capital: 2015 version 3 wins over 1; two Integralizado rows in v3,
-- the newest approval wins; the other capital types are never served.
INSERT INTO cia_fre_capital
    (cnpj_cia, data_refer, versao, id_capital_social, tipo_capital, dt_autorizacao,
     qt_ordin, qt_pref, qt_total)
VALUES
    ('11222333000181', '2015-01-01', 1, 'a1', 'Capital Integralizado', '2014-01-01', 70, 30, 100),
    ('11222333000181', '2015-01-01', 3, 'b1', 'Capital Integralizado', '2013-01-01', 75, 30, 105),
    ('11222333000181', '2015-01-01', 3, 'b2', 'Capital Integralizado', '2014-06-01', 80, 30, 110),
    ('11222333000181', '2015-01-01', 3, 'b3', 'Capital Autorizado',    '2014-06-01', 500, 0, 500),
    ('11222333000181', '2016-01-01', 1, 'c1', 'Capital Emitido',       '2015-06-01', 90, 30, 120);

-- FRE free float: 2025 refiled (version 2 wins).
INSERT INTO cia_fre_free_float
    (cnpj_cia, data_refer, versao, n_acionistas_pf, n_acionistas_pj, n_acionistas_inst,
     qt_ordin_circ, pct_ordin_circ, qt_pref_circ, pct_pref_circ, qt_total_circ,
     pct_total_circ, dt_ultima_assembleia)
VALUES
    ('11222333000181', '2025-12-31', 1, 10, 2, 1, 40, 40.0, 20, 40.0, 60, 40.0, '2025-04-30'),
    ('11222333000181', '2025-12-31', 2, 11, 2, 1, 44, 40.0, 20, 40.0, 64, 40.0, '2025-04-30'),
    ('11222333000181', '2015-01-01', 1, 5, 1, 0, 30, 42.857143, NULL, NULL, 30, 30.0, NULL),
    -- #1292: a 2010 FRE files a shareholder count above INT; stored and served as filed.
    ('11222333000181', '2010-01-01', 3, 0, 203934060011, 0, 0, 0.0, 0, 0.0, 0, 0.0, '2010-03-31');

DO $$
DECLARE
    r RECORD;
    n INT;
BEGIN
    -- Newest version per period; FRE Integralizado only; newest first.
    SELECT count(*) INTO n FROM api.share_counts('11222333000181');
    IF n <> 3 THEN RAISE EXCEPTION 'share_counts: expected 3 rows, got %', n; END IF;

    SELECT * INTO r FROM api.share_counts('11222333000181') LIMIT 1;
    IF r.reference_date <> '2025-03-31' OR r.version <> 2 OR r.shares_total <> 160
       OR r.treasury_total <> 2 OR r.source <> 'cvm_itr' OR r.cd_cvm <> '99901' THEN
        RAISE EXCEPTION 'share_counts: newest quarter wrong: %', r;
    END IF;

    SELECT * INTO r FROM api.share_counts('11222333000181') WHERE source = 'cvm_fre';
    IF r.reference_date <> '2015-01-01' OR r.version <> 3 OR r.shares_total <> 110
       OR r.treasury_total IS NOT NULL THEN
        RAISE EXCEPTION 'share_counts: FRE row wrong: %', r;
    END IF;

    -- A DFP NULL treasury stays NULL.
    SELECT * INTO r FROM api.share_counts('11222333000181') WHERE source = 'cvm_dfp';
    IF r.treasury_total IS NOT NULL OR r.shares_total <> 150 THEN
        RAISE EXCEPTION 'share_counts: DFP row wrong: %', r;
    END IF;

    -- Ticker and CVM code resolve to the same company; the window bounds.
    SELECT count(*) INTO n FROM api.share_counts('SHRA3');
    IF n <> 3 THEN RAISE EXCEPTION 'share_counts: ticker gave % rows', n; END IF;
    SELECT count(*) INTO n FROM api.share_counts('99901', '2020-01-01', '2024-12-31');
    IF n <> 1 THEN RAISE EXCEPTION 'share_counts: window gave % rows', n; END IF;

    -- An unknown id returns no rows.
    SELECT count(*) INTO n FROM api.share_counts('ZZZZ3');
    IF n <> 0 THEN RAISE EXCEPTION 'share_counts: unknown id gave % rows', n; END IF;

    -- free_float: newest version per date, newest first, NULL stays NULL.
    SELECT count(*) INTO n FROM api.free_float('SHRA3');
    IF n <> 3 THEN RAISE EXCEPTION 'free_float: expected 3 rows, got %', n; END IF;
    SELECT * INTO r FROM api.free_float('SHRA3') WHERE reference_date = '2010-01-01';
    IF r.holders_corporate IS DISTINCT FROM 203934060011 THEN
        RAISE EXCEPTION 'free_float: the 2010 count above INT was not served as filed: %', r;
    END IF;
    SELECT * INTO r FROM api.free_float('SHRA3') LIMIT 1;
    IF r.reference_date <> '2025-12-31' OR r.version <> 2 OR r.float_total <> 64
       OR r.holders_individual <> 11 OR r.float_total_pct <> 40.0 OR r.source <> 'cvm_fre' THEN
        RAISE EXCEPTION 'free_float: newest row wrong: %', r;
    END IF;
    SELECT * INTO r FROM api.free_float('SHRA3') WHERE reference_date = '2015-01-01';
    IF r.float_pn IS NOT NULL OR r.last_meeting_date IS NOT NULL THEN
        RAISE EXCEPTION 'free_float: NULL was filled: %', r;
    END IF;

    -- Refusals.
    BEGIN
        PERFORM api.share_counts('');
        RAISE EXCEPTION 'share_counts: empty p_id was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    BEGIN
        PERFORM api.free_float(NULL);
        RAISE EXCEPTION 'free_float: NULL p_id was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    BEGIN
        PERFORM api.share_counts('SHRA3', '2026-03-05', '2026-03-01');
        RAISE EXCEPTION 'share_counts: p_from after p_to was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    BEGIN
        PERFORM api.free_float('SHRA3', '2026-03-05', '2026-03-01');
        RAISE EXCEPTION 'free_float: p_from after p_to was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;

    RAISE NOTICE 'share_counts and free_float OK';
END $$;

-- unit_evidence / unit_basis (#1284, catalog v94). A second synthetic company
-- (CVM code 99902). Its FRE has two 2025 reference dates: the newest
-- (2025-12-31, 1,000,000 shares) is the 2025 reference, not 2025-01-01.
-- CVM lists a second code for the same CNPJ (99903); the 2025-09-30 accounts
-- sit under it, and the evidence must still read them when 99902 is asked.
INSERT INTO cia_company (cd_cvm, cnpj_cia, denom_cia, raw)
VALUES ('99902', '11444777000161', 'UNIT SA', '{}'),
       ('99903', '11444777000161', 'UNIT SA', '{}');
INSERT INTO cia_fre_capital
    (cnpj_cia, data_refer, versao, id_capital_social, tipo_capital, dt_autorizacao,
     qt_ordin, qt_pref, qt_total)
VALUES
    ('11444777000161', '2025-01-01', 1, 'u1', 'Capital Integralizado', '2024-06-01', 5000000, 0, 5000000),
    ('11444777000161', '2025-12-31', 1, 'u2', 'Capital Integralizado', '2025-06-01', 1000000, 0, 1000000),
    ('11444777000161', '2026-12-31', 1, 'u3', 'Capital Integralizado', '2026-06-01', 1000000, 0, 1000000);
INSERT INTO cia_share_count (cnpj_cia, doc_type, dt_refer, versao, qt_total)
VALUES
    ('11444777000161', 'itr', '2025-03-31', 1, 1000000),  -- FRE 1x, no EPS: shares
    ('11444777000161', 'itr', '2025-06-30', 1, 1000),     -- FRE 1/1000x, EPS agrees: thousands
    ('11444777000161', 'itr', '2025-09-30', 1, 1000000),  -- FRE 1x, EPS fits neither: NULL
    ('11444777000161', 'dfp', '2025-12-31', 1, 1000),     -- FRE 1/1000x, EPS says shares: NULL
    ('11444777000161', 'dfp', '2024-12-31', 1, 1000000),  -- no 2024 FRE: NULL
    ('11444777000161', 'itr', '2026-03-31', 1, 3000000);  -- FRE 3x, fits neither: NULL
-- Net income (reais) and basic EPS. 2025-06-30: the consolidated pair agrees
-- (2,000,000 / 2.00 = 1,000,000 shares); the individual pair would say
-- otherwise, and consolidated comes first.
INSERT INTO cia_account
    (cd_cvm, cnpj_cia, doc_type, grupo, escopo, dt_refer, ordem_exerc, dt_ini_exerc,
     cd_conta, vl_conta, versao)
VALUES
    -- 2025-03-31: only a NEWER version (2) of the accounts than the served
    -- count (1); its EPS would veto, but a different version never judges.
    ('99902', '11444777000161', 'itr', 'DRE', 'con', '2025-03-31', 'ÚLTIMO', '2025-01-01', '3.11', 2000000, 2),
    ('99902', '11444777000161', 'itr', 'DRE', 'con', '2025-03-31', 'ÚLTIMO', '2025-01-01', '3.99.01.01', 2000, 2),
    ('99902', '11444777000161', 'itr', 'DRE', 'con', '2025-06-30', 'ÚLTIMO', '2025-01-01', '3.11', 2000000, 1),
    ('99902', '11444777000161', 'itr', 'DRE', 'con', '2025-06-30', 'ÚLTIMO', '2025-01-01', '3.99.01.01', 2.00, 1),
    ('99902', '11444777000161', 'itr', 'DRE', 'ind', '2025-06-30', 'ÚLTIMO', '2025-01-01', '3.11', 2000000, 1),
    ('99902', '11444777000161', 'itr', 'DRE', 'ind', '2025-06-30', 'ÚLTIMO', '2025-01-01', '3.99.01.01', 2000, 1),
    ('99903', '11444777000161', 'itr', 'DRE', 'con', '2025-09-30', 'ÚLTIMO', '2025-01-01', '3.11', 2000000, 1),
    ('99903', '11444777000161', 'itr', 'DRE', 'con', '2025-09-30', 'ÚLTIMO', '2025-01-01', '3.99.01.01', 2000, 1),
    ('99902', '11444777000161', 'dfp', 'DRE', 'con', '2025-12-31', 'ÚLTIMO', '2025-01-01', '3.11', 2000000, 1),
    ('99902', '11444777000161', 'dfp', 'DRE', 'con', '2025-12-31', 'ÚLTIMO', '2025-01-01', '3.99', 2000, 1);

DO $$
DECLARE
    r RECORD;
BEGIN
    SELECT * INTO r FROM api.share_counts('99902') WHERE reference_date = '2025-03-31';
    IF r.unit_evidence IS DISTINCT FROM 'shares' OR r.unit_basis IS DISTINCT FROM 'fre_match'
       OR r.shares_total <> 1000000 THEN
        RAISE EXCEPTION 'unit: FRE match without EPS wrong: %', r;
    END IF;
    SELECT * INTO r FROM api.share_counts('99902') WHERE reference_date = '2025-06-30';
    IF r.unit_evidence IS DISTINCT FROM 'thousands' OR r.unit_basis IS DISTINCT FROM 'fre_match;eps_agrees'
       OR r.shares_total <> 1000 THEN
        RAISE EXCEPTION 'unit: thousands (never rescaled) wrong: %', r;
    END IF;
    SELECT * INTO r FROM api.share_counts('99902') WHERE reference_date = '2025-09-30';
    IF r.unit_evidence IS NOT NULL OR r.unit_basis IS NOT NULL THEN
        RAISE EXCEPTION 'unit: EPS fitting neither unit did not veto: %', r;
    END IF;
    SELECT * INTO r FROM api.share_counts('99903') WHERE reference_date = '2025-09-30';
    IF r.unit_evidence IS NOT NULL THEN
        RAISE EXCEPTION 'unit: the second CVM code changed the evidence: %', r;
    END IF;
    SELECT * INTO r FROM api.share_counts('99902') WHERE reference_date = '2025-12-31' AND source = 'cvm_dfp';
    IF r.unit_evidence IS NOT NULL OR r.unit_basis IS NOT NULL THEN
        RAISE EXCEPTION 'unit: EPS contradicting the FRE did not veto: %', r;
    END IF;
    SELECT * INTO r FROM api.share_counts('99902') WHERE reference_date = '2024-12-31';
    IF r.unit_evidence IS NOT NULL OR r.unit_basis IS NOT NULL THEN
        RAISE EXCEPTION 'unit: no same-year FRE was guessed: %', r;
    END IF;
    SELECT * INTO r FROM api.share_counts('99902') WHERE reference_date = '2026-03-31';
    IF r.unit_evidence IS NOT NULL OR r.unit_basis IS NOT NULL THEN
        RAISE EXCEPTION 'unit: FRE mismatch was guessed: %', r;
    END IF;
    IF EXISTS (SELECT 1 FROM api.share_counts('99902')
               WHERE source = 'cvm_fre' AND (unit_evidence IS NOT NULL OR unit_basis IS NOT NULL)) THEN
        RAISE EXCEPTION 'unit: a cvm_fre row carries unit evidence';
    END IF;
    -- The window does not change a row's unit: the 2025 FRE (2025-12-31) is
    -- outside this window and still decides.
    SELECT * INTO r FROM api.share_counts('99902', '2025-03-01', '2025-06-30') WHERE reference_date = '2025-03-31';
    IF r.unit_evidence IS DISTINCT FROM 'shares' THEN
        RAISE EXCEPTION 'unit: changed with the window: %', r;
    END IF;
    -- The first company has no same-year FRE at all: every unit is NULL.
    IF EXISTS (SELECT 1 FROM api.share_counts('11222333000181') WHERE unit_evidence IS NOT NULL) THEN
        RAISE EXCEPTION 'unit: 99901 has no same-year FRE but got a unit';
    END IF;
    RAISE NOTICE 'share_counts unit evidence OK';
END $$;

-- The page edge refuses (22023) instead of trimming.
INSERT INTO cia_share_count (cnpj_cia, doc_type, dt_refer, versao, qt_total)
SELECT '11222333000181', 'itr', DATE '1900-01-01' + k, 1, 1
FROM generate_series(1, 1000) k;
INSERT INTO cia_fre_free_float (cnpj_cia, data_refer, versao, qt_total_circ)
SELECT '11222333000181', DATE '1900-01-01' + k, 1, 1
FROM generate_series(1, 1000) k;
DO $$
BEGIN
    BEGIN
        PERFORM api.share_counts('SHRA3');
        RAISE EXCEPTION 'share_counts: more than 1000 rows were not refused';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    BEGIN
        PERFORM api.free_float('SHRA3');
        RAISE EXCEPTION 'free_float: more than 1000 rows were not refused';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
END $$;

-- api_gateway (anonymous v2) can call both.
SET LOCAL ROLE api_gateway;
SELECT count(*) FROM api.share_counts('SHRA3', '2025-01-01', '2025-12-31');
SELECT count(*) FROM api.free_float('SHRA3', '2025-01-01', '2025-12-31');
RESET ROLE;

ROLLBACK;

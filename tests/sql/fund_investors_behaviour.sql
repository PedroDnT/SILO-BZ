-- Executed checks for api.fund_investors (47_api_fund_investors.sql, catalog
-- v92, #1090). tests/test_fund_investors_contract.py pins the SQL text; this
-- proves the function DOES the right thing on rows. Synthetic funds, inside a
-- transaction that is rolled back:
--
--   psql "$POSTGRES_URL" -v ON_ERROR_STOP=1 -f tests/sql/fund_investors_behaviour.sql

BEGIN;

-- Fund A, three months:
--   2025-01-31  typed columns (the normal row), with a filed 0 and a blank;
--   2024-12-31  legacy: typed NULL, valid raw values ('12,5' is a comma decimal);
--   2024-11-30  legacy: typed NULL, INVALID raw values, which must read NULL.
-- Fund B, one month, to prove the CNPJ filter.
INSERT INTO cvm_fi_perfil
    (cnpj, period, tp_fundo, raw,
     nr_cotst_pf_varejo, nr_cotst_pf_pb, nr_cotst_banco, nr_cotst_outro,
     pr_pl_cotst_pf_varejo, pr_pl_cotst_pf_pb, pr_pl_cotst_banco,
     pr_patrim_liq_maior_cotst)
VALUES
    ('11222333000181', '2025-01-31', 'CLASSES - FIF',
     '{"NR_COTST_INVNR": "777", "PR_PL_COTST_INVNR": "9.9"}',
     1500, 20, 0, NULL,
     80.5, 19.5, 0, 0),
    ('11222333000181', '2024-12-31', 'FI',
     '{"NR_COTST_PF_VAREJO": "1400", "NR_COTST_PF_PB": "18",
       "PR_PL_COTST_PF_VAREJO": "87,5", "PR_PL_COTST_PF_PB": "12.5",
       "PR_PATRIM_LIQ_MAIOR_COTST": "3,25"}',
     NULL, NULL, NULL, NULL,
     NULL, NULL, NULL, NULL),
    ('11222333000181', '2024-11-30', 'FI',
     '{"NR_COTST_PF_VAREJO": "-5", "NR_COTST_PF_PB": "1e3", "NR_COTST_BANCO": "",
       "NR_COTST_OUTRO": "1234567890123456",
       "PR_PL_COTST_PF_VAREJO": "N/A", "PR_PL_COTST_PF_PB": "-1.0",
       "PR_PL_COTST_BANCO": "1.2.3", "PR_PATRIM_LIQ_MAIOR_COTST": " 4"}',
     NULL, NULL, NULL, NULL,
     NULL, NULL, NULL, NULL),
    ('99888777000166', '2025-01-31', 'CLASSES - FIF', '{}',
     3, NULL, NULL, NULL,
     100, NULL, NULL, 100);

DO $$
DECLARE
    r RECORD;
    n INT;
BEGIN
    -- One fund's months, oldest first; punctuation in the CNPJ is stripped.
    SELECT count(*) INTO n FROM api.fund_investors('11.222.333/0001-81');
    IF n IS DISTINCT FROM 3 THEN RAISE EXCEPTION 'fund_investors: expected 3 rows, got %', n; END IF;
    SELECT * INTO r FROM api.fund_investors('11222333000181') LIMIT 1;
    IF r.period IS DISTINCT FROM '2024-11-30' OR r.cnpj IS DISTINCT FROM '11222333000181' THEN
        RAISE EXCEPTION 'fund_investors: not oldest first: %', r;
    END IF;
    SELECT count(*) INTO n FROM api.fund_investors('11222333000181') WHERE cnpj <> '11222333000181';
    IF n IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'fund_investors: another fund leaked in'; END IF;

    -- Typed values as filed; a filed 0 stays 0, a blank stays NULL.
    SELECT * INTO r FROM api.fund_investors('11222333000181') WHERE period = '2025-01-31';
    IF r.holders_pf_varejo IS DISTINCT FROM 1500 OR r.holders_pf_pb IS DISTINCT FROM 20 OR r.holders_banco IS DISTINCT FROM 0
       OR r.pl_pct_pf_varejo IS DISTINCT FROM 80.5 OR r.pl_pct_pf_pb IS DISTINCT FROM 19.5 OR r.pl_pct_banco IS DISTINCT FROM 0
       OR r.largest_holder_pl_pct IS DISTINCT FROM 0 OR r.fund_type IS DISTINCT FROM 'CLASSES - FIF' THEN
        RAISE EXCEPTION 'fund_investors: typed values not as filed: %', r;
    END IF;
    IF r.holders_outro IS NOT NULL OR r.holders_eapc IS NOT NULL OR r.pl_pct_outro IS NOT NULL THEN
        RAISE EXCEPTION 'fund_investors: a blank became a value: %', r;
    END IF;
    -- The typed column wins: raw is read only where the typed value is NULL,
    -- and this row's raw INVNR (left by an older map) fills a NULL typed column.
    IF r.holders_invnr IS DISTINCT FROM 777 OR r.pl_pct_invnr IS DISTINCT FROM 9.9 THEN
        RAISE EXCEPTION 'fund_investors: typed-then-raw read wrong: %', r;
    END IF;

    -- Legacy row: validated raw values, comma decimal read as a decimal point.
    SELECT * INTO r FROM api.fund_investors('11222333000181') WHERE period = '2024-12-31';
    IF r.holders_pf_varejo IS DISTINCT FROM 1400 OR r.holders_pf_pb IS DISTINCT FROM 18
       OR r.pl_pct_pf_varejo IS DISTINCT FROM 87.5 OR r.pl_pct_pf_pb IS DISTINCT FROM 12.5
       OR r.largest_holder_pl_pct IS DISTINCT FROM 3.25 THEN
        RAISE EXCEPTION 'fund_investors: raw fallback wrong: %', r;
    END IF;
    IF r.holders_banco IS NOT NULL OR r.pl_pct_banco IS NOT NULL THEN
        RAISE EXCEPTION 'fund_investors: an absent raw key became a value: %', r;
    END IF;

    -- Invalid raw text is NULL, never coerced (no zero, no guess).
    SELECT * INTO r FROM api.fund_investors('11222333000181') WHERE period = '2024-11-30';
    IF r.holders_pf_varejo IS NOT NULL OR r.holders_pf_pb IS NOT NULL
       OR r.holders_banco IS NOT NULL OR r.holders_outro IS NOT NULL
       OR r.pl_pct_pf_varejo IS NOT NULL OR r.pl_pct_pf_pb IS NOT NULL
       OR r.pl_pct_banco IS NOT NULL OR r.largest_holder_pl_pct IS NOT NULL THEN
        RAISE EXCEPTION 'fund_investors: invalid raw was coerced: %', r;
    END IF;

    -- The window bounds period, both ends inclusive.
    SELECT count(*) INTO n FROM api.fund_investors('11222333000181', '2024-12-31', '2025-01-31');
    IF n IS DISTINCT FROM 2 THEN RAISE EXCEPTION 'fund_investors: window gave % rows', n; END IF;
    SELECT count(*) INTO n FROM api.fund_investors('11222333000181', '2025-01-01');
    IF n IS DISTINCT FROM 1 THEN RAISE EXCEPTION 'fund_investors: open upper bound gave % rows', n; END IF;
    SELECT count(*) INTO n FROM api.fund_investors('11222333000181', NULL, '2024-11-30');
    IF n IS DISTINCT FROM 1 THEN RAISE EXCEPTION 'fund_investors: open lower bound gave % rows', n; END IF;

    -- The other fund, and an unknown one.
    SELECT * INTO r FROM api.fund_investors('99888777000166');
    IF r.holders_pf_varejo IS DISTINCT FROM 3 OR r.largest_holder_pl_pct IS DISTINCT FROM 100 THEN
        RAISE EXCEPTION 'fund_investors: fund B wrong: %', r;
    END IF;
    SELECT count(*) INTO n FROM api.fund_investors('00000000000000');
    IF n IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'fund_investors: unknown fund gave % rows', n; END IF;

    -- Refusals.
    BEGIN
        PERFORM api.fund_investors(NULL);
        RAISE EXCEPTION 'fund_investors: a NULL cnpj was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    BEGIN
        PERFORM api.fund_investors('./-');
        RAISE EXCEPTION 'fund_investors: a CNPJ with no digits was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
    BEGIN
        PERFORM api.fund_investors('11222333000181', '2025-03-05', '2025-03-01');
        RAISE EXCEPTION 'fund_investors: p_from after p_to was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;

    RAISE NOTICE 'fund_investors OK';
END $$;

-- Exactly one page is served; one row more refuses (22023) instead of trimming.
INSERT INTO cvm_fi_perfil (cnpj, period, raw)
SELECT '55444333000122', DATE '1900-01-01' + k, '{}'
FROM generate_series(1, 1000) k;
DO $$
DECLARE
    n INT;
BEGIN
    SELECT count(*) INTO n FROM api.fund_investors('55444333000122');
    IF n IS DISTINCT FROM 1000 THEN RAISE EXCEPTION 'fund_investors: a full page gave % rows', n; END IF;
END $$;
INSERT INTO cvm_fi_perfil (cnpj, period, raw)
VALUES ('55444333000122', DATE '1899-01-01', '{}');
DO $$
BEGIN
    BEGIN
        PERFORM api.fund_investors('55444333000122');
        RAISE EXCEPTION 'fund_investors: more than 1000 rows were not refused';
    EXCEPTION WHEN invalid_parameter_value THEN NULL;
    END;
END $$;

-- api_gateway (anonymous v2) can call it; anon still cannot read the table.
SET LOCAL ROLE api_gateway;
SELECT count(*) FROM api.fund_investors('11222333000181');
DO $$
BEGIN
    BEGIN
        PERFORM 1 FROM public.cvm_fi_perfil LIMIT 1;
        RAISE EXCEPTION 'fund_investors: anon can read cvm_fi_perfil';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
RESET ROLE;

ROLLBACK;

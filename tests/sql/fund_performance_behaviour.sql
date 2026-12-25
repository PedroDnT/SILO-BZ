-- Executed checks for api.fund_performance and api.fund_scorecard
-- (49_api_fund_performance.sql, catalog v96, #1286). tests/test_fund_perf_api.py
-- pins the SQL text; this proves the functions read the right run and rows.
-- Synthetic runs, inside a transaction that is rolled back:
--
--   psql "$POSTGRES_URL" -v ON_ERROR_STOP=1 -f tests/sql/fund_performance_behaviour.sql

BEGIN;

DO $$
DECLARE n INT;
BEGIN
    -- With no complete run: no rows, never an error.
    SELECT count(*) INTO n FROM api.fund_performance('11222333000181');
    IF n IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'fund_performance: rows with no run: %', n; END IF;
    SELECT count(*) INTO n FROM api.fund_scorecard(NULL);
    IF n IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'fund_scorecard: rows with no run: %', n; END IF;
END
$$;

-- Three runs:
--   old   complete, end 2026-08: must never be read;
--   new   complete, end 2026-09: the one to read;
--   live  running,  end 2026-10: newer, but not complete, so never read.
INSERT INTO fund_perf_run (run_id, method_version, end_month, start_month, status, inputs, computed_at) VALUES
    ('00000000-0000-0000-0000-00000000000a', '1', '2026-08-01', '2005-01-01', 'complete', '{}', '2026-09-10'),
    ('00000000-0000-0000-0000-00000000000b', '1', '2026-09-01', '2005-01-01', 'complete', '{}', '2026-10-10'),
    ('00000000-0000-0000-0000-00000000000c', '1', '2026-10-01', '2005-01-01', 'running',  '{}', '2026-11-10');

-- Two clone classes in one strategy S1 (Ações) and one class in S2
-- (Multimercado), in the new run; the old and the running run carry
-- different numbers for the same class.
INSERT INTO fund_perf_member (run_id, cnpj, strategy_id, entry_month, last_month, entry_category) VALUES
    ('00000000-0000-0000-0000-00000000000b', '11222333000181', 'S1', '2015-01-01', '2026-09-01', 'Ações'),
    ('00000000-0000-0000-0000-00000000000b', '44555666000177', 'S1', '2016-01-01', '2026-09-01', 'Ações'),
    ('00000000-0000-0000-0000-00000000000b', '99888777000166', 'S2', '2018-01-01', '2026-09-01', 'Multimercado'),
    ('00000000-0000-0000-0000-00000000000b', '77666555000144', 'S1', '2015-01-01', '2024-03-01', 'Ações'),
    ('00000000-0000-0000-0000-00000000000a', '11222333000181', 'OLD', '2015-01-01', '2026-08-01', 'Ações'),
    ('00000000-0000-0000-0000-00000000000c', '11222333000181', 'LIVE', '2015-01-01', '2026-10-01', 'Ações');

INSERT INTO fund_perf_trailing (run_id, strategy_id, horizon_y, category, benchmark, ret_ann, bench_ann, excess_ann, rank, n_ranked) VALUES
    ('00000000-0000-0000-0000-00000000000b', 'S1', 3, 'Ações', 'IBOV', 0.10, 0.08, 0.02, 2, 40),
    ('00000000-0000-0000-0000-00000000000b', 'S1', 1, 'Ações', 'IBOV', 0.20, 0.15, 0.05, 1, 50),
    ('00000000-0000-0000-0000-00000000000b', 'S2', 1, 'Multimercado', 'CDI', 0.11, 0.12, -0.01, 7, 9),
    ('00000000-0000-0000-0000-00000000000a', 'OLD', 1, 'Ações', 'IBOV', 9, 9, 0, 1, 1),
    ('00000000-0000-0000-0000-00000000000c', 'LIVE', 1, 'Ações', 'IBOV', 8, 8, 0, 1, 1);

-- Alpha for S1 only: S2 must come back with NULL alpha columns.
-- S1 also carries an MM4 row tagged Multimercado: it must never attach to
-- S1's Ações rows (no duplicate horizon, no alpha from another category).
INSERT INTO fund_perf_alpha (run_id, strategy_id, model, category, n_months, alpha_m, alpha_ann, t_alpha_nw, p_alpha, r2, bh_skilled, betas) VALUES
    ('00000000-0000-0000-0000-00000000000b', 'S1', 'C4+IML', 'Ações', 120, 0.001, 0.012, 2.5, 0.012, 0.9, TRUE,
     '{"MKT": 0.95, "SMB": 0.1, "HML": 0.0, "WML": 0.05, "IML": -0.02}'),
    ('00000000-0000-0000-0000-00000000000b', 'S1', 'MM4', 'Multimercado', 60, 0.01, 0.12, 9, 0, 0.5, TRUE,
     '{"MKT": 0.1}');

INSERT INTO fund_perf_scorecard (run_id, category, horizon_y, benchmark_kind, fee_basis, start_month, end_month, n_start, pct_underperform, survivorship) VALUES
    ('00000000-0000-0000-0000-00000000000b', 'Ações', 1, 'category', 'net', '2025-09-01', '2026-09-01', 300, 0.7, 0.95),
    ('00000000-0000-0000-0000-00000000000b', 'Ações', 1, 'category', 'gross_mgmt_fee', '2025-09-01', '2026-09-01', 300, 0.5, 0.95),
    ('00000000-0000-0000-0000-00000000000b', 'Multimercado', 1, 'category', 'net', '2025-09-01', '2026-09-01', 900, 0.8, 0.9),
    ('00000000-0000-0000-0000-00000000000a', 'Ações', 1, 'category', 'net', '2025-08-01', '2026-08-01', 1, 0.0, 1.0),
    ('00000000-0000-0000-0000-00000000000c', 'Ações', 1, 'category', 'net', '2025-10-01', '2026-10-01', 1, 0.0, 1.0);

DO $$
DECLARE
    r RECORD;
    n INT;
BEGIN
    -- The newest COMPLETE run, shortest horizon first, punctuation stripped.
    SELECT count(*) INTO n FROM api.fund_performance('11.222.333/0001-81');
    IF n IS DISTINCT FROM 2 THEN RAISE EXCEPTION 'fund_performance: expected 2 rows, got %', n; END IF;
    SELECT * INTO r FROM api.fund_performance('11222333000181') LIMIT 1;
    IF r.strategy_id IS DISTINCT FROM 'S1' OR r.run_end_month IS DISTINCT FROM '2026-09-01'
       OR r.horizon_y IS DISTINCT FROM 1 OR r.cnpj IS DISTINCT FROM '11222333000181' THEN
        RAISE EXCEPTION 'fund_performance: wrong run or order: %', r;
    END IF;
    IF r.ret_ann IS DISTINCT FROM 0.20 OR r.rank IS DISTINCT FROM 1 OR r.n_ranked IS DISTINCT FROM 50
       OR r.alpha_model IS DISTINCT FROM 'C4+IML' OR r.alpha_ann IS DISTINCT FROM 0.012
       OR r.bh_skilled IS DISTINCT FROM TRUE OR (r.betas->>'MKT')::numeric IS DISTINCT FROM 0.95 THEN
        RAISE EXCEPTION 'fund_performance: values not as stored: %', r;
    END IF;

    -- A clone class returns its strategy's numbers under its own cnpj.
    SELECT * INTO r FROM api.fund_performance('44555666000177') WHERE horizon_y = 3;
    IF r.cnpj IS DISTINCT FROM '44555666000177' OR r.ret_ann IS DISTINCT FROM 0.10 THEN
        RAISE EXCEPTION 'fund_performance: clone class wrong: %', r;
    END IF;

    -- No alpha row: NULL alpha columns, the trailing row still served.
    SELECT * INTO r FROM api.fund_performance('99888777000166');
    IF r.ret_ann IS DISTINCT FROM 0.11 OR r.alpha_model IS NOT NULL OR r.bh_skilled IS NOT NULL THEN
        RAISE EXCEPTION 'fund_performance: missing alpha not NULL: %', r;
    END IF;

    -- A clone that stopped reporting before the run's end: no rows, even
    -- though its strategy is alive through another class.
    SELECT count(*) INTO n FROM api.fund_performance('77666555000144');
    IF n IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'fund_performance: a dead clone borrowed live numbers'; END IF;

    -- A class outside the run: no rows.
    SELECT count(*) INTO n FROM api.fund_performance('12345678000195');
    IF n IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'fund_performance: unknown class has rows'; END IF;

    -- Scorecard: the newest complete run only; the filter ignores accents and case.
    SELECT count(*) INTO n FROM api.fund_scorecard(NULL);
    IF n IS DISTINCT FROM 3 THEN RAISE EXCEPTION 'fund_scorecard: expected 3 rows, got %', n; END IF;
    SELECT count(*) INTO n FROM api.fund_scorecard(NULL) WHERE run_end_month <> '2026-09-01';
    IF n IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'fund_scorecard: another run leaked in'; END IF;
    SELECT count(*) INTO n FROM api.fund_scorecard('  ACOES ');
    IF n IS DISTINCT FROM 2 THEN RAISE EXCEPTION 'fund_scorecard: accent-free filter found %', n; END IF;
    SELECT * INTO r FROM api.fund_scorecard('Ações') LIMIT 1;
    IF r.fee_basis IS DISTINCT FROM 'gross_mgmt_fee' OR r.pct_underperform IS DISTINCT FROM 0.5 THEN
        RAISE EXCEPTION 'fund_scorecard: order or values wrong: %', r;
    END IF;
    SELECT count(*) INTO n FROM api.fund_scorecard('Renda Fixa CDI');
    IF n IS DISTINCT FROM 0 THEN RAISE EXCEPTION 'fund_scorecard: absent category has rows'; END IF;
END
$$;

DO $$
BEGIN
    -- A missing CNPJ is refused with 22023, never answered with everything.
    BEGIN
        PERFORM * FROM api.fund_performance(NULL);
        RAISE EXCEPTION 'fund_performance: NULL p_cnpj was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN
        NULL;
    END;
    BEGIN
        PERFORM * FROM api.fund_performance('./-');
        RAISE EXCEPTION 'fund_performance: punctuation-only p_cnpj was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN
        NULL;
    END;
END
$$;

-- The tables are never readable by the client roles; the functions are.
DO $$
BEGIN
    IF has_table_privilege('anon', 'public.fund_perf_trailing', 'SELECT') THEN
        RAISE EXCEPTION 'anon can read fund_perf_trailing';
    END IF;
    IF NOT has_function_privilege('api_gateway', 'api.fund_performance(text)', 'EXECUTE')
       OR NOT has_function_privilege('api_gateway', 'api.fund_scorecard(text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'api_gateway cannot execute the fund performance functions';
    END IF;
    IF has_function_privilege('public', 'api.fund_scorecard(text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'PUBLIC can execute api.fund_scorecard';
    END IF;
END
$$;

ROLLBACK;

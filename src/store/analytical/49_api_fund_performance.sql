-- =============================================================================
-- 49_api_fund_performance.sql
-- api.fund_performance(p_cnpj) and api.fund_scorecard(p_category): the newest
-- complete run of the monthly fund performance job (catalog v96, #1286 step 5).
-- The job (src/fund_performance/job.py, workflow fund_performance.yml) writes
-- the fund_perf_* tables of migration 95; nothing is calculated here.
--
-- WHICH RUN. Both functions read ONE run: the newest fund_perf_run row with
-- status = 'complete', by end_month, then computed_at. A run that is still
-- 'running' (or failed half way) is never read. Every row carries run_end_month
-- (the first day of the run's last month) and method_version, so a caller can
-- tell two runs apart. With no complete run, both return no rows.
--
-- WHAT IS A STRATEGY. The job groups clone classes (one manager and one
-- category, excess returns that move together) into one strategy, and
-- fund_perf_member maps each class CNPJ to its strategy. fund_performance
-- takes a class CNPJ and serves the rows of its strategy: two clones return
-- the same numbers, each with its own cnpj.
--
-- UNITS. Returns, benchmark returns, excess returns and alphas are FRACTIONS
-- (0.12 = 12%). ret_ann, bench_ann and excess_ann are compound annual rates
-- over the trailing horizon, net of all fees (CVM's quota). alpha_ann is 12 x
-- the monthly alpha, a simple scaling. pct_underperform, survivorship and
-- style_consistency are fractions of the start cohort.
--
-- RANKS ARE PRECOMPUTED. rank (1 = best ret_ann) and n_ranked are the job's,
-- inside the category, for strategies with every month of the window. A
-- strategy with a missing month has no row for that horizon; a class that did
-- not report in the run's end month has no rows at all, even when a clone
-- still reports. The API ranks nothing.
--
-- ALPHA. One factor model per category: C4+IML (NEFIN market, size, value,
-- momentum, illiquidity, over the NEFIN risk-free rate) for Ações; MM4 (market,
-- fixed-rate and inflation-linked Treasury returns, dollar, over CDI) for
-- Multimercado. Other categories, and strategies with under 36 months, have
-- NULL alpha columns. t_alpha_nw is the Newey-West t-statistic; bh_skilled is
-- true when the Benjamini-Hochberg test at q = 10% rejects zero alpha and the
-- alpha is positive. betas holds the factor loadings. Raw factor values are
-- not served.
--
-- PRIVILEGES, ROW CAP: 47's. SECURITY DEFINER, empty pinned search_path, every
-- relation schema-qualified; EXECUTE revoked from PUBLIC, granted to anon /
-- authenticated and silo_api; the fund_perf_* tables are never granted. One
-- page plus one row, then api.assert_row_cap REFUSES with 22023 above 1000
-- rows. A strategy has at most 5 rows; the whole scorecard has at most 100.
--
-- Ordering: after 19 (api.assert_row_cap) and migration 95 (the tables).
-- =============================================================================

BEGIN;
SET statement_timeout = '30s';

DO $guard$
BEGIN
    IF to_regprocedure('api.assert_row_cap(bigint, boolean, text)') IS NULL THEN
        RAISE EXCEPTION '49_api_fund_performance.sql needs api.assert_row_cap from 19_api_contract.sql; apply 19 first';
    END IF;
    IF to_regclass('public.fund_perf_run') IS NULL THEN
        RAISE EXCEPTION '49_api_fund_performance.sql serves fund_perf_*; apply schema.sql and migration 95 first';
    END IF;
END
$guard$;

CREATE OR REPLACE FUNCTION api.fund_performance(
    p_cnpj TEXT                   -- a fund class CNPJ, 14 digits, punctuation allowed
)
RETURNS TABLE (
    cnpj             TEXT,     -- as asked, 14 digits
    strategy_id      TEXT,     -- the strategy the class belongs to in this run
    run_end_month    DATE,     -- first day of the run's last month
    method_version   TEXT,
    horizon_y        INT,      -- trailing years: 1, 3, 5, 10 or 15
    category         TEXT,     -- the strategy's category at run_end_month
    benchmark        TEXT,     -- the category benchmark series (IBOV, CDI, USD)
    ret_ann          NUMERIC,  -- compound annual return, net of fees, fraction
    bench_ann        NUMERIC,  -- the benchmark's, same window
    excess_ann       NUMERIC,  -- ret_ann - bench_ann
    rank             INT,      -- 1 = best ret_ann in the category
    n_ranked         INT,      -- strategies ranked in the category
    alpha_model      TEXT,     -- C4+IML, MM4 or NULL
    alpha_n_months   INT,
    alpha_ann        NUMERIC,  -- 12 x monthly alpha, fraction
    t_alpha_nw       NUMERIC,
    p_alpha          NUMERIC,
    r2               NUMERIC,
    bh_skilled       BOOLEAN,
    betas            JSONB     -- factor -> loading
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE
    v_cnpj TEXT := NULLIF(regexp_replace(COALESCE(p_cnpj, ''), '\D', '', 'g'), '');
BEGIN
    IF v_cnpj IS NULL THEN
        RAISE EXCEPTION
            'fund_performance needs p_cnpj: performance is served per fund class (find one with search_funds or lookup)'
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    -- One page + one, then assert_row_cap REFUSES (22023). No cursor.
    WITH run AS (
        SELECT r.run_id, r.end_month, r.method_version
        FROM public.fund_perf_run r
        WHERE r.status = 'complete'
        ORDER BY r.end_month DESC, r.computed_at DESC
        LIMIT 1
    ), page AS (
        SELECT m.cnpj, m.strategy_id, run.end_month, run.method_version,
               t.horizon_y, t.category, t.benchmark, t.ret_ann, t.bench_ann,
               t.excess_ann, t.rank, t.n_ranked,
               a.model, a.n_months, a.alpha_ann, a.t_alpha_nw, a.p_alpha,
               a.r2, a.bh_skilled, a.betas
        FROM run
        -- The class itself must report in the run's last month: a clone that
        -- stopped never borrows a live sibling's numbers.
        JOIN public.fund_perf_member m
          ON m.run_id = run.run_id AND m.cnpj = v_cnpj AND m.last_month = run.end_month
        JOIN public.fund_perf_trailing t
          ON t.run_id = run.run_id AND t.strategy_id = m.strategy_id
        -- Alpha only from the model of the category the row is ranked in.
        LEFT JOIN public.fund_perf_alpha a
          ON a.run_id = run.run_id AND a.strategy_id = m.strategy_id AND a.category = t.category
        ORDER BY t.horizon_y
        LIMIT 1001
    )
    SELECT g.*
    FROM page g
    WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'fund_performance')
    ORDER BY g.horizon_y
    LIMIT 1000;
END;
$fn$;

REVOKE ALL ON FUNCTION api.fund_performance(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.fund_performance(TEXT) TO anon, authenticated;
GRANT EXECUTE ON FUNCTION api.fund_performance(TEXT) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.fund_performance(TEXT) TO silo_api;

COMMENT ON FUNCTION api.fund_performance(TEXT) IS
    'One fund class''s trailing performance from the newest complete run of the monthly fund performance job: one row per horizon (1, 3, 5, 10, 15 years) with a full window, shortest first. ret_ann, bench_ann and excess_ann are compound annual rates as fractions (0.12 = 12%), net of all fees, against the category benchmark (IBOV for Ações, CDI for Multimercado and Renda Fixa, USD for Cambial). rank (1 = best) and n_ranked are precomputed inside the category. Clone classes are grouped into one strategy (strategy_id), so clones return the same numbers. Alpha columns repeat on every row: one factor model per category (C4+IML for Ações, MM4 for Multimercado; NULL for other categories or under 36 months), alpha_ann = 12 x monthly alpha, t_alpha_nw Newey-West, bh_skilled = Benjamini-Hochberg at q = 10% with positive alpha, betas the loadings; raw factor values are not served. A class outside the universe (entry filters, category), a class that did not report in the run''s last month (even when a clone still does), or no complete run yet returns no rows. Alpha comes only from the model of the category the row is ranked in, else NULL. run_end_month and method_version say which run. More than 1000 rows RAISES 22023 (never trimmed).';

CREATE OR REPLACE FUNCTION api.fund_scorecard(
    p_category TEXT DEFAULT NULL  -- Ações, Multimercado, Renda Fixa CDI, Renda Fixa outros, Cambial; NULL = all
)
RETURNS TABLE (
    run_end_month              DATE,
    method_version             TEXT,
    category                   TEXT,
    horizon_y                  INT,      -- 1, 3, 5, 10 or 15
    benchmark_kind             TEXT,     -- category or declared
    fee_basis                  TEXT,     -- net or gross_mgmt_fee
    start_month                DATE,     -- the cohort month (t0)
    end_month                  DATE,
    n_start                    INT,      -- funds in the cohort at t0
    pct_underperform           NUMERIC,  -- fraction that did not beat the benchmark (a dead fund did not)
    survivorship               NUMERIC,  -- fraction alive at end_month
    style_consistency          NUMERIC,  -- fraction of survivors still in the category
    funds_with_missing_months  INT,
    benchmark                  TEXT,     -- the most common benchmark in the cohort
    benchmark_ann              NUMERIC,
    ew_ann                     NUMERIC,  -- equal-weight cohort return, compound annual
    aw_ann                     NUMERIC,  -- PL-weight cohort return, compound annual
    q75                        NUMERIC,  -- quartiles of the survivors' annual returns
    q50                        NUMERIC,
    q25                        NUMERIC
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE
    -- Accents and case do not matter: 'acoes' finds Ações.
    v_cat TEXT := NULLIF(lower(translate(btrim(COALESCE(p_category, '')),
                         'ÁÀÃÂÉÊÍÓÕÔÚÇáàãâéêíóõôúç', 'AAAAEEIOOOUCaaaaeeiooouc')), '');
BEGIN
    RETURN QUERY
    WITH run AS (
        SELECT r.run_id, r.end_month, r.method_version
        FROM public.fund_perf_run r
        WHERE r.status = 'complete'
        ORDER BY r.end_month DESC, r.computed_at DESC
        LIMIT 1
    ), page AS (
        SELECT run.end_month AS run_end_month, run.method_version,
               s.category, s.horizon_y, s.benchmark_kind, s.fee_basis,
               s.start_month, s.end_month, s.n_start, s.pct_underperform,
               s.survivorship, s.style_consistency, s.funds_with_missing_months,
               s.benchmark, s.benchmark_ann, s.ew_ann, s.aw_ann, s.q75, s.q50, s.q25
        FROM run
        JOIN public.fund_perf_scorecard s ON s.run_id = run.run_id
        WHERE v_cat IS NULL
           OR lower(translate(s.category, 'ÁÀÃÂÉÊÍÓÕÔÚÇáàãâéêíóõôúç', 'AAAAEEIOOOUCaaaaeeiooouc')) = v_cat
        ORDER BY s.category, s.horizon_y, s.benchmark_kind, s.fee_basis
        LIMIT 1001
    )
    SELECT g.*
    FROM page g
    WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'fund_scorecard')
    ORDER BY g.category, g.horizon_y, g.benchmark_kind, g.fee_basis
    LIMIT 1000;
END;
$fn$;

REVOKE ALL ON FUNCTION api.fund_scorecard(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.fund_scorecard(TEXT) TO anon, authenticated;
GRANT EXECUTE ON FUNCTION api.fund_scorecard(TEXT) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.fund_scorecard(TEXT) TO silo_api;

COMMENT ON FUNCTION api.fund_scorecard(TEXT) IS
    'The active-versus-benchmark scorecard from the newest complete run of the monthly fund performance job: one row per category, horizon (1, 3, 5, 10, 15 years), benchmark_kind (category: the category benchmark; declared: the benchmark the fund declares, where SILO holds that series) and fee_basis (net: CVM quota returns; gross_mgmt_fee: the management fee added back). The cohort is every eligible fund alive at start_month, in its category at that month. pct_underperform is the fraction that did not beat the benchmark over (start_month, end_month]; a fund that died counts as not beating it. survivorship and style_consistency are fractions of the cohort and of its survivors. ew_ann, aw_ann (PL-weighted), benchmark_ann and the quartiles q75 / q50 / q25 of the survivors are compound annual returns as fractions (0.12 = 12%). p_category filters one category; accents and case do not matter; NULL returns all. No complete run yet: no rows. More than 1000 rows RAISES 22023 (never trimmed).';

COMMIT;

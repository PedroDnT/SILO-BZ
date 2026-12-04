-- Migration 95: fund performance result tables (#1286 step 4).
-- The same DDL is in schema.sql. Append-only: a change is a new migration.

BEGIN;

-- Fund performance results (#1286 step 4), written by the monthly job
-- src/fund_performance/job.py (workflow fund_performance.yml). Derived results,
-- not source data (DECISIONS.md): every row carries its run_id, and a run is
-- read only once fund_perf_run.status = 'complete'. A rerun writes a new run_id
-- beside the old one; nothing is overwritten or deleted. Internal tables, no
-- client grant (the v2 API reads them through api.* functions, step 5).
CREATE TABLE IF NOT EXISTS fund_perf_run (
    run_id          UUID         PRIMARY KEY,
    method_version  TEXT         NOT NULL,
    end_month       DATE         NOT NULL CHECK (EXTRACT(DAY FROM end_month) = 1),
    start_month     DATE         NOT NULL CHECK (EXTRACT(DAY FROM start_month) = 1),
    status          TEXT         NOT NULL CHECK (status IN ('running', 'complete')),
    n_classes       INT,
    n_strategies    INT,
    inputs          JSONB        NOT NULL,   -- per input: first and last month read
    notes           TEXT,                    -- e.g. a model skipped for short factors
    computed_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_fund_perf_run_end ON fund_perf_run (end_month DESC, computed_at DESC);

-- Each class (CNPJ) that was ever eligible, and the strategy it pools into.
CREATE TABLE IF NOT EXISTS fund_perf_member (
    run_id          UUID         NOT NULL,
    cnpj            TEXT         NOT NULL CHECK (cnpj ~ '^\d{14}$'),
    strategy_id     TEXT         NOT NULL,
    entry_month     DATE         NOT NULL,
    last_month      DATE         NOT NULL,
    entry_category  TEXT,
    CONSTRAINT uq_fund_perf_member UNIQUE (run_id, cnpj)
);
CREATE INDEX IF NOT EXISTS idx_fund_perf_member_cnpj ON fund_perf_member (cnpj, run_id);

-- One row per strategy and eligible month: pooled return and attributes.
CREATE TABLE IF NOT EXISTS fund_perf_panel (
    run_id              UUID     NOT NULL,
    strategy_id         TEXT     NOT NULL,
    month               DATE     NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    ret                 NUMERIC,
    bench_ret           NUMERIC,              -- category benchmark that month
    pl                  NUMERIC,
    prev_pl             NUMERIC,
    pl_real             NUMERIC,
    holders             NUMERIC,
    inflow              NUMERIC,
    outflow             NUMERIC,
    n_members           INT,
    category            TEXT,
    benchmark           TEXT,
    declared_benchmark  TEXT,
    name                TEXT,
    gestor              TEXT,
    taxa_adm            NUMERIC,
    taxa_perfm          NUMERIC,
    class_source        TEXT,
    CONSTRAINT uq_fund_perf_panel UNIQUE (run_id, strategy_id, month)
);

CREATE TABLE IF NOT EXISTS fund_perf_scorecard (
    run_id                     UUID     NOT NULL,
    category                   TEXT     NOT NULL,
    horizon_y                  INT      NOT NULL,
    benchmark_kind             TEXT     NOT NULL CHECK (benchmark_kind IN ('category', 'declared')),
    fee_basis                  TEXT     NOT NULL CHECK (fee_basis IN ('net', 'gross_mgmt_fee')),
    start_month                DATE     NOT NULL,
    end_month                  DATE     NOT NULL,
    n_start                    INT      NOT NULL,
    pct_underperform           NUMERIC,
    survivorship               NUMERIC,
    style_consistency          NUMERIC,
    funds_with_missing_months  INT,
    benchmark                  TEXT,
    benchmark_ann              NUMERIC,
    ew_ann                     NUMERIC,
    aw_ann                     NUMERIC,
    q75                        NUMERIC,
    q50                        NUMERIC,
    q25                        NUMERIC,
    CONSTRAINT uq_fund_perf_scorecard UNIQUE (run_id, category, horizon_y, benchmark_kind, fee_basis)
);

-- Per strategy alive at the run's end month and horizon (years): annualized
-- return over a window with every month present, its category benchmark's,
-- the difference, and the rank inside the category (1 = best of n_ranked).
CREATE TABLE IF NOT EXISTS fund_perf_trailing (
    run_id       UUID     NOT NULL,
    strategy_id  TEXT     NOT NULL,
    horizon_y    INT      NOT NULL,
    category     TEXT,
    benchmark    TEXT,
    ret_ann      NUMERIC,
    bench_ann    NUMERIC,
    excess_ann   NUMERIC,
    rank         INT      NOT NULL,
    n_ranked     INT      NOT NULL,
    CONSTRAINT uq_fund_perf_trailing UNIQUE (run_id, strategy_id, horizon_y)
);

CREATE TABLE IF NOT EXISTS fund_perf_alpha (
    run_id       UUID     NOT NULL,
    strategy_id  TEXT     NOT NULL,
    model        TEXT     NOT NULL,
    category     TEXT     NOT NULL,
    n_months     INT      NOT NULL,
    alpha_m      NUMERIC,
    alpha_ann    NUMERIC,
    t_alpha_nw   NUMERIC,
    p_alpha      NUMERIC,
    r2           NUMERIC,
    bh_skilled   BOOLEAN  NOT NULL,   -- Benjamini-Hochberg at q = 10%, positive alpha
    betas        JSONB    NOT NULL,
    CONSTRAINT uq_fund_perf_alpha UNIQUE (run_id, strategy_id, model)
);

CREATE TABLE IF NOT EXISTS fund_perf_alpha_summary (
    run_id              UUID     NOT NULL,
    category            TEXT     NOT NULL,
    model               TEXT     NOT NULL,
    n_funds             INT      NOT NULL,
    pi0_zero_alpha      NUMERIC,
    pi_plus_skilled     NUMERIC,
    pi_minus_unskilled  NUMERIC,
    fdr_plus            NUMERIC,
    median_alpha_ann    NUMERIC,
    bootstrap           JSONB    NOT NULL,   -- percentile -> actual t, simulated mean t, % sims below
    n_sims              INT      NOT NULL,
    CONSTRAINT uq_fund_perf_alpha_summary UNIQUE (run_id, category, model)
);

DO $grants$
DECLARE t TEXT; role_name TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['fund_perf_run', 'fund_perf_member', 'fund_perf_panel',
                             'fund_perf_scorecard', 'fund_perf_trailing', 'fund_perf_alpha',
                             'fund_perf_alpha_summary'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('REVOKE ALL ON %I FROM PUBLIC', t);
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
                EXECUTE format('REVOKE ALL ON %I FROM %I', t, role_name);
            END IF;
        END LOOP;
    END LOOP;
END
$grants$;

COMMIT;

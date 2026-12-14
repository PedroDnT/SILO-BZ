-- Migration 94: FI month-end quotas before 2019, from the HIST daily reports (#1286 step 3).
-- The same DDL is in schema.sql. Append-only: a change is a new migration.

BEGIN;

-- One row per fund and month, 2005 to 2018: the last daily report CVM holds for
-- that fund in that month (dt_comptc_last, as filed, with its quota, net assets,
-- total and holders), plus the month's summed inflows and redemptions over the
-- n_reports daily rows. cvm_fi_diario holds the daily rows from 2019; the owner
-- chose month-end rows only for the earlier years (2026-12-02), because the fund
-- performance method needs monthly returns and daily rows would add about 100M
-- rows. Only reports with a quota above zero count (a zero or missing quota is
-- an empty vehicle, not a price). Nothing is filled: a month without such a
-- report has no row.
CREATE TABLE IF NOT EXISTS cvm_fi_month_end_hist (
    id              BIGSERIAL      PRIMARY KEY,
    cnpj            TEXT           NOT NULL CHECK (cnpj ~ '^\d{14}$'),
    competencia     DATE           NOT NULL CHECK (EXTRACT(DAY FROM competencia) = 1),
    dt_comptc_last  DATE           NOT NULL,
    vl_quota        NUMERIC,
    vl_patrim_liq   NUMERIC,
    vl_total        NUMERIC,
    nr_cotst        INT,
    captc_mes       NUMERIC,
    resg_mes        NUMERIC,
    n_reports       INT            NOT NULL CHECK (n_reports > 0),
    fetched_at      TIMESTAMPTZ    NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_month_end_hist UNIQUE (cnpj, competencia),
    CONSTRAINT ck_fi_month_end_hist_same_month
        CHECK (date_trunc('month', dt_comptc_last)::date = competencia)
);
CREATE INDEX IF NOT EXISTS idx_fi_month_end_hist_comp ON cvm_fi_month_end_hist (competencia);
COMMENT ON TABLE cvm_fi_month_end_hist IS
    'CVM FI daily reports 2005-2018 reduced to the last report of each fund-month (as filed) plus the month''s summed flows. Internal landing table, no client grant.';
ALTER TABLE cvm_fi_month_end_hist ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fi_month_end_hist FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fi_month_end_hist FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;

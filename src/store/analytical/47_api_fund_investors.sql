-- =============================================================================
-- 47_api_fund_investors.sql
-- api.fund_investors(p_cnpj, p_from, p_to): one FI fund's monthly investor
-- profile, as CVM's PERFIL_MENSAL files it (catalog v92, #1090). The landing
-- table is cvm_fi_perfil (schema.sql, migration 14); nothing new is stored.
--
-- WHAT A ROW IS. One stored (cnpj, period) row of cvm_fi_perfil, which is the
-- table's natural key. period is the source DT_COMPTC, the LAST day of the
-- month (2025-06-30), not a filing date. A fund-month normally has one row;
-- the table's key is the date, not the month, so a fund that CVM published
-- under two dates of one month is served twice, as stored, never merged.
--
-- WHAT IT CARRIES, AS FILED. For CVM's 16 investor types:
--   holders_<type>  NR_COTST_<TYPE>     how MANY quotaholders of that type
--                                       (a headcount);
--   pl_pct_<type>   PR_PL_COTST_<TYPE>  that type's share of the fund's PL,
--                                       in PERCENT as filed (0-100 in the
--                                       rows measured on 2026-12-01), never
--                                       rescaled.
-- Headcount and money answer different questions and are both served. No
-- type is merged with another, no total is derived, nothing is normalised to
-- 100, and no investor is identified: the source files counts and shares
-- only.
--   largest_holder_pl_pct  PR_PATRIM_LIQ_MAIOR_COTST, the largest single
--   quotaholder's share of PL, percent AS FILED. Measured 2026-12-01 on 3,000
--   rows of 2025-06-30: 0 in 97% of them, including funds with hundreds of
--   thousands of retail holders, and 100 in 1%. A 0 is what CVM published, so
--   it is served as 0, but it cannot be told apart from a field left at zero:
--   do not read it as "no concentration".
--
-- NULL IS NOT ZERO. A value the source left blank, or a legacy value that
-- fails validation, is NULL. Nothing is filled, carried forward or imputed.
--
-- TYPED COLUMN FIRST, THEN VALIDATED RAW. Migration 14 lifted these fields
-- into typed columns. A month ingested before it keeps the values only in the
-- residual `raw` JSONB, so each value is COALESCE(typed, raw), the dashboard's
-- own read (dashboard/sources/supabase/fi_investor_mix.sql). A raw headcount
-- is used only when it is 1 to 15 digits; a raw percentage only when it is
-- digits with an optional '.' or ',' decimal part ('12,5' reads 12.5). Any
-- other raw text (blank, negative, '1e3', 'N/A') is NULL, never coerced. Every
-- month sampled on 2026-12-01 (2019-01, 2021-06, 2023-12, 2026-09) was
-- already typed, so the fallback is for a re-ingest that has not finished.
--
-- COVERAGE. FI funds that file PERFIL_MENSAL, monthly from 2019-01 (the
-- table's first month). Not FIDC, FII, FIP or FIAGRO. Not point-in-time: a
-- row is the newest file ingested for that month.
--
-- PRIVILEGES, ROW CAP: 43's. SECURITY DEFINER, empty pinned search_path, every
-- relation schema-qualified; EXECUTE revoked from PUBLIC, granted to api_gateway /
-- authenticated and silo_api; the table itself is never granted. One page
-- plus one row, then api.assert_row_cap REFUSES with 22023 above 1000 rows:
-- narrow p_from / p_to. One fund holds about 12 rows a year, so a whole
-- history fits in one page.
--
-- Ordering: after 19 (api.assert_row_cap).
-- =============================================================================

BEGIN;
SET statement_timeout = '30s';

DO $guard$
BEGIN
    IF to_regprocedure('api.assert_row_cap(bigint, boolean, text)') IS NULL THEN
        RAISE EXCEPTION '47_api_fund_investors.sql needs api.assert_row_cap from 19_api_contract.sql; apply 19 first';
    END IF;
    IF to_regclass('public.cvm_fi_perfil') IS NULL THEN
        RAISE EXCEPTION '47_api_fund_investors.sql serves cvm_fi_perfil; apply schema.sql and migration 14 first';
    END IF;
END
$guard$;

CREATE OR REPLACE FUNCTION api.fund_investors(
    p_cnpj TEXT,                  -- the FI fund's CNPJ, 14 digits, punctuation allowed
    p_from DATE DEFAULT NULL,     -- first period (month-end date); NULL = no lower bound
    p_to   DATE DEFAULT NULL      -- last period, inclusive; NULL = no upper bound
)
RETURNS TABLE (
    cnpj                          TEXT,     -- as stored, 14 digits
    period                        DATE,     -- DT_COMPTC, the month's last day
    fund_type                     TEXT,     -- TP_FUNDO_CLASSE / TP_FUNDO, as filed
    holders_pf_pb                 BIGINT,   -- NR_COTST_PF_PB
    holders_pf_varejo             BIGINT,   -- NR_COTST_PF_VAREJO
    holders_pj_nao_financ_pb      BIGINT,   -- NR_COTST_PJ_NAO_FINANC_PB
    holders_pj_nao_financ_varejo  BIGINT,   -- NR_COTST_PJ_NAO_FINANC_VAREJO
    holders_banco                 BIGINT,   -- NR_COTST_BANCO
    holders_corretora_distrib     BIGINT,   -- NR_COTST_CORRETORA_DISTRIB
    holders_pj_financ             BIGINT,   -- NR_COTST_PJ_FINANC
    holders_invnr                 BIGINT,   -- NR_COTST_INVNR
    holders_eapc                  BIGINT,   -- NR_COTST_EAPC
    holders_efpc                  BIGINT,   -- NR_COTST_EFPC
    holders_rpps                  BIGINT,   -- NR_COTST_RPPS
    holders_segur                 BIGINT,   -- NR_COTST_SEGUR
    holders_capitaliz             BIGINT,   -- NR_COTST_CAPITALIZ
    holders_fi_clube              BIGINT,   -- NR_COTST_FI_CLUBE
    holders_distrib               BIGINT,   -- NR_COTST_DISTRIB
    holders_outro                 BIGINT,   -- NR_COTST_OUTRO
    pl_pct_pf_pb                  NUMERIC,  -- PR_PL_COTST_PF_PB
    pl_pct_pf_varejo              NUMERIC,  -- PR_PL_COTST_PF_VAREJO
    pl_pct_pj_nao_financ_pb       NUMERIC,  -- PR_PL_COTST_PJ_NAO_FINANC_PB
    pl_pct_pj_nao_financ_varejo   NUMERIC,  -- PR_PL_COTST_PJ_NAO_FINANC_VAREJO
    pl_pct_banco                  NUMERIC,  -- PR_PL_COTST_BANCO
    pl_pct_corretora_distrib      NUMERIC,  -- PR_PL_COTST_CORRETORA_DISTRIB
    pl_pct_pj_financ              NUMERIC,  -- PR_PL_COTST_PJ_FINANC
    pl_pct_invnr                  NUMERIC,  -- PR_PL_COTST_INVNR
    pl_pct_eapc                   NUMERIC,  -- PR_PL_COTST_EAPC
    pl_pct_efpc                   NUMERIC,  -- PR_PL_COTST_EFPC
    pl_pct_rpps                   NUMERIC,  -- PR_PL_COTST_RPPS
    pl_pct_segur                  NUMERIC,  -- PR_PL_COTST_SEGUR
    pl_pct_capitaliz              NUMERIC,  -- PR_PL_COTST_CAPITALIZ
    pl_pct_fi_clube               NUMERIC,  -- PR_PL_COTST_FI_CLUBE
    pl_pct_distrib                NUMERIC,  -- PR_PL_COTST_DISTRIB
    pl_pct_outro                  NUMERIC,  -- PR_PL_COTST_OUTRO
    largest_holder_pl_pct         NUMERIC   -- PR_PATRIM_LIQ_MAIOR_COTST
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
            'fund_investors needs p_cnpj: the investor profile is filed per fund (find one with search_funds or lookup)'
            USING ERRCODE = '22023';
    END IF;
    IF p_from IS NOT NULL AND p_to IS NOT NULL AND p_from > p_to THEN
        RAISE EXCEPTION 'fund_investors: p_from (%) is after p_to (%)', p_from, p_to
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    -- One page + one, then assert_row_cap REFUSES (22023). No cursor.
    WITH page (cnpj, period, fund_type, holders_pf_pb,
          holders_pf_varejo, holders_pj_nao_financ_pb, holders_pj_nao_financ_varejo, holders_banco,
          holders_corretora_distrib, holders_pj_financ, holders_invnr, holders_eapc,
          holders_efpc, holders_rpps, holders_segur, holders_capitaliz,
          holders_fi_clube, holders_distrib, holders_outro, pl_pct_pf_pb,
          pl_pct_pf_varejo, pl_pct_pj_nao_financ_pb, pl_pct_pj_nao_financ_varejo, pl_pct_banco,
          pl_pct_corretora_distrib, pl_pct_pj_financ, pl_pct_invnr, pl_pct_eapc,
          pl_pct_efpc, pl_pct_rpps, pl_pct_segur, pl_pct_capitaliz,
          pl_pct_fi_clube, pl_pct_distrib, pl_pct_outro, largest_holder_pl_pct) AS (
        SELECT p.cnpj,
               p.period,
               p.tp_fundo,
               COALESCE(p.nr_cotst_pf_pb::bigint,
                        CASE WHEN p.raw->>'NR_COTST_PF_PB' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_PF_PB')::bigint END),
               COALESCE(p.nr_cotst_pf_varejo::bigint,
                        CASE WHEN p.raw->>'NR_COTST_PF_VAREJO' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_PF_VAREJO')::bigint END),
               COALESCE(p.nr_cotst_pj_nao_financ_pb::bigint,
                        CASE WHEN p.raw->>'NR_COTST_PJ_NAO_FINANC_PB' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_PJ_NAO_FINANC_PB')::bigint END),
               COALESCE(p.nr_cotst_pj_nao_financ_varejo::bigint,
                        CASE WHEN p.raw->>'NR_COTST_PJ_NAO_FINANC_VAREJO' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_PJ_NAO_FINANC_VAREJO')::bigint END),
               COALESCE(p.nr_cotst_banco::bigint,
                        CASE WHEN p.raw->>'NR_COTST_BANCO' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_BANCO')::bigint END),
               COALESCE(p.nr_cotst_corretora_distrib::bigint,
                        CASE WHEN p.raw->>'NR_COTST_CORRETORA_DISTRIB' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_CORRETORA_DISTRIB')::bigint END),
               COALESCE(p.nr_cotst_pj_financ::bigint,
                        CASE WHEN p.raw->>'NR_COTST_PJ_FINANC' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_PJ_FINANC')::bigint END),
               COALESCE(p.nr_cotst_invnr::bigint,
                        CASE WHEN p.raw->>'NR_COTST_INVNR' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_INVNR')::bigint END),
               COALESCE(p.nr_cotst_eapc::bigint,
                        CASE WHEN p.raw->>'NR_COTST_EAPC' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_EAPC')::bigint END),
               COALESCE(p.nr_cotst_efpc::bigint,
                        CASE WHEN p.raw->>'NR_COTST_EFPC' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_EFPC')::bigint END),
               COALESCE(p.nr_cotst_rpps::bigint,
                        CASE WHEN p.raw->>'NR_COTST_RPPS' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_RPPS')::bigint END),
               COALESCE(p.nr_cotst_segur::bigint,
                        CASE WHEN p.raw->>'NR_COTST_SEGUR' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_SEGUR')::bigint END),
               COALESCE(p.nr_cotst_capitaliz::bigint,
                        CASE WHEN p.raw->>'NR_COTST_CAPITALIZ' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_CAPITALIZ')::bigint END),
               COALESCE(p.nr_cotst_fi_clube::bigint,
                        CASE WHEN p.raw->>'NR_COTST_FI_CLUBE' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_FI_CLUBE')::bigint END),
               COALESCE(p.nr_cotst_distrib::bigint,
                        CASE WHEN p.raw->>'NR_COTST_DISTRIB' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_DISTRIB')::bigint END),
               COALESCE(p.nr_cotst_outro::bigint,
                        CASE WHEN p.raw->>'NR_COTST_OUTRO' ~ '^[0-9]{1,15}$'
                             THEN (p.raw->>'NR_COTST_OUTRO')::bigint END),
               COALESCE(p.pr_pl_cotst_pf_pb::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_PF_PB' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_PF_PB', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_pf_varejo::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_PF_VAREJO' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_PF_VAREJO', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_pj_nao_financ_pb::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_PJ_NAO_FINANC_PB' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_PJ_NAO_FINANC_PB', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_pj_nao_financ_varejo::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_PJ_NAO_FINANC_VAREJO' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_PJ_NAO_FINANC_VAREJO', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_banco::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_BANCO' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_BANCO', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_corretora_distrib::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_CORRETORA_DISTRIB' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_CORRETORA_DISTRIB', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_pj_financ::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_PJ_FINANC' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_PJ_FINANC', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_invnr::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_INVNR' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_INVNR', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_eapc::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_EAPC' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_EAPC', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_efpc::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_EFPC' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_EFPC', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_rpps::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_RPPS' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_RPPS', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_segur::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_SEGUR' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_SEGUR', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_capitaliz::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_CAPITALIZ' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_CAPITALIZ', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_fi_clube::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_FI_CLUBE' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_FI_CLUBE', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_distrib::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_DISTRIB' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_DISTRIB', ',', '.')::numeric END),
               COALESCE(p.pr_pl_cotst_outro::numeric,
                        CASE WHEN p.raw->>'PR_PL_COTST_OUTRO' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PL_COTST_OUTRO', ',', '.')::numeric END),
               COALESCE(p.pr_patrim_liq_maior_cotst::numeric,
                        CASE WHEN p.raw->>'PR_PATRIM_LIQ_MAIOR_COTST' ~ '^[0-9]{1,15}([.,][0-9]+)?$'
                             THEN replace(p.raw->>'PR_PATRIM_LIQ_MAIOR_COTST', ',', '.')::numeric END)
        FROM public.cvm_fi_perfil p
        WHERE p.cnpj = v_cnpj
          AND (p_from IS NULL OR p.period >= p_from)
          AND (p_to   IS NULL OR p.period <= p_to)
        ORDER BY p.period
        LIMIT 1001
    )
    SELECT g.*
    FROM page g
    WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'fund_investors')
    ORDER BY g.period
    LIMIT 1000;
END;
$fn$;

REVOKE ALL ON FUNCTION api.fund_investors(TEXT, DATE, DATE) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.fund_investors(TEXT, DATE, DATE) TO authenticated;
GRANT EXECUTE ON FUNCTION api.fund_investors(TEXT, DATE, DATE) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.fund_investors(TEXT, DATE, DATE) TO silo_api;

COMMENT ON FUNCTION api.fund_investors(TEXT, DATE, DATE) IS
    'One FI fund''s monthly investor profile (CVM PERFIL_MENSAL), oldest first: one row per stored (cnpj, period), period being the month''s last day (DT_COMPTC). For each of CVM''s 16 investor types (pf_pb, pf_varejo, pj_nao_financ_pb, pj_nao_financ_varejo, banco, corretora_distrib, pj_financ, invnr, eapc, efpc, rpps, segur, capitaliz, fi_clube, distrib, outro): holders_<type> is the number of quotaholders of that type (NR_COTST_*) and pl_pct_<type> their share of the fund''s PL in percent as filed (PR_PL_COTST_*), never rescaled. largest_holder_pl_pct is PR_PATRIM_LIQ_MAIOR_COTST, the largest single quotaholder''s share of PL in percent as filed; CVM files 0 for most funds, so a 0 is not evidence of no concentration. Nothing is derived: no type is merged, no total or retail split is computed, shares are not normalised to 100, and no investor is identified. NULL means the source left it blank, never zero. Months ingested before the typed columns existed are read from the raw source row, validated (digits only for counts, digits with one decimal separator for percentages; anything else NULL). FI funds only, from 2019-01. Not point-in-time: the newest file ingested for each month. p_cnpj is required (punctuation is stripped); p_from / p_to bound period (NULL = no bound). More than 1000 rows RAISES 22023 (never trimmed): narrow the window.';

COMMIT;

-- =============================================================================
-- 46_api_fidc_subordination_tracker.sql
-- Additive read-only RPC in schema `api` for FIDC subordination monitoring:
--
--   api.get_fidc_subordination_tracker(...)
--
-- Returns tranche-level quota/NAV snapshots from public.cvm_fidc_tranche joined
-- with fund-level monthly snapshots from public.cvm_fidc_mensal, computes
-- implied tranche PL and subordination ratios without silent zero-imputation,
-- and optionally enriches each (cnpj, period) with B3 Fundos.NET (FNET)
-- restatement metadata (versao > 1) and confirmed field changes by observation cutoff.
--
-- DATA INTEGRITY:
--   * Strictly additive: CREATE OR REPLACE FUNCTION + REVOKE/GRANT only.
--   * Zero silent zero-imputation: missing qt_cota / vl_cota / fund PL stay
--     NULL, subordination ratios stay NULL when total_implied_pl <= 0 or
--     subordinated PL is absent, cushion_vs_min_bps stays NULL (minimum
--     subordination covenant is not present in CVM landing tables), and
--     missing_source_fields lists every absent/NULL source field explicitly.
--   * Hard row cap: pre-return LIMIT 1001 probe raises SQLSTATE 22023 when the
--     matched row count exceeds 1000 or p_limit (1..1000), never silently
--     truncating.
--   * Observation cutoff: delivery, register, link, bodies and comparison
--     must be available by p_as_of_date. Overwritten history is unavailable.
--
-- Only api_gateway and the optional silo_api reader retain EXECUTE.
-- Migration 118 closes the earlier client grants.
-- ORIGINAL PRIVILEGES (historical):
--   * STABLE SECURITY DEFINER with empty pinned search_path; every relation is
--     schema-qualified. EXECUTE revoked from PUBLIC and granted to api_gateway,
--     authenticated, and (when present) silo_api.
-- =============================================================================

BEGIN;
SET statement_timeout = '30s';

DO $guard$
BEGIN
    IF to_regnamespace('api') IS NULL THEN
        RAISE EXCEPTION '46_api_fidc_subordination_tracker.sql needs schema api from 19_api_contract.sql; apply 19 first';
    END IF;
    IF to_regclass('public.cvm_fidc_tranche') IS NULL
       OR to_regclass('public.cvm_fidc_mensal') IS NULL THEN
        RAISE EXCEPTION '46_api_fidc_subordination_tracker.sql needs public.cvm_fidc_tranche and public.cvm_fidc_mensal; apply base schema first';
    END IF;
    IF to_regclass('public.fnet_document') IS NULL
       OR to_regclass('public.fnet_document_filter') IS NULL
       OR to_regclass('public.fnet_document_diff') IS NULL
       OR to_regclass('public.fnet_document_pair') IS NULL
       OR to_regclass('public.fnet_document_body') IS NULL
       OR to_regprocedure('public.fnet_revision(bigint,timestamptz)') IS NULL THEN
        RAISE EXCEPTION '46_api_fidc_subordination_tracker.sql needs migrations 42 and 46 and the revision resolver from analytical 24';
    END IF;
END
$guard$;

CREATE OR REPLACE FUNCTION api.get_fidc_subordination_tracker(
    p_cnpjs text[] DEFAULT NULL,
    p_date_from date DEFAULT NULL,
    p_date_to date DEFAULT NULL,
    p_as_of_date timestamptz DEFAULT NULL,
    p_include_restatement_meta boolean DEFAULT true,
    p_limit integer DEFAULT 200
)
RETURNS TABLE (
    cnpj text,
    period date,
    classe_serie text,
    tranche_tier text,
    qt_cota numeric,
    vl_cota numeric,
    implied_tranche_pl numeric,
    fund_vl_patrim_liq numeric,
    fund_vl_total numeric,
    fund_vl_inadimpl numeric,
    subordination_ratio_pct numeric,
    subordinated_plus_mezz_ratio_pct numeric,
    cushion_vs_min_bps numeric,
    vl_rentab_mes numeric,
    pr_desemp_esperado numeric,
    pr_desemp_real numeric,
    fetched_at timestamptz,
    restatement_count integer,
    latest_restatement_delivered_at timestamptz,
    latest_restatement_version integer,
    has_fnet_diff boolean,
    missing_source_fields text[]
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
-- Preserve the previous signed-only budget through PostgREST.
SET statement_timeout = '8s'
AS $fn$
#variable_conflict use_column
DECLARE
    v_cnpjs               text[] := NULL;
    v_raw_cnpj            text;
    v_clean_cnpj          text;
    v_as_of               timestamptz := COALESCE(p_as_of_date, now());
    v_include_restatement boolean := COALESCE(p_include_restatement_meta, true);
    v_probe_count         integer;
BEGIN
    -- 1. Parameter validation (all raise ERRCODE = '22023').
    IF p_limit IS NULL OR p_limit < 1 OR p_limit > 1000 THEN
        RAISE EXCEPTION 'SILO_LIMIT_EXCEEDED: p_limit must be between 1 and 1000 (got %)', p_limit
            USING ERRCODE = '22023';
    END IF;

    IF p_cnpjs IS NOT NULL AND cardinality(p_cnpjs) > 0 THEN
        v_cnpjs := ARRAY[]::text[];
        FOREACH v_raw_cnpj IN ARRAY p_cnpjs LOOP
            IF v_raw_cnpj IS NULL THEN
                RAISE EXCEPTION 'SILO_INVALID_CNPJ: invalid CNPJ input %', v_raw_cnpj
                    USING ERRCODE = '22023';
            END IF;
            v_clean_cnpj := regexp_replace(v_raw_cnpj, '\D', '', 'g');
            IF v_clean_cnpj !~ '^[0-9]{14}$' THEN
                RAISE EXCEPTION 'SILO_INVALID_CNPJ: invalid CNPJ input %', v_raw_cnpj
                    USING ERRCODE = '22023';
            END IF;
            v_cnpjs := array_append(v_cnpjs, v_clean_cnpj);
        END LOOP;
    END IF;

    IF (v_cnpjs IS NULL OR cardinality(v_cnpjs) = 0) AND p_date_from IS NULL THEN
        RAISE EXCEPTION 'SILO_INVALID_FILTER: provide p_cnpjs or p_date_from/p_date_to'
            USING ERRCODE = '22023';
    END IF;

    IF p_date_from IS NOT NULL AND p_date_to IS NOT NULL AND p_date_from > p_date_to THEN
        RAISE EXCEPTION 'SILO_INVALID_DATE_RANGE: p_date_from (%) > p_date_to (%)', p_date_from, p_date_to
            USING ERRCODE = '22023';
    END IF;

    -- 2. Pre-return LIMIT 1001 probe BEFORE returning rows.
    SELECT count(*)::integer
      INTO v_probe_count
      FROM (
          SELECT 1
            FROM public.cvm_fidc_tranche t
           WHERE (v_cnpjs IS NULL OR t.cnpj = ANY(v_cnpjs))
             AND (p_date_from IS NULL OR t.period >= p_date_from)
             AND (p_date_to   IS NULL OR t.period <= p_date_to)
             AND t.fetched_at <= v_as_of
           LIMIT 1001
      ) probe;

    IF v_probe_count > 1000 THEN
        RAISE EXCEPTION 'SILO_ROW_CAP_EXCEEDED: query matched more than 1000 rows; narrow p_cnpjs or date range'
            USING ERRCODE = '22023';
    END IF;

    IF v_probe_count > p_limit THEN
        RAISE EXCEPTION 'SILO_LIMIT_EXCEEDED: query matched % rows which exceeds p_limit=%', v_probe_count, p_limit
            USING ERRCODE = '22023';
    END IF;

    -- 3. Data join, subordination calculations, and optional FNET enrichment.
    RETURN QUERY
    WITH base AS (
        SELECT
            t.cnpj,
            t.period,
            t.classe_serie,
            CASE
                WHEN t.classe_serie ILIKE '%senior%' OR t.classe_serie ILIKE '%sênior%' THEN 'senior'::text
                WHEN t.classe_serie ILIKE '%mezanino%' OR t.classe_serie ILIKE '%mezz%' THEN 'mezanino'::text
                WHEN t.classe_serie ILIKE '%subordinad%' THEN 'subordinada'::text
                ELSE 'other'::text
            END AS tranche_tier,
            t.qt_cota::numeric AS qt_cota,
            t.vl_cota::numeric AS vl_cota,
            CASE
                WHEN t.qt_cota IS NOT NULL AND t.vl_cota IS NOT NULL THEN (t.qt_cota * t.vl_cota)::numeric
                ELSE NULL::numeric
            END AS implied_tranche_pl,
            m.vl_patrim_liq::numeric AS fund_vl_patrim_liq,
            m.vl_total::numeric AS fund_vl_total,
            m.vl_inadimpl::numeric AS fund_vl_inadimpl,
            t.vl_rentab_mes::numeric AS vl_rentab_mes,
            t.pr_desemp_esperado::numeric AS pr_desemp_esperado,
            t.pr_desemp_real::numeric AS pr_desemp_real,
            t.fetched_at
        FROM public.cvm_fidc_tranche t
        LEFT JOIN public.cvm_fidc_mensal m
               ON m.cnpj = t.cnpj
              AND m.period = t.period
              AND m.fetched_at <= v_as_of
        WHERE (v_cnpjs IS NULL OR t.cnpj = ANY(v_cnpjs))
          AND (p_date_from IS NULL OR t.period >= p_date_from)
          AND (p_date_to   IS NULL OR t.period <= p_date_to)
          AND t.fetched_at <= v_as_of
    ),
    windowed AS (
        SELECT
            b.*,
            SUM(b.implied_tranche_pl) OVER (PARTITION BY b.cnpj, b.period) AS total_implied_pl,
            SUM(CASE WHEN b.tranche_tier = 'subordinada' THEN b.implied_tranche_pl END)
                OVER (PARTITION BY b.cnpj, b.period) AS sub_implied_pl,
            SUM(CASE WHEN b.tranche_tier IN ('subordinada', 'mezanino') THEN b.implied_tranche_pl END)
                OVER (PARTITION BY b.cnpj, b.period) AS sub_plus_mezz_pl
        FROM base b
    ),
    scored AS (
        SELECT
            w.cnpj,
            w.period,
            w.classe_serie,
            w.tranche_tier,
            w.qt_cota,
            w.vl_cota,
            w.implied_tranche_pl,
            w.fund_vl_patrim_liq,
            w.fund_vl_total,
            w.fund_vl_inadimpl,
            CASE
                WHEN w.total_implied_pl > 0 AND w.sub_implied_pl IS NOT NULL
                    THEN ROUND((w.sub_implied_pl / w.total_implied_pl) * 100.0, 4)
                ELSE NULL::numeric
            END AS subordination_ratio_pct,
            CASE
                WHEN w.total_implied_pl > 0 AND w.sub_plus_mezz_pl IS NOT NULL
                    THEN ROUND((w.sub_plus_mezz_pl / w.total_implied_pl) * 100.0, 4)
                ELSE NULL::numeric
            END AS subordinated_plus_mezz_ratio_pct,
            NULL::numeric AS cushion_vs_min_bps,
            w.vl_rentab_mes,
            w.pr_desemp_esperado,
            w.pr_desemp_real,
            w.fetched_at
        FROM windowed w
    ),
    restatement_agg AS (
        SELECT
            f.filter_value AS cnpj,
            date_trunc('month', d.reference_date::timestamp)::date AS period,
            COUNT(DISTINCT d.fnet_id)::integer AS restatement_count,
            MAX(d.delivered_at AT TIME ZONE 'America/Sao_Paulo') AS latest_restatement_delivered_at,
            MAX(d.versao)::integer AS latest_restatement_version,
            BOOL_OR(rev.diff_status = 'compared' AND rev.n_fields_changed > 0) AS has_fnet_diff
        FROM (SELECT DISTINCT b.cnpj, date_trunc('month', b.period::timestamp)::date AS period
              FROM base b) bp
        JOIN public.fnet_document_filter f
          ON f.filter_name = 'cnpjFundo'
         AND f.filter_value = bp.cnpj
        JOIN public.fnet_document d
          ON d.fnet_id = f.fnet_id
        LEFT JOIN LATERAL public.fnet_revision(d.fnet_id, v_as_of) rev
          ON rev.cnpj = f.filter_value
        WHERE v_include_restatement
          AND f.fetched_at <= v_as_of AND d.fetched_at <= v_as_of
          AND d.versao > 1
          AND d.reference_date IS NOT NULL
          AND date_trunc('month', d.reference_date::timestamp)::date = bp.period
          AND (d.delivered_at AT TIME ZONE 'America/Sao_Paulo') <= v_as_of
        GROUP BY f.filter_value, date_trunc('month', d.reference_date::timestamp)::date
    )
    SELECT
        s.cnpj,
        s.period,
        s.classe_serie,
        s.tranche_tier,
        s.qt_cota,
        s.vl_cota,
        s.implied_tranche_pl,
        s.fund_vl_patrim_liq,
        s.fund_vl_total,
        s.fund_vl_inadimpl,
        s.subordination_ratio_pct,
        s.subordinated_plus_mezz_ratio_pct,
        s.cushion_vs_min_bps,
        s.vl_rentab_mes,
        s.pr_desemp_esperado,
        s.pr_desemp_real,
        s.fetched_at,
        CASE WHEN v_include_restatement THEN COALESCE(r.restatement_count, 0) ELSE NULL::integer END AS restatement_count,
        CASE WHEN v_include_restatement THEN r.latest_restatement_delivered_at ELSE NULL::timestamptz END AS latest_restatement_delivered_at,
        CASE WHEN v_include_restatement THEN r.latest_restatement_version ELSE NULL::integer END AS latest_restatement_version,
        CASE WHEN v_include_restatement THEN COALESCE(r.has_fnet_diff, false) ELSE NULL::boolean END AS has_fnet_diff,
        array_remove(
            ARRAY[
                'min_subordination_pct'::text,
                'id_subclasse'::text,
                CASE WHEN s.qt_cota IS NULL THEN 'qt_cota'::text END,
                CASE WHEN s.vl_cota IS NULL THEN 'vl_cota'::text END,
                CASE WHEN s.fund_vl_patrim_liq IS NULL THEN 'fund_vl_patrim_liq'::text END,
                CASE WHEN s.vl_rentab_mes IS NULL THEN 'vl_rentab_mes'::text END,
                CASE WHEN s.subordination_ratio_pct IS NULL THEN 'subordination_ratio_pct'::text END
            ],
            NULL
        ) AS missing_source_fields
    FROM scored s
    LEFT JOIN restatement_agg r
           ON r.cnpj = s.cnpj
          AND r.period = date_trunc('month', s.period::timestamp)::date
    ORDER BY s.cnpj ASC, s.period ASC, s.classe_serie ASC;
END;
$fn$;

COMMENT ON FUNCTION api.get_fidc_subordination_tracker(text[], date, date, timestamptz, boolean, integer) IS
    'FIDC subordination tracker over public.cvm_fidc_tranche LEFT JOIN public.cvm_fidc_mensal with optional FNET restatement metadata (versao > 1) and diff presence. Classifies CVM-175-safe tranche tiers (senior, mezanino, subordinada, other), computes implied_tranche_pl and subordination ratios without silent zero-imputation (cushion_vs_min_bps stays NULL; missing_source_fields enumerates absent/NULL fields), bounds retained observations via p_as_of_date without reconstructing overwritten history, and enforces a pre-return LIMIT 1001 row-cap probe raising SQLSTATE 22023 above 1000 or p_limit.';

REVOKE ALL ON FUNCTION api.get_fidc_subordination_tracker(text[], date, date, timestamptz, boolean, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.get_fidc_subordination_tracker(text[], date, date, timestamptz, boolean, integer)
    TO api_gateway;

DO $grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'silo_api') THEN
        GRANT EXECUTE ON FUNCTION api.get_fidc_subordination_tracker(text[], date, date, timestamptz, boolean, integer)
            TO silo_api;
    END IF;
END
$grants$;

COMMIT;

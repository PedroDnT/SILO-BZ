-- =============================================================================
-- fidc_subordination_sentinel_checks.sql
-- Read-only Sentinel monitoring queries for FIDC subordination data quality
-- and B3 Fundos.NET (FNET) restatement activity.
--
-- Strictly READ-ONLY (SELECT only; no DDL or DML). Bounded to recent rolling
-- windows so every query stays within Sentinel's 30s statement_timeout.
--
-- Checks:
--   1. Monthly NULL-rate spikes in public.cvm_fidc_tranche (qt_cota, vl_cota)
--   2. Monthly NULL-rate spikes in public.cvm_fidc_mensal (vl_patrim_liq)
--   3. Rolling 12-month FNET FIDC restatement surges (versao > 1)
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Check 1: Monthly NULL-rate spikes in cvm_fidc_tranche (qt_cota, vl_cota)
-- Flags any month in the last 12 months where qt_cota or vl_cota NULL rate
-- exceeds 5% OR jumps more than 2 percentage points above its trailing 6-month
-- average.
-- -----------------------------------------------------------------------------
WITH monthly_tranche_nulls AS (
    SELECT
        t.period,
        COUNT(*) AS total_rows,
        COUNT(*) FILTER (WHERE t.qt_cota IS NULL) AS qt_cota_nulls,
        COUNT(*) FILTER (WHERE t.vl_cota IS NULL) AS vl_cota_nulls,
        ROUND(
            (COUNT(*) FILTER (WHERE t.qt_cota IS NULL)::numeric / NULLIF(COUNT(*), 0)) * 100.0,
            2
        ) AS qt_cota_null_pct,
        ROUND(
            (COUNT(*) FILTER (WHERE t.vl_cota IS NULL)::numeric / NULLIF(COUNT(*), 0)) * 100.0,
            2
        ) AS vl_cota_null_pct
    FROM public.cvm_fidc_tranche t
    WHERE t.period >= (date_trunc('month', CURRENT_DATE) - INTERVAL '18 months')::date
    GROUP BY t.period
),
with_baseline AS (
    SELECT
        m.*,
        ROUND(
            AVG(m.qt_cota_null_pct) OVER (
                ORDER BY m.period
                ROWS BETWEEN 6 PRECEDING AND 1 PRECEDING
            ),
            2
        ) AS qt_cota_trailing_6m_avg_pct,
        ROUND(
            AVG(m.vl_cota_null_pct) OVER (
                ORDER BY m.period
                ROWS BETWEEN 6 PRECEDING AND 1 PRECEDING
            ),
            2
        ) AS vl_cota_trailing_6m_avg_pct
    FROM monthly_tranche_nulls m
)
SELECT
    period,
    total_rows,
    qt_cota_nulls,
    qt_cota_null_pct,
    qt_cota_trailing_6m_avg_pct,
    vl_cota_nulls,
    vl_cota_null_pct,
    vl_cota_trailing_6m_avg_pct,
    (
        qt_cota_null_pct > 5.0
        OR vl_cota_null_pct > 5.0
        OR (qt_cota_trailing_6m_avg_pct IS NOT NULL AND (qt_cota_null_pct - qt_cota_trailing_6m_avg_pct) > 2.0)
        OR (vl_cota_trailing_6m_avg_pct IS NOT NULL AND (vl_cota_null_pct - vl_cota_trailing_6m_avg_pct) > 2.0)
    ) AS is_null_spike
FROM with_baseline
WHERE period >= (date_trunc('month', CURRENT_DATE) - INTERVAL '12 months')::date
ORDER BY period DESC;

-- -----------------------------------------------------------------------------
-- Check 2: Monthly NULL-rate spikes in cvm_fidc_mensal (vl_patrim_liq)
-- Flags any month in the last 12 months where vl_patrim_liq NULL rate exceeds
-- 5% OR jumps more than 2 percentage points above its trailing 6-month average.
-- -----------------------------------------------------------------------------
WITH monthly_mensal_nulls AS (
    SELECT
        m.period,
        COUNT(*) AS total_rows,
        COUNT(*) FILTER (WHERE m.vl_patrim_liq IS NULL) AS vl_patrim_liq_nulls,
        ROUND(
            (COUNT(*) FILTER (WHERE m.vl_patrim_liq IS NULL)::numeric / NULLIF(COUNT(*), 0)) * 100.0,
            2
        ) AS vl_patrim_liq_null_pct
    FROM public.cvm_fidc_mensal m
    WHERE m.period >= (date_trunc('month', CURRENT_DATE) - INTERVAL '18 months')::date
    GROUP BY m.period
),
with_baseline AS (
    SELECT
        m.*,
        ROUND(
            AVG(m.vl_patrim_liq_null_pct) OVER (
                ORDER BY m.period
                ROWS BETWEEN 6 PRECEDING AND 1 PRECEDING
            ),
            2
        ) AS trailing_6m_avg_pct
    FROM monthly_mensal_nulls m
)
SELECT
    period,
    total_rows,
    vl_patrim_liq_nulls,
    vl_patrim_liq_null_pct,
    trailing_6m_avg_pct,
    (
        vl_patrim_liq_null_pct > 5.0
        OR (trailing_6m_avg_pct IS NOT NULL AND (vl_patrim_liq_null_pct - trailing_6m_avg_pct) > 2.0)
    ) AS is_null_spike
FROM with_baseline
WHERE period >= (date_trunc('month', CURRENT_DATE) - INTERVAL '12 months')::date
ORDER BY period DESC;

-- -----------------------------------------------------------------------------
-- Check 3: Rolling 12-month FNET FIDC restatement surges (versao > 1)
-- Aggregates FIDC (tipoFundo = '2') restatements by delivery month
-- (delivered_at is stored in America/Sao_Paulo local time) over the last 18
-- months to compute a trailing 6-month baseline, then surfaces the last 12
-- months with surge_ratio >= 1.5 flagged.
-- -----------------------------------------------------------------------------
WITH monthly_fnet_restatements AS (
    SELECT
        date_trunc('month', d.delivered_at)::date AS delivery_month,
        COUNT(DISTINCT d.fnet_id) AS restatement_docs,
        COUNT(DISTINCT d.fnet_id) FILTER (WHERE d.modalidade = 'RC') AS cvm_required_rc_docs,
        COUNT(DISTINCT d.fnet_id) FILTER (WHERE d.modalidade = 'RE') AS voluntary_re_docs,
        COUNT(DISTINCT cf.filter_value) AS distinct_linked_funds
    FROM public.fnet_document d
    JOIN public.fnet_document_filter tf
      ON tf.fnet_id = d.fnet_id
     AND tf.filter_name = 'tipoFundo'
     AND tf.filter_value = '2'
    LEFT JOIN public.fnet_document_filter cf
           ON cf.fnet_id = d.fnet_id
          AND cf.filter_name = 'cnpjFundo'
    WHERE d.versao > 1
      AND d.delivered_at >= (date_trunc('month', CURRENT_DATE) - INTERVAL '18 months')::timestamp
    GROUP BY date_trunc('month', d.delivered_at)::date
),
with_baseline AS (
    SELECT
        r.*,
        ROUND(
            AVG(r.restatement_docs::numeric) OVER (
                ORDER BY r.delivery_month
                ROWS BETWEEN 6 PRECEDING AND 1 PRECEDING
            ),
            2
        ) AS trailing_6m_avg_docs
    FROM monthly_fnet_restatements r
)
SELECT
    delivery_month,
    restatement_docs,
    cvm_required_rc_docs,
    voluntary_re_docs,
    distinct_linked_funds,
    trailing_6m_avg_docs,
    CASE
        WHEN trailing_6m_avg_docs > 0
            THEN ROUND(restatement_docs::numeric / trailing_6m_avg_docs, 2)
        ELSE NULL
    END AS surge_ratio,
    (
        trailing_6m_avg_docs > 0
        AND (restatement_docs::numeric / trailing_6m_avg_docs) >= 1.5
    ) AS is_restatement_surge
FROM with_baseline
WHERE delivery_month >= (date_trunc('month', CURRENT_DATE) - INTERVAL '12 months')::date
ORDER BY delivery_month DESC;

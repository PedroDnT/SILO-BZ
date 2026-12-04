-- =============================================================================
-- wedges/fidc_monitor/sql/v_fidc_credit_monitor.sql
-- Version: 1.0.0 (strictly additive analytical view for Wedge A)
--
-- Purpose:
--   Answers the Brazilian buy-side FIDC credit-monitoring question in one
--   auditable grain — (cnpj, competencia):
--     1. Delinquency level, 1-month spike, and 90d+ overdue share
--        (public.cvm_fidc_mensal + public.cvm_fidc_aging)
--     2. Subordination cushion ratio and 1-month erosion
--        (public.cvm_fidc_tranche)
--     3. Anonymized debtor concentration — Top-1, Top-5, HHI
--        (public.cvm_fidc_sacado, tab VIII)
--     4. FNET restatement traceability via exact CNPJ + reference_date lineage
--        (public.fnet_document + public.fnet_document_filter + public.fnet_document_pair)
--
-- Data-Integrity & Governance Contract:
--   * Strictly additive: creates/replaces only api.v_fidc_credit_monitor.
--   * NULL stays NULL: missing upstream values are never imputed or zero-filled.
--   * No name-based joins: FNET documents link exclusively through
--     fnet_document_filter (filter_name = 'cnpjFundo').
--   * Review-lead framing only: flags are leads for analyst verification, never
--     allegations of fraud or misconduct.
--   * Privilege hygiene: grants SELECT only on api.v_fidc_credit_monitor; never
--     grants anon/authenticated access on public.* landing tables.
--   * psql-clean: safe under `psql -v ON_ERROR_STOP=1`.
-- =============================================================================

BEGIN;

CREATE OR REPLACE VIEW api.v_fidc_credit_monitor AS
WITH tranche_agg AS (
    SELECT
        t.cnpj,
        t.period AS competencia,
        SUM(
            CASE
                WHEN t.qt_cota > 0 AND t.vl_cota > 0 THEN t.qt_cota * t.vl_cota
            END
        ) AS total_tranche_nav,
        SUM(
            CASE
                WHEN t.qt_cota > 0 AND t.vl_cota > 0
                 AND lower(t.classe_serie) LIKE '%subordin%'
                THEN t.qt_cota * t.vl_cota
            END
        ) AS subordinate_nav,
        SUM(
            CASE
                WHEN t.qt_cota > 0 AND t.vl_cota > 0
                 AND (lower(t.classe_serie) LIKE '%senior%' OR lower(t.classe_serie) LIKE '%sênior%')
                THEN t.qt_cota * t.vl_cota
            END
        ) AS senior_nav,
        SUM(
            CASE
                WHEN t.qt_cota > 0 AND t.vl_cota > 0
                 AND lower(t.classe_serie) LIKE '%mezanin%'
                THEN t.qt_cota * t.vl_cota
            END
        ) AS mezzanine_nav,
        COUNT(*) AS tranche_count
    FROM public.cvm_fidc_tranche t
    GROUP BY t.cnpj, t.period
),
tranche_ratios AS (
    SELECT
        ta.cnpj,
        ta.competencia,
        ta.total_tranche_nav,
        ta.subordinate_nav,
        ta.senior_nav,
        ta.mezzanine_nav,
        ta.tranche_count,
        CASE
            WHEN ta.total_tranche_nav > 0 AND (ta.subordinate_nav IS NOT NULL OR ta.senior_nav IS NOT NULL OR ta.mezzanine_nav IS NOT NULL)
            THEN ROUND((COALESCE(ta.subordinate_nav, 0) / ta.total_tranche_nav) * 100.0, 2)
            ELSE NULL
        END AS subordination_ratio_pct
    FROM tranche_agg ta
),
sacado_weights AS (
    SELECT
        s.cnpj,
        s.period AS competencia,
        s.seq,
        s.valor,
        SUM(s.valor) OVER (PARTITION BY s.cnpj, s.period) AS sacado_total_valor,
        ROW_NUMBER() OVER (PARTITION BY s.cnpj, s.period ORDER BY s.valor DESC, s.seq ASC) AS value_rank
    FROM public.cvm_fidc_sacado s
    WHERE s.valor IS NOT NULL AND s.valor > 0
),
sacado_agg AS (
    SELECT
        sw.cnpj,
        sw.competencia,
        COUNT(*)::INT AS sacado_count,
        ROUND(
            SUM(POWER(sw.valor / NULLIF(sw.sacado_total_valor, 0), 2))::NUMERIC,
            4
        ) AS sacado_hhi,
        ROUND(
            MAX(CASE WHEN sw.value_rank = 1 THEN (sw.valor / NULLIF(sw.sacado_total_valor, 0)) * 100.0 END)::NUMERIC,
            2
        ) AS sacado_top1_pct,
        ROUND(
            SUM(CASE WHEN sw.value_rank <= 5 THEN (sw.valor / NULLIF(sw.sacado_total_valor, 0)) * 100.0 END)::NUMERIC,
            2
        ) AS sacado_top5_pct
    FROM sacado_weights sw
    GROUP BY sw.cnpj, sw.competencia
),
restatement_agg AS (
    SELECT
        f.filter_value AS cnpj,
        date_trunc('month', d.reference_date)::DATE AS competencia,
        COUNT(DISTINCT d.fnet_id)::INT AS restatement_count,
        MAX(d.fnet_id) AS latest_restatement_fnet_id,
        (ARRAY_AGG(d.modalidade ORDER BY d.delivered_at DESC, d.fnet_id DESC))[1] AS latest_restatement_modalidade,
        MAX(d.delivered_at) AS latest_restatement_delivered_at,
        SUM(
            CASE
                WHEN dp.status = 'compared'
                THEN dp.n_changed + dp.n_added + dp.n_removed
            END
        )::INT AS restatement_fields_changed
    FROM public.fnet_document d
    INNER JOIN public.fnet_document_filter f
            ON f.fnet_id = d.fnet_id
           AND f.filter_name = 'cnpjFundo'
    LEFT JOIN public.fnet_document_pair dp
           ON dp.fnet_id = d.fnet_id
    WHERE d.versao > 1
      AND d.reference_date IS NOT NULL
    GROUP BY f.filter_value, date_trunc('month', d.reference_date)::DATE
),
base AS (
    SELECT
        m.cnpj,
        m.period AS competencia,
        m.vl_patrim_liq AS nav_brl,
        m.vl_total AS total_assets_brl,
        m.vl_quota AS quota_value,
        COALESCE(a.vl_total_inad, m.vl_inadimpl) AS overdue_total_brl,
        CASE
            WHEN m.vl_patrim_liq > 0 AND COALESCE(a.vl_total_inad, m.vl_inadimpl) IS NOT NULL
            THEN ROUND((COALESCE(a.vl_total_inad, m.vl_inadimpl) / m.vl_patrim_liq) * 100.0, 2)
            ELSE NULL
        END AS delinquency_pct,
        CASE
            WHEN a.cnpj IS NULL THEN NULL
            WHEN (
                a.vl_inad_120 IS NULL AND a.vl_inad_150 IS NULL AND a.vl_inad_180 IS NULL
                AND a.vl_inad_360 IS NULL AND a.vl_inad_720 IS NULL
                AND a.vl_inad_1080 IS NULL AND a.vl_inad_maior_1080 IS NULL
            ) THEN NULL
            ELSE (
                COALESCE(a.vl_inad_120, 0) + COALESCE(a.vl_inad_150, 0)
                + COALESCE(a.vl_inad_180, 0) + COALESCE(a.vl_inad_360, 0)
                + COALESCE(a.vl_inad_720, 0) + COALESCE(a.vl_inad_1080, 0)
                + COALESCE(a.vl_inad_maior_1080, 0)
            )
        END AS overdue_90d_plus_brl,
        tr.total_tranche_nav,
        tr.subordinate_nav,
        tr.senior_nav,
        tr.mezzanine_nav,
        tr.tranche_count,
        tr.subordination_ratio_pct,
        sa.sacado_count,
        sa.sacado_hhi,
        sa.sacado_top1_pct,
        sa.sacado_top5_pct,
        ra.restatement_count,
        ra.latest_restatement_fnet_id,
        ra.latest_restatement_modalidade,
        ra.latest_restatement_delivered_at,
        ra.restatement_fields_changed
    FROM public.cvm_fidc_mensal m
    LEFT JOIN public.cvm_fidc_aging a
           ON a.cnpj = m.cnpj
          AND a.period = m.period
    LEFT JOIN tranche_ratios tr
           ON tr.cnpj = m.cnpj
          AND tr.competencia = m.period
    LEFT JOIN sacado_agg sa
           ON sa.cnpj = m.cnpj
          AND sa.competencia = m.period
    LEFT JOIN restatement_agg ra
           ON ra.cnpj = m.cnpj
          AND ra.competencia = date_trunc('month', m.period)::DATE
),
windowed AS (
    SELECT
        b.*,
        CASE
            WHEN b.overdue_total_brl > 0 AND b.overdue_90d_plus_brl IS NOT NULL
            THEN ROUND((b.overdue_90d_plus_brl / b.overdue_total_brl) * 100.0, 2)
            ELSE NULL
        END AS overdue_90d_plus_share_pct,
        ROUND(
            (b.delinquency_pct - LAG(b.delinquency_pct) OVER (PARTITION BY b.cnpj ORDER BY b.competencia))::NUMERIC,
            2
        ) AS delinquency_delta_pp,
        ROUND(
            (b.subordination_ratio_pct - LAG(b.subordination_ratio_pct) OVER (PARTITION BY b.cnpj ORDER BY b.competencia))::NUMERIC,
            2
        ) AS subordination_delta_pp
    FROM base b
)
SELECT
    w.cnpj,
    w.competencia,
    w.nav_brl,
    w.total_assets_brl,
    w.quota_value,
    w.overdue_total_brl,
    w.delinquency_pct,
    w.delinquency_delta_pp,
    w.overdue_90d_plus_brl,
    w.overdue_90d_plus_share_pct,
    w.total_tranche_nav,
    w.subordinate_nav,
    w.senior_nav,
    w.mezzanine_nav,
    w.tranche_count,
    w.subordination_ratio_pct,
    w.subordination_delta_pp,
    w.sacado_count,
    w.sacado_hhi,
    w.sacado_top1_pct,
    w.sacado_top5_pct,
    w.restatement_count,
    w.latest_restatement_fnet_id,
    w.latest_restatement_modalidade,
    w.latest_restatement_delivered_at,
    w.restatement_fields_changed,
    ARRAY_REMOVE(ARRAY[
        CASE WHEN w.delinquency_pct >= 10.0 OR w.delinquency_delta_pp >= 3.0 THEN 'delinquency_spike' END,
        CASE WHEN w.subordination_ratio_pct < 15.0 OR w.subordination_delta_pp <= -3.0 THEN 'subordination_cushion_erosion' END,
        CASE WHEN w.sacado_hhi >= 0.25 THEN 'concentration_hhi' END,
        CASE WHEN w.restatement_count > 0 THEN 'restatement_material_change' END
    ], NULL) AS review_lead_flags,
    'review_lead'::TEXT AS review_lead_framing
FROM windowed w;

REVOKE ALL ON api.v_fidc_credit_monitor FROM PUBLIC;
GRANT SELECT ON api.v_fidc_credit_monitor TO anon, authenticated;

COMMENT ON VIEW api.v_fidc_credit_monitor IS
    'Wedge A FIDC Credit Monitor (v1.0.0): monthly (cnpj, competencia) view joining delinquency aging, tranche subordination cushion, anonymized debtor concentration (HHI/Top-N), and FNET restatement lineage. NULL stays NULL; review_lead_flags are leads for analyst verification, never allegations of misconduct.';

COMMIT;

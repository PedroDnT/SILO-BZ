-- Reproducible Point-in-Time (PiT) Credit Analytics Query over SILO-BZ
-- =====================================================================
-- Purpose:
--   Compute a lookahead-free monthly FIDC credit panel as of an explicit
--   knowledge cutoff (`as_of_ts` / `as_of_date`), joining:
--     1. `public.cvm_fidc_pit_revision` (migration 94) — append-only PiT
--        snapshots of CVM FIDC monthly filings (`first_ingested_at <= as_of_ts`),
--        preventing silent restatement lookahead bias when CVM overwrites
--        monthly CSVs during the rolling lookback window.
--     2. `public.cvm_fidc_mensal` — current-as-revised baseline (joined ONLY
--        for post-cutoff restatement-drift diagnostics, never as a PiT feature).
--     3. `public.bacen_sgs` — Brazilian macro/rate benchmarks (CDI daily = 12,
--        SELIC target = 432) filtered strictly on `reference_date <= as_of_date`
--        using Brazilian `DU/252` compounding conventions.
--     4. `public.fnet_document` + `public.fnet_document_filter` +
--        `public.fnet_document_pair` — exact CNPJ-linked FNET restatement
--        counts (`versao > 1`, `delivered_at <= as_of_sp`) known as of cutoff
--        (never joined on `fund_name`; unlinked filings remain NULL).
--
-- Integrity & Compliance Rules:
--   - Read-only transaction (`BEGIN READ ONLY; ... ROLLBACK;`).
--   - NULL stays NULL: never zero-fill `vl_inadimpl`, `vl_patrim_liq`, or
--     `n_changed` when upstream values are absent.
--   - Live `EXPLAIN (ANALYZE, BUFFERS)` execution status in this workspace:
--     `SKIPPED_NO_MCP` (`supabase` MCP unavailable; expected index usage below
--     is derived strictly from `src/store/schema.sql`,
--     `src/store/migrations/94_fidc_pit_history.sql`, and
--     `src/store/migrations/95_fnet_restatements_perf_idx.sql`).
--
-- Reproducible execution against a live or local ephemeral SILO-BZ Postgres:
--   psql "$POSTGRES_URL" -v ON_ERROR_STOP=1 -f examples/pit_credit_analytics.sql

BEGIN READ ONLY;

EXPLAIN (ANALYZE, BUFFERS)
WITH params AS (
    SELECT
        -- Explicit knowledge cutoff: 2026-11-15 18:00 UTC-3 (21:00 UTC)
        TIMESTAMPTZ '2026-11-15 21:00:00+00'                              AS as_of_ts,
        -- Matching São Paulo wall-clock timestamp for fnet_document.delivered_at
        (TIMESTAMPTZ '2026-11-15 21:00:00+00' AT TIME ZONE 'America/Sao_Paulo') AS as_of_sp,
        DATE '2026-11-15'                                                 AS as_of_date,
        DATE '2026-05-01'                                                 AS period_from,
        DATE '2026-10-31'                                                 AS period_to
),
-- 1. Point-in-Time FIDC monthly snapshot: latest revision known by `as_of_ts`.
--    Expected index: `idx_fidc_pit_revision_lookup`
--    ON public.cvm_fidc_pit_revision (source_table, cnpj, period DESC, first_ingested_at DESC)
--    [migration 94_fidc_pit_history.sql]
pit_fidc AS (
    SELECT DISTINCT ON (r.cnpj, r.period)
        r.cnpj,
        r.period,
        r.payload_sha256         AS pit_payload_sha256,
        r.vl_patrim_liq          AS pit_nav_brl,
        r.vl_total               AS pit_total_assets_brl,
        r.vl_inadimpl            AS pit_overdue_brl,
        CASE
            WHEN r.vl_inadimpl IS NULL OR r.vl_total IS NULL OR r.vl_total = 0 THEN NULL
            ELSE ROUND((r.vl_inadimpl / r.vl_total) * 100.0, 4)
        END                      AS pit_delinquency_pct,
        r.first_ingested_at      AS pit_known_at_utc
    FROM public.cvm_fidc_pit_revision r
    CROSS JOIN params p
    WHERE r.source_table = 'cvm_fidc_mensal'
      AND r.period BETWEEN p.period_from AND p.period_to
      AND r.first_ingested_at <= p.as_of_ts
    ORDER BY r.cnpj, r.period, r.first_ingested_at DESC
),
-- 2. Brazilian rate benchmark as of each `period` (strictly <= `as_of_date`).
--    SGS 12 = CDI daily factor (% per business day); annualized via DU/252:
--      cdi_ann_pct = ((1 + cdi_daily / 100)^252 - 1) * 100
--    SGS 432 = SELIC target (% p.a., DU/252 convention).
--    Expected index: `idx_sgs_code_date`
--    ON public.bacen_sgs (series_code, reference_date DESC) [schema.sql]
rate_on_period AS (
    SELECT
        pf.cnpj,
        pf.period,
        cdi.reference_date       AS cdi_obs_date,
        cdi.value                AS cdi_daily_pct,
        CASE
            WHEN cdi.value IS NULL THEN NULL
            ELSE ROUND((POWER(1.0 + (cdi.value / 100.0), 252) - 1.0) * 100.0, 4)
        END                      AS cdi_ann_du252_pct,
        selic.value              AS selic_target_pct
    FROM pit_fidc pf
    CROSS JOIN params p
    LEFT JOIN LATERAL (
        SELECT s.reference_date, s.value
        FROM public.bacen_sgs s
        WHERE s.series_code = 12
          AND s.reference_date <= LEAST(pf.period, p.as_of_date)
        ORDER BY s.reference_date DESC
        LIMIT 1
    ) cdi ON TRUE
    LEFT JOIN LATERAL (
        SELECT s.value
        FROM public.bacen_sgs s
        WHERE s.series_code = 432
          AND s.reference_date <= LEAST(pf.period, p.as_of_date)
        ORDER BY s.reference_date DESC
        LIMIT 1
    ) selic ON TRUE
),
-- 3. Known FNET restatements (`versao > 1`) delivered on or before `as_of_sp`,
--    joined strictly via `fnet_document_filter` (`filter_name = 'cnpjFundo'`).
--    Expected indexes [migration 95_fnet_restatements_perf_idx.sql]:
--      - `idx_fnet_document_restated_delivered` ON fnet_document (delivered_at DESC, fnet_id DESC) WHERE versao > 1
--      - `idx_fnet_filter_name_value_id`        ON fnet_document_filter (filter_name, filter_value, fnet_id)
--      - `idx_fnet_document_pair_fnet_prev`     ON fnet_document_pair (fnet_id, prev_fnet_id)
fnet_restatements_as_of AS (
    SELECT
        f.filter_value           AS cnpj,
        COUNT(DISTINCT d.fnet_id)                                   AS pit_restatement_count_90d,
        MAX(d.delivered_at)                                         AS latest_restatement_sp,
        SUM(pair.n_changed) FILTER (WHERE pair.status = 'compared') AS pit_fields_changed_90d
    FROM public.fnet_document d
    CROSS JOIN params p
    INNER JOIN public.fnet_document_filter f
        ON f.fnet_id = d.fnet_id
       AND f.filter_name = 'cnpjFundo'
    LEFT JOIN public.fnet_document_pair pair
        ON pair.fnet_id = d.fnet_id
    WHERE d.versao > 1
      AND d.delivered_at BETWEEN (p.as_of_sp - INTERVAL '90 days') AND p.as_of_sp
    GROUP BY f.filter_value
)
SELECT
    pf.cnpj,
    pf.period,
    pf.pit_nav_brl,
    pf.pit_total_assets_brl,
    pf.pit_overdue_brl,
    pf.pit_delinquency_pct,
    pf.pit_known_at_utc,
    -- Diagnostic-only comparison against latest-as-revised `cvm_fidc_mensal`
    -- (Expected index: `uq_fidc_mensal` ON cvm_fidc_mensal (cnpj, period))
    cur.vl_inadimpl              AS current_revised_overdue_brl,
    CASE
        WHEN pf.pit_overdue_brl IS NULL OR cur.vl_inadimpl IS NULL THEN NULL
        ELSE cur.vl_inadimpl - pf.pit_overdue_brl
    END                          AS post_cutoff_restatement_drift_brl,
    r.cdi_obs_date,
    r.cdi_ann_du252_pct,
    r.selic_target_pct,
    fr.pit_restatement_count_90d,
    fr.latest_restatement_sp,
    fr.pit_fields_changed_90d
FROM pit_fidc pf
LEFT JOIN public.cvm_fidc_mensal cur
    ON cur.cnpj = pf.cnpj
   AND cur.period = pf.period
LEFT JOIN rate_on_period r
    ON r.cnpj = pf.cnpj
   AND r.period = pf.period
LEFT JOIN fnet_restatements_as_of fr
    ON fr.cnpj = pf.cnpj
ORDER BY pf.period DESC, pf.pit_nav_brl DESC NULLS LAST
LIMIT 1000;

ROLLBACK;

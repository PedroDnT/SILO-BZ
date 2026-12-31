-- Filing-backed special situations observations. Only CVM and FNET filings.
-- The API methods are read-only and keep landing tables private. The screens
-- refuse requests that match more than one page before selecting the top N.

BEGIN;
SET statement_timeout = '30s';

CREATE OR REPLACE FUNCTION api.signal_carveout_events(
    p_focus TEXT DEFAULT NULL,
    p_days_back INTEGER DEFAULT 90,
    p_limit INTEGER DEFAULT 15
)
RETURNS TABLE (
    asset_type TEXT,
    event_type TEXT,
    entity_id TEXT,
    evidence_date DATE,
    source_url TEXT,
    details JSONB
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
SET statement_timeout = '8s'
AS $fn$
#variable_conflict use_column
BEGIN
    IF p_focus IS NOT NULL AND p_focus NOT IN
       ('fii', 'fidc', 'cri', 'cra', 'ots', 'fnet', 'fidc_delinquency', 'securit') THEN
        RAISE EXCEPTION 'signal_carveout_events: invalid focus %', p_focus USING ERRCODE = '22023';
    END IF;
    IF p_days_back IS NULL OR p_days_back NOT BETWEEN 1 AND 90
       OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
        RAISE EXCEPTION 'signal_carveout_events: days_back must be 1..90 and limit 1..1000'
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
-- BEGIN CARVEOUT SELECT
    WITH bounds AS (
        SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date AS as_of
    ), fnet_metadata AS MATERIALIZED (
        SELECT d.fnet_id, d.delivered_at, d.fund_name, d.categoria, d.tipo_documento,
               d.especie, d.reference_raw, d.reference_date, d.versao, d.modalidade, d.status,
               substring(lower(concat_ws(' ', d.categoria, d.tipo_documento, d.especie)) FROM
                   'assembl[eé]ia|fato relevante|waiver|evento de avalia[çc][ãa]o|liquida[çc][ãa]o|vencimento antecipado|inadimplemento|reestrutura[çc][ãa]o'
               ) AS matched_label
        FROM public.fnet_document d, bounds b
        WHERE (p_focus IS NULL OR p_focus IN ('fii', 'fidc', 'fnet'))
          AND d.delivered_at >= b.as_of - 89
          AND d.delivered_at < b.as_of + 1
          AND d.status IS DISTINCT FROM 'CC'
    ), fnet_filings AS MATERIALIZED (
        SELECT d.*, c.filter_value AS fund_cnpj, family.asset_type
        FROM fnet_metadata d
        LEFT JOIN LATERAL (
            SELECT f.filter_value FROM public.fnet_document_filter f
            WHERE f.fnet_id = d.fnet_id AND f.filter_name = 'cnpjFundo'
            OFFSET 0
        ) c ON TRUE
        JOIN LATERAL (
            -- Confirm the family by a recorded FNET filter or a registry row
            -- linked on that exact class CNPJ. A conflicting family abstains.
            SELECT min(e.asset_type) AS asset_type
            FROM (
                SELECT CASE f.filter_value WHEN '1' THEN 'fii' WHEN '2' THEN 'fidc'
                                           ELSE 'other' END AS asset_type
                FROM public.fnet_document_filter f
                WHERE f.fnet_id = d.fnet_id AND f.filter_name = 'tipoFundo'
                UNION ALL
                SELECT CASE r.tipo_classe
                           WHEN 'Classes de Cotas de Fundos FII' THEN 'fii'
                           WHEN 'Classes de Cotas de Fundos FIDC' THEN 'fidc'
                           ELSE 'other'
                       END
                FROM public.cvm_registro_classe r
                WHERE r.cnpj_classe = c.filter_value
            ) e
            HAVING count(DISTINCT e.asset_type) = 1
        ) family ON family.asset_type IN ('fii', 'fidc')
        WHERE (d.versao > 1 OR d.matched_label IS NOT NULL)
          AND (p_focus IS NULL OR p_focus = 'fnet' OR family.asset_type = p_focus)
    ), refilings AS (
        SELECT f.asset_type, f.fund_cnpj, count(*) AS count_90d,
               max(f.delivered_at) AS last_delivery,
               (array_agg(f.fnet_id ORDER BY f.delivered_at DESC, f.fnet_id DESC))[1] AS last_id,
               jsonb_agg(jsonb_build_object(
                   'fnet_id', f.fnet_id,
                   'delivered_at', f.delivered_at,
                   'version', f.versao,
                   'source_url', 'https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=' || f.fnet_id
               ) ORDER BY f.delivered_at DESC, f.fnet_id DESC) AS filings
        FROM fnet_filings f
        WHERE f.fund_cnpj IS NOT NULL AND f.versao > 1
        GROUP BY f.asset_type, f.fund_cnpj
        HAVING count(*) >= 2
    ), latest_fidc_month AS (
        SELECT max(a.period) AS period
        FROM public.cvm_fidc_aging a, bounds b
        WHERE (p_focus IS NULL OR p_focus IN ('fidc', 'fidc_delinquency'))
          AND a.period >= b.as_of - p_days_back + 1
          AND a.period < date_trunc('month', public.latest_complete_period('fidc')) + INTERVAL '1 month'
    ), fidc_aging AS (
        SELECT a.cnpj, a.period, m.vl_patrim_liq AS nav,
               a.vl_inad_120 + a.vl_inad_150 + a.vl_inad_180 + a.vl_inad_360
               + a.vl_inad_720 + a.vl_inad_1080 + a.vl_inad_maior_1080 AS overdue_90d
        FROM latest_fidc_month t
        JOIN public.cvm_fidc_aging a ON a.period IN (t.period, (date_trunc('month', t.period) - INTERVAL '1 day')::date)
        JOIN public.cvm_fidc_mensal m ON m.cnpj = a.cnpj AND m.period = a.period
        WHERE m.vl_patrim_liq > 0 AND m.vl_patrim_liq <> 'NaN'::numeric
          AND 0 <= ALL (ARRAY[a.vl_inad_120, a.vl_inad_150, a.vl_inad_180, a.vl_inad_360,
                              a.vl_inad_720, a.vl_inad_1080, a.vl_inad_maior_1080])
          AND 'NaN'::numeric <> ALL (ARRAY[a.vl_inad_120, a.vl_inad_150, a.vl_inad_180, a.vl_inad_360,
                                          a.vl_inad_720, a.vl_inad_1080, a.vl_inad_maior_1080])
    ), fidc_jumps AS (
        SELECT a.cnpj, a.period, a.overdue_90d, a.nav,
               prev.period AS prev_period, prev.overdue_90d AS prev_overdue_90d, prev.nav AS prev_nav,
               10000 * (a.overdue_90d / a.nav - prev.overdue_90d / prev.nav) AS change_bps
        FROM latest_fidc_month t
        JOIN fidc_aging a ON a.period = t.period
        JOIN fidc_aging prev ON prev.cnpj = a.cnpj
                            AND prev.period = (date_trunc('month', t.period) - INTERVAL '1 day')::date
    ), recent_securit AS MATERIALIZED (
        SELECT s.instrument_type, s.codigo_identificacao, s.data_referencia, s.numero_serie,
               s.classe, s.occurrence, s.versao, s.codigo_isin, s.codigo_cetip, s.cnpj_securit,
               s.situacao, s.valor_certificados, s.data_vencimento,
               left(s.instrument_type, 3) AS asset_type
        FROM public.cvm_securit_serie s, bounds b
        WHERE (p_focus IS NULL OR p_focus IN ('cri', 'cra', 'ots', 'securit'))
          AND s.instrument_type IN ('cri_mensal', 'cra_mensal', 'ots_mensal')
          AND (p_focus IS NULL OR p_focus = 'securit' OR s.instrument_type = p_focus || '_mensal')
          AND s.data_referencia BETWEEN b.as_of - p_days_back + 1 AND b.as_of
    ), latest_securit AS (
        SELECT s.instrument_type, max(s.data_referencia) AS reference_date
        FROM recent_securit s GROUP BY s.instrument_type
    ), events AS (
        SELECT f.asset_type, 'fnet_document'::text AS event_type, f.fnet_id::text AS entity_id,
               f.delivered_at::date AS evidence_date,
               'https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=' || f.fnet_id AS source_url,
               jsonb_build_object(
                   'fund_cnpj', f.fund_cnpj, 'fnet_id', f.fnet_id, 'fund_name_as_filed', f.fund_name,
                   'delivered_at', f.delivered_at, 'category', f.categoria, 'document_type', f.tipo_documento,
                   'species', f.especie, 'status', f.status, 'version', f.versao,
                   'matched_metadata_label', f.matched_label, 'reference_raw', f.reference_raw
               ) AS details
        FROM fnet_filings f, bounds b
        WHERE f.matched_label IS NOT NULL AND f.delivered_at >= b.as_of - p_days_back + 1

        UNION ALL

        SELECT r.asset_type, 'fnet_repeat_refiling', r.fund_cnpj, r.last_delivery::date,
               'https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=' || r.last_id,
               jsonb_build_object('fund_cnpj', r.fund_cnpj, 'distinct_document_count', r.count_90d,
                                  'window_start', b.as_of - 89, 'window_end', b.as_of,
                                  'filings', r.filings)
        FROM refilings r, bounds b
        WHERE r.last_delivery >= b.as_of - p_days_back + 1

        UNION ALL

        SELECT 'fidc', 'fidc_overdue_90d_jump', f.cnpj, f.period,
               'https://dados.cvm.gov.br/dados/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_'
                   || to_char(f.period, 'YYYYMM') || '.zip',
               jsonb_build_object(
                   'fund_cnpj', f.cnpj, 'change_bps_of_nav', f.change_bps, 'nav_brl', f.nav,
                   'overdue_90d_brl', f.overdue_90d, 'previous_period', f.prev_period,
                   'previous_nav_brl', f.prev_nav, 'previous_overdue_90d_brl', f.prev_overdue_90d,
                   'current_members', jsonb_build_array('tab_IV', 'tab_VI'),
                   'previous_source_url', 'https://dados.cvm.gov.br/dados/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_'
                       || to_char(f.prev_period, 'YYYYMM') || '.zip'
               )
        FROM fidc_jumps f
        WHERE f.change_bps > 150

        UNION ALL

        SELECT s.asset_type, 'securit_filed_status', s.codigo_identificacao, s.data_referencia,
               'https://dados.cvm.gov.br/dados/SECURIT/DOC/INF_MENSAL_' || upper(s.asset_type)
                   || '/DADOS/inf_mensal_' || s.asset_type || '_' || to_char(s.data_referencia, 'YYYY') || '.zip',
               jsonb_build_object(
                   'securitizer_cnpj', s.cnpj_securit, 'series_number', s.numero_serie, 'class', s.classe,
                   'occurrence', s.occurrence, 'version', s.versao, 'isin', s.codigo_isin, 'cetip_code', s.codigo_cetip,
                   'filed_status', s.situacao, 'filed_certificate_value_brl', s.valor_certificados,
                   'maturity_date', s.data_vencimento, 'source_member',
                   'inf_mensal_' || s.asset_type || '_classe_' || to_char(s.data_referencia, 'YYYY') || '.csv'
               )
        FROM recent_securit s
        JOIN latest_securit l ON l.instrument_type = s.instrument_type AND l.reference_date = s.data_referencia
        WHERE s.situacao IN ('Inadimplente', 'Em atraso', 'Cancelado')
    ), candidates AS MATERIALIZED (
        SELECT e.* FROM events e LIMIT 1001
    ), newest_per_type AS (
        SELECT e.*, row_number() OVER (
            PARTITION BY e.event_type
            ORDER BY e.evidence_date DESC, e.asset_type, e.entity_id, e.details
        ) AS newest_rank
        FROM candidates e
        WHERE api.assert_row_cap((SELECT count(*) FROM candidates), FALSE, 'signal_carveout_events')
    ), shortlist AS (
        SELECT e.*
        FROM newest_per_type e
        ORDER BY e.newest_rank, e.evidence_date DESC, e.event_type, e.asset_type, e.entity_id, e.details
        LIMIT p_limit
    )
    SELECT e.asset_type, e.event_type, e.entity_id, e.evidence_date, e.source_url,
           CASE WHEN m.period IS NULL THEN e.details ELSE e.details || jsonb_build_object(
               'fii_monthly_context', jsonb_build_object(
                   'period', m.period, 'version', m.versao, 'cri_value_as_filed', m.raw->>'CRI',
                   'cri_cra_value_as_filed', m.raw->>'CRI_CRA',
                   'source_url', 'https://dados.cvm.gov.br/dados/FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_'
                       || to_char(m.period, 'YYYY') || '.zip',
                   'source_member', 'inf_mensal_fii_ativo_passivo_' || to_char(m.period, 'YYYY') || '.csv'
               )
           ) END AS details
    FROM shortlist e
    LEFT JOIN LATERAL (
        SELECT f.period, f.versao, f.raw
        FROM public.vw_fii_mensal_latest f
        WHERE e.asset_type = 'fii' AND f.cnpj = (e.details->>'fund_cnpj')
          AND f.doc_subtype = 'ativo_passivo'
          AND f.period BETWEEN e.evidence_date - 120 AND e.evidence_date
        ORDER BY f.period DESC
        LIMIT 1
    ) m ON TRUE
    ORDER BY e.newest_rank, e.evidence_date DESC, e.event_type, e.asset_type, e.entity_id, e.details;
-- END CARVEOUT SELECT
END;
$fn$;

REVOKE ALL ON FUNCTION api.signal_carveout_events(TEXT, INTEGER, INTEGER) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION api.signal_carveout_events(TEXT, INTEGER, INTEGER) TO silo_api;
GRANT EXECUTE ON FUNCTION api.signal_carveout_events(TEXT, INTEGER, INTEGER) TO api_gateway;

COMMENT ON FUNCTION api.signal_carveout_events(TEXT, INTEGER, INTEGER) IS
    'Reports FNET metadata matches, two or more distinct linked re-filings in 90 days, a >150 bps FIDC month-to-month increase in >90-day overdue receivables as a share of filed NAV, or the latest CVM CRI, CRA or OTS status. Exact FNET document and filing keys. Optional focus fii, fidc, cri, cra, ots, fnet, fidc_delinquency or securit. Returns a top list with recent events from each observed event type.';

-- Latest observed CDA month admitted by SILO's FI completeness gate. Blocks
-- 2 and 4 share the CDA archive. A monthly holdings snapshot and a later
-- daily outflow window are two dated observations.
CREATE OR REPLACE VIEW public.special_situations_positions AS
-- BEGIN POSITIONS SELECT
WITH portfolio_period AS (
    SELECT max(f.period) AS period
    FROM public.cvm_fi_cda_fund_name f
    WHERE f.period BETWEEN (date_trunc('month', CURRENT_DATE) - INTERVAL '4 months')::date
                       AND public.latest_complete_period('fi')
), registered_holders AS MATERIALIZED (
    SELECT DISTINCT f.cnpj, f.period
    FROM portfolio_period p
    JOIN public.cvm_fi_cda_fund_name f ON f.period = p.period
    WHERE EXISTS (
        SELECT 1 FROM public.cvm_registro_classe r WHERE r.cnpj_classe = f.cnpj
    )
), source_positions AS (
    SELECT f.cnpj, f.period,
           CASE WHEN b.tp_aplic = 'Debêntures' THEN 'debenture' ELSE lower(b.tp_ativo) END AS asset_type,
           b.cd_isin AS instrument_id, NULL::text AS subclass_id, b.qt_pos_final, b.vl_merc_pos_final,
           jsonb_build_object('block', 4, 'tp_fundo', b.tp_fundo, 'tp_aplic', b.tp_aplic,
                              'tp_ativo', b.tp_ativo, 'cd_ativo', b.cd_ativo,
                              'cd_isin', b.cd_isin, 'tp_negoc', b.tp_negoc) AS filing_key
    FROM registered_holders f
    CROSS JOIN LATERAL (
        SELECT b.* FROM public.cvm_fi_cda_acoes b
        WHERE b.cnpj = f.cnpj AND b.period = f.period
          AND b.cd_isin ~ '^[A-Z]{2}[A-Z0-9]{9}[0-9]$'
          AND (b.tp_aplic = 'Debêntures' OR b.tp_ativo IN ('CRI', 'CRA'))
        OFFSET 0
    ) b

    UNION ALL

    SELECT f.cnpj, f.period, 'fidc_quota', b.cnpj_cota, b.subclass_id, b.qt_pos_final, b.vl_merc_pos_final,
           jsonb_build_object('block', 2, 'tp_fundo', b.tp_fundo, 'tp_aplic', b.tp_aplic,
                              'tp_ativo', b.tp_ativo, 'cnpj_cota', b.cnpj_cota,
                              'id_subclasse', b.subclass_id, 'tp_negoc', b.tp_negoc)
    FROM registered_holders f
    CROSS JOIN LATERAL (
        SELECT b.*, nullif(btrim(b.raw->>'ID_SUBCLASSE'), '') AS subclass_id
        FROM public.cvm_fi_cda_cotas b
        WHERE b.cnpj = f.cnpj AND b.period = f.period
          AND b.tp_aplic = 'Cotas de Fundos' AND b.tp_ativo = 'FIDC'
        OFFSET 0
    ) b
    WHERE EXISTS (
        SELECT 1
        FROM public.cvm_registro_classe r
        WHERE r.cnpj_classe = b.cnpj_cota
          AND r.tipo_classe = 'Classes de Cotas de Fundos FIDC'
          AND (
              (b.subclass_id IS NOT NULL AND EXISTS (
                  SELECT 1 FROM public.cvm_registro_subclasse s
                  WHERE s.id_registro_classe = r.id_registro_classe AND s.id_subclasse = b.subclass_id
              ))
              OR
              (b.subclass_id IS NULL AND NOT EXISTS (
                  SELECT 1 FROM public.cvm_registro_subclasse s
                  WHERE s.id_registro_classe = r.id_registro_classe
              ))
          )
    )
)
SELECT s.asset_type, s.instrument_id, s.subclass_id, s.period, s.cnpj,
       sum(s.qt_pos_final) AS quantity,
       CASE WHEN bool_and(s.vl_merc_pos_final IS NOT NULL
                         AND s.vl_merc_pos_final >= 0
                         AND s.vl_merc_pos_final <> 'NaN'::numeric)
            THEN sum(s.vl_merc_pos_final) END AS market_value_brl,
       jsonb_agg(s.filing_key ORDER BY s.filing_key) AS filing_keys
FROM source_positions s
WHERE s.qt_pos_final > 0 AND s.qt_pos_final <> 'NaN'::numeric
GROUP BY s.asset_type, s.instrument_id, s.subclass_id, s.period, s.cnpj;
-- END POSITIONS SELECT

REVOKE ALL ON public.special_situations_positions FROM PUBLIC, anon, authenticated;

-- Refresh after the normal warehouse ingest. The private caches keep the
-- recent CDA index lookups and FI daily fold out of the RPC statement budget.
-- The source views stay replaceable as these calculations evolve.
CREATE MATERIALIZED VIEW IF NOT EXISTS public.special_situations_positions_cache AS
SELECT * FROM public.special_situations_positions
WITH NO DATA;

CREATE UNIQUE INDEX IF NOT EXISTS uq_special_situations_positions_cache
    ON public.special_situations_positions_cache (asset_type, instrument_id, subclass_id, period, cnpj)
    NULLS NOT DISTINCT;

REVOKE ALL ON public.special_situations_positions_cache FROM PUBLIC, anon, authenticated;

CREATE OR REPLACE VIEW public.special_situations_flows AS
-- BEGIN FLOW WINDOWS SELECT
    WITH positions AS (
        SELECT DISTINCT p.cnpj FROM public.special_situations_positions_cache p
    ), daily_coverage AS MATERIALIZED (
        SELECT d.dt_comptc, count(DISTINCT d.cnpj) AS class_count
        FROM public.cvm_fi_diario d
        WHERE d.dt_comptc BETWEEN (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date - 44
                             AND (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date
        GROUP BY d.dt_comptc
    ), calendar AS MATERIALIZED (
        -- Match the existing period coverage convention: a thin holiday or
        -- partially filed tail date does not establish a required session.
        SELECT d.dt_comptc
        FROM daily_coverage d
        CROSS JOIN (
            SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY a.class_count) AS median_classes
            FROM daily_coverage a
        ) a
        WHERE d.class_count >= 0.80 * a.median_classes
    ), window_end AS (
        SELECT max(c.dt_comptc) AS flow_through FROM calendar c
        HAVING max(c.dt_comptc) >= (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date - 14
    ), windows AS (
        SELECT span.days, e.flow_through, min(c.dt_comptc) AS first_day,
               count(*) AS filing_days,
               jsonb_agg(DISTINCT to_char(c.dt_comptc, 'YYYYMM') ORDER BY to_char(c.dt_comptc, 'YYYYMM')) AS months
        FROM window_end e
        CROSS JOIN (VALUES (15), (30)) span(days)
        JOIN calendar c ON c.dt_comptc BETWEEN e.flow_through - span.days + 1 AND e.flow_through
        GROUP BY span.days, e.flow_through
        HAVING min(c.dt_comptc) < e.flow_through
    ), holding_classes AS (
        SELECT DISTINCT p.cnpj FROM positions p
    ), class_days AS (
        SELECT h.cnpj, d.dt_comptc,
               sum(d.vl_patrim_liq) AS nav,
               sum(d.resg_dia - d.captc_dia) AS net_outflow,
               bool_and(d.vl_patrim_liq IS NOT NULL AND d.vl_patrim_liq >= 0
                        AND d.vl_patrim_liq <> 'NaN'::numeric
                        AND d.resg_dia IS NOT NULL AND d.resg_dia >= 0 AND d.resg_dia <> 'NaN'::numeric
                        AND d.captc_dia IS NOT NULL AND d.captc_dia >= 0 AND d.captc_dia <> 'NaN'::numeric
               ) AS complete
        FROM holding_classes h
        CROSS JOIN window_end e
        CROSS JOIN LATERAL (
            SELECT d.dt_comptc, d.vl_patrim_liq, d.resg_dia, d.captc_dia
            FROM public.cvm_fi_diario d
            WHERE d.cnpj = h.cnpj AND d.dt_comptc BETWEEN e.flow_through - 29 AND e.flow_through
            OFFSET 0
        ) d
        JOIN calendar c ON c.dt_comptc = d.dt_comptc
        GROUP BY h.cnpj, d.dt_comptc
    ), window_totals AS (
        SELECT d.cnpj, w.days, w.first_day, w.flow_through, w.filing_days,
               sum(d.net_outflow) AS net_outflow,
               max(d.nav) FILTER (WHERE d.dt_comptc = w.first_day) AS first_filed_nav
        FROM windows w
        JOIN class_days d ON d.dt_comptc BETWEEN w.first_day AND w.flow_through
        GROUP BY d.cnpj, w.days, w.first_day, w.flow_through, w.filing_days
        HAVING count(*) = w.filing_days AND bool_and(d.complete)
    ), outflows AS (
        SELECT t.cnpj,
               max(100 * t.net_outflow / t.first_filed_nav) FILTER (WHERE t.days = 15) AS outflow_15d,
               max(100 * t.net_outflow / t.first_filed_nav) FILTER (WHERE t.days = 30) AS outflow_30d,
               jsonb_agg(jsonb_build_object(
                   'calendar_days', t.days, 'first_filing_date', t.first_day, 'last_filing_date', t.flow_through,
                   'observed_filing_days', t.filing_days, 'net_outflow_brl', t.net_outflow,
                   'first_filed_nav_brl', t.first_filed_nav
               ) ORDER BY t.days) AS windows
        FROM window_totals t
        WHERE t.first_filed_nav > 0
        GROUP BY t.cnpj
    ), sources AS (
        SELECT jsonb_agg(url ORDER BY url) AS urls
        FROM (
            SELECT DISTINCT 'https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_' ||
                   m.month || '.zip' AS url
            FROM windows w CROSS JOIN LATERAL jsonb_array_elements_text(w.months) m(month)
        ) a
    )
    SELECT f.cnpj, f.outflow_15d, f.outflow_30d, f.windows, e.flow_through, s.urls AS flow_sources
    FROM outflows f
    CROSS JOIN window_end e
    CROSS JOIN sources s;
-- END FLOW WINDOWS SELECT

REVOKE ALL ON public.special_situations_flows FROM PUBLIC, anon, authenticated;

CREATE MATERIALIZED VIEW IF NOT EXISTS public.special_situations_flows_cache AS
SELECT * FROM public.special_situations_flows
WITH NO DATA;

CREATE UNIQUE INDEX IF NOT EXISTS uq_special_situations_flows_cache
    ON public.special_situations_flows_cache (cnpj);

REVOKE ALL ON public.special_situations_flows_cache FROM PUBLIC, anon, authenticated;

SET LOCAL statement_timeout = '10min';
DO $refresh$
BEGIN
    IF (SELECT c.relispopulated FROM pg_catalog.pg_class c
        WHERE c.oid = 'public.special_situations_positions_cache'::regclass) THEN
        REFRESH MATERIALIZED VIEW CONCURRENTLY public.special_situations_positions_cache;
    ELSE
        REFRESH MATERIALIZED VIEW public.special_situations_positions_cache;
    END IF;
    IF (SELECT c.relispopulated FROM pg_catalog.pg_class c
        WHERE c.oid = 'public.special_situations_flows_cache'::regclass) THEN
        REFRESH MATERIALIZED VIEW CONCURRENTLY public.special_situations_flows_cache;
    ELSE
        REFRESH MATERIALIZED VIEW public.special_situations_flows_cache;
    END IF;
END
$refresh$;
SET LOCAL statement_timeout = '30s';

CREATE OR REPLACE FUNCTION api.signal_forced_sellers(
    p_asset_type TEXT DEFAULT NULL,
    p_min_outflow_pct NUMERIC DEFAULT 3.0,
    p_limit INTEGER DEFAULT 15
)
RETURNS TABLE (
    asset_type TEXT,
    instrument_id TEXT,
    subclass_id TEXT,
    holdings_period DATE,
    flow_through DATE,
    holding_funds BIGINT,
    assessed_funds BIGINT,
    outflowing_funds BIGINT,
    identified_quantity NUMERIC,
    outflowing_quantity NUMERIC,
    outflowing_share_pct NUMERIC,
    source_url TEXT,
    holders JSONB,
    flow_sources JSONB
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
SET statement_timeout = '8s'
AS $fn$
#variable_conflict use_column
BEGIN
    IF p_asset_type IS NOT NULL AND p_asset_type NOT IN ('debenture', 'cri', 'cra', 'fidc_quota') THEN
        RAISE EXCEPTION 'signal_forced_sellers: invalid asset_type %', p_asset_type USING ERRCODE = '22023';
    END IF;
    IF p_min_outflow_pct IS NULL OR p_min_outflow_pct NOT BETWEEN 0 AND 100
       OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
        RAISE EXCEPTION 'signal_forced_sellers: min_outflow_pct must be 0..100 and limit 1..1000'
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
-- BEGIN FORCED SELLERS SELECT
    WITH positions AS MATERIALIZED (
        SELECT p.* FROM public.special_situations_positions_cache p
        WHERE p_asset_type IS NULL OR p.asset_type = p_asset_type
    ), classified AS MATERIALIZED (
        SELECT p.*, f.outflow_15d, f.outflow_30d, f.windows, f.flow_through, f.flow_sources,
               f.cnpj IS NOT NULL AS assessed,
               greatest(f.outflow_15d, f.outflow_30d) > p_min_outflow_pct AS outflowing
        FROM positions p
        LEFT JOIN public.special_situations_flows_cache f ON f.cnpj = p.cnpj
    ), crowding AS MATERIALIZED (
        SELECT p.asset_type, p.instrument_id, p.subclass_id, p.period,
               count(*) AS holding_funds, count(*) FILTER (WHERE p.assessed) AS assessed_funds,
               count(*) FILTER (WHERE p.outflowing) AS outflowing_funds,
               sum(p.quantity) AS identified_quantity,
               sum(p.quantity) FILTER (WHERE p.outflowing) AS outflowing_quantity
        FROM classified p
        GROUP BY p.asset_type, p.instrument_id, p.subclass_id, p.period
        HAVING sum(p.quantity) FILTER (WHERE p.outflowing) >= 0.30 * sum(p.quantity)
        LIMIT 1001
    ), ranked AS (
        SELECT c.*, 100 * c.outflowing_quantity / c.identified_quantity AS share_pct
        FROM crowding c
        WHERE api.assert_row_cap((SELECT count(*) FROM crowding), FALSE, 'signal_forced_sellers')
        ORDER BY share_pct DESC, c.outflowing_funds DESC, c.asset_type, c.instrument_id, c.subclass_id
        LIMIT p_limit
    )
    SELECT r.asset_type, r.instrument_id, r.subclass_id, r.period AS holdings_period, h.flow_through,
           r.holding_funds, r.assessed_funds, r.outflowing_funds,
           r.identified_quantity, r.outflowing_quantity, r.share_pct AS outflowing_share_pct,
           'https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/cda_fi_' ||
               to_char(r.period, 'YYYYMM') || '.zip' AS source_url,
           h.holders, h.flow_sources
    FROM ranked r
    CROSS JOIN LATERAL (
        SELECT max(p.flow_through) AS flow_through,
               (array_agg(p.flow_sources) FILTER (WHERE p.assessed))[1] AS flow_sources,
               jsonb_agg(jsonb_build_object(
            'class_cnpj', p.cnpj, 'quantity', p.quantity, 'market_value_brl', p.market_value_brl,
            'outflow_15d_pct', p.outflow_15d, 'outflow_30d_pct', p.outflow_30d,
            'crosses_threshold', p.outflowing, 'flow_windows', p.windows, 'cda_filing_keys', p.filing_keys
        ) ORDER BY p.outflowing DESC NULLS LAST, p.quantity DESC, p.cnpj) AS holders
        FROM classified p
        WHERE p.asset_type = r.asset_type AND p.instrument_id = r.instrument_id AND p.period = r.period
          AND p.subclass_id IS NOT DISTINCT FROM r.subclass_id
    ) h
    ORDER BY r.share_pct DESC, r.outflowing_funds DESC, r.asset_type, r.instrument_id, r.subclass_id;
-- END FORCED SELLERS SELECT
END;
$fn$;

REVOKE ALL ON FUNCTION api.signal_forced_sellers(TEXT, NUMERIC, INTEGER) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION api.signal_forced_sellers(TEXT, NUMERIC, INTEGER) TO silo_api;
GRANT EXECUTE ON FUNCTION api.signal_forced_sellers(TEXT, NUMERIC, INTEGER) TO api_gateway;

COMMENT ON FUNCTION api.signal_forced_sellers(TEXT, NUMERIC, INTEGER) IS
    'Shows filed credit positions for which at least 30% of identified same-period fund-held units sit in classes crossing p_min_outflow_pct in either of the preceding 15 or 30 calendar days. Folds subclasses before summing subscriptions, redemptions and NAV. Uses each window first observed class NAV and requires filings on all CVM dates with at least 80% of the trailing 45-calendar-day median class coverage. Unassessed holders remain in the denominator. The ratio describes identifiable CDA holdings. The holder and flow dates, source archives and native keys accompany each observation.';

-- CrossFundPriceDivergenceAnalyzer uses positive marks and quantities, a
-- common instrument/period, at least three distinct fund classes, and a
-- cross-fund median. Positions are folded to quantity-weighted unit marks
-- per holder. Peer range is descriptive, independent of par and ANBIMA.
CREATE OR REPLACE FUNCTION api.signal_mark_dispersion(
    p_asset_type TEXT DEFAULT NULL,
    p_min_dispersion_bps NUMERIC DEFAULT NULL,
    p_limit INTEGER DEFAULT 15,
    p_basis TEXT DEFAULT NULL
)
RETURNS TABLE (
    asset_type TEXT,
    instrument_id TEXT,
    holdings_period DATE,
    holder_count BIGINT,
    min_unit_mark_brl NUMERIC,
    median_unit_mark_brl NUMERIC,
    max_unit_mark_brl NUMERIC,
    peer_range_bps_of_median NUMERIC,
    par_trigger_status TEXT,
    source_url TEXT,
    holders JSONB
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
SET statement_timeout = '8s'
AS $fn$
#variable_conflict use_column
BEGIN
    IF p_asset_type IS NOT NULL AND p_asset_type NOT IN ('debenture', 'cri', 'cra') THEN
        RAISE EXCEPTION 'signal_mark_dispersion: invalid asset_type %', p_asset_type USING ERRCODE = '22023';
    END IF;
    IF p_basis IS NOT NULL AND p_basis <> 'peer_median' THEN
        RAISE EXCEPTION 'signal_mark_dispersion: peer_median is the available comparison basis'
            USING ERRCODE = '22023';
    END IF;
    IF p_min_dispersion_bps IS NOT NULL AND p_basis IS DISTINCT FROM 'peer_median' THEN
        RAISE EXCEPTION 'signal_mark_dispersion: omit min_dispersion_bps for diagnostics or set basis=peer_median; filed par is unavailable'
            USING ERRCODE = '22023';
    END IF;
    IF p_min_dispersion_bps < 0 OR p_min_dispersion_bps IN ('NaN'::numeric, 'Infinity'::numeric)
       OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
        RAISE EXCEPTION 'signal_mark_dispersion: min_dispersion_bps must be finite and >= 0 and limit 1..1000'
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
-- BEGIN MARK DISPERSION SELECT
    WITH marks AS MATERIALIZED (
        SELECT p.*, p.market_value_brl / p.quantity AS unit_mark_brl
        FROM public.special_situations_positions_cache p
        WHERE p.asset_type IN ('debenture', 'cri', 'cra')
          AND (p_asset_type IS NULL OR p.asset_type = p_asset_type)
          AND p.market_value_brl > 0
    ), peer_sets AS (
        SELECT m.asset_type, m.instrument_id, m.period,
               count(*) AS holder_count,
               array_agg(m.unit_mark_brl ORDER BY m.unit_mark_brl) AS unit_marks
        FROM marks m
        GROUP BY m.asset_type, m.instrument_id, m.period
        HAVING count(*) >= 3
    ), medians AS (
        SELECT p.asset_type, p.instrument_id, p.period, p.holder_count,
               p.unit_marks[1] AS min_unit_mark_brl,
               (p.unit_marks[(cardinality(p.unit_marks) + 1) / 2] +
                p.unit_marks[(cardinality(p.unit_marks) + 2) / 2]) / 2 AS median_unit_mark_brl,
               p.unit_marks[cardinality(p.unit_marks)] AS max_unit_mark_brl
        FROM peer_sets p
    ), ranges AS (
        SELECT m.*, 10000 * (m.max_unit_mark_brl - m.min_unit_mark_brl) / m.median_unit_mark_brl
                    AS peer_range_bps_of_median
        FROM medians m
    ), candidates AS MATERIALIZED (
        SELECT r.* FROM ranges r
        WHERE p_min_dispersion_bps IS NULL OR r.peer_range_bps_of_median > p_min_dispersion_bps
        LIMIT 1001
    ), shortlist AS (
        SELECT r.* FROM candidates r
        WHERE api.assert_row_cap((SELECT count(*) FROM candidates), FALSE, 'signal_mark_dispersion')
        ORDER BY r.peer_range_bps_of_median DESC, r.asset_type, r.instrument_id
        LIMIT p_limit
    )
    SELECT r.asset_type, r.instrument_id, r.period AS holdings_period, r.holder_count,
           r.min_unit_mark_brl, r.median_unit_mark_brl, r.max_unit_mark_brl, r.peer_range_bps_of_median,
           'reference_unavailable'::text AS par_trigger_status,
           'https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/cda_fi_' ||
               to_char(r.period, 'YYYYMM') || '.zip' AS source_url,
           evidence.holders
    FROM shortlist r
    CROSS JOIN LATERAL (
        SELECT jsonb_agg(jsonb_build_object(
            'class_cnpj', m.cnpj, 'quantity', m.quantity, 'market_value_brl', m.market_value_brl,
            'unit_mark_brl', m.unit_mark_brl, 'cda_filing_keys', m.filing_keys
        ) ORDER BY m.unit_mark_brl, m.cnpj) AS holders
        FROM marks m
        WHERE m.asset_type = r.asset_type AND m.instrument_id = r.instrument_id AND m.period = r.period
    ) evidence
    ORDER BY r.peer_range_bps_of_median DESC, r.asset_type, r.instrument_id;
-- END MARK DISPERSION SELECT
END;
$fn$;

REVOKE ALL ON FUNCTION api.signal_mark_dispersion(TEXT, NUMERIC, INTEGER, TEXT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION api.signal_mark_dispersion(TEXT, NUMERIC, INTEGER, TEXT) TO silo_api;
GRANT EXECUTE ON FUNCTION api.signal_mark_dispersion(TEXT, NUMERIC, INTEGER, TEXT) TO api_gateway;

COMMENT ON FUNCTION api.signal_mark_dispersion(TEXT, NUMERIC, INTEGER, TEXT) IS
    'Descriptive CVM filing unit marks for exact ISINs held across at least three identifiable classes in one CDA snapshot. Range in bps is (maximum - minimum) / median * 10000. Omit min_dispersion_bps for diagnostics or explicitly select basis=peer_median to filter by that measure. Par trigger status is reference_unavailable. The endpoint uses CDA filings only.';

COMMIT;

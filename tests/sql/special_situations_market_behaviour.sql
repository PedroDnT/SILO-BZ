-- Offline fixture, applied only to the CI database and rolled back.
BEGIN;

CREATE TEMP VIEW market_test_dates AS
SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date AS today,
       (date_trunc('month', CURRENT_DATE) - INTERVAL '1 month')::date AS portfolio_month,
       (date_trunc('month', CURRENT_DATE) - INTERVAL '1 day')::date AS fidc_period;

INSERT INTO public.cvm_registro_classe
    (id_registro_classe, id_registro_fundo, cnpj_classe, tipo_classe, raw)
SELECT 'special-sits-test-class-' || i, 'special-sits-test-fund-' || i,
       '1111111100000' || i, 'Classes de Cotas de Fundos FIF', '{}'
FROM generate_series(1, 3) i;

INSERT INTO public.cvm_fi_cda_fund_name (cnpj, period, denom_social)
SELECT '1111111100000' || i, d.portfolio_month, 'Test class ' || i
FROM generate_series(1, 3) i CROSS JOIN market_test_dates d;

INSERT INTO public.cvm_fi_cda_acoes (
    cnpj, period, tp_fundo, tp_aplic, tp_ativo, cd_ativo, cd_isin, tp_negoc,
    qt_pos_final, vl_merc_pos_final, raw
)
SELECT '1111111100000' || p.holder, d.portfolio_month, 'FIF', 'Debêntures',
       'Debênture simples', 'TEST42', 'BRTESTDBS9A1', 'Para negociação',
       p.quantity, p.filed_value, '{}'
FROM (VALUES (1, 40, 3600), (2, 50, 5000), (3, 10, 1100)) p(holder, quantity, filed_value)
CROSS JOIN market_test_dates d;

-- Four well-covered dates and a thin latest date. The two subclasses for
-- class 1 are one holder. Class 3 misses a day and remains in the denominator.
INSERT INTO public.cvm_fi_diario (
    cnpj, id_subclasse, dt_comptc, vl_patrim_liq, captc_dia, resg_dia, raw
)
SELECT '1111111100000' || h.holder, h.subclass_id, d.today - t.days_ago,
       h.nav,
       CASE WHEN h.holder = 1 AND h.subclass_id = 'B' AND t.days_ago = 10 THEN 10 ELSE 0 END,
       CASE WHEN h.holder = 1 AND h.subclass_id = 'A' AND t.days_ago = 10 THEN 60 ELSE 0 END,
       '{}'::jsonb
FROM market_test_dates d
CROSS JOIN (VALUES (25), (14), (10), (2)) t(days_ago)
CROSS JOIN (
    VALUES (1, 'A', 600), (1, 'B', 400), (2, '', 1000), (3, '', 1000),
           (4, '', 1000), (5, '', 1000), (6, '', 1000), (7, '', 1000)
) h(holder, subclass_id, nav)
WHERE (h.holder, t.days_ago) <> (3, 10)
UNION ALL
SELECT '11111111000007', '', d.today - 1, 1000, 0, 0, '{}'::jsonb
FROM market_test_dates d
UNION ALL
-- Keep the holdings month classifiable even late in the current month,
-- when all of the recent filing dates above may fall after it.
SELECT '1111111100000' || h.holder, '', d.portfolio_month, 1000, 0, 0, '{}'::jsonb
FROM market_test_dates d CROSS JOIN generate_series(1, 3) h(holder);

REFRESH MATERIALIZED VIEW public.fact_fund_monthly;
REFRESH MATERIALIZED VIEW public.mv_period_completeness;
REFRESH MATERIALIZED VIEW public.special_situations_positions_cache;
REFRESH MATERIALIZED VIEW public.special_situations_flows_cache;

INSERT INTO public.cvm_registro_classe
    (id_registro_classe, id_registro_fundo, cnpj_classe, tipo_classe, raw)
VALUES ('special-sits-test-fii', 'special-sits-test-fii-fund', '11111111000088',
        'Classes de Cotas de Fundos FII', '{}');

INSERT INTO public.cvm_fii_mensal (cnpj, period, doc_subtype, versao, raw)
SELECT '11111111000088', d.portfolio_month, 'ativo_passivo', v.version,
       jsonb_build_object('CRI', v.cri_value)
FROM market_test_dates d
CROSS JOIN (VALUES (1, '250.00'), (2, '500.00')) v(version, cri_value);

INSERT INTO public.fnet_document (fnet_id, categoria, delivered_at, versao, status)
SELECT x.fnet_id, x.category, d.today - x.days_ago, x.version, x.status
FROM market_test_dates d
CROSS JOIN (VALUES
    (900000001, 'Assembleia', 3, 2, 'AC'),
    (900000002, 'Informe Mensal', 1, 3, 'AC'),
    (900000003, 'Informe Mensal', 0, 4, 'CC')
) x(fnet_id, category, days_ago, version, status);

INSERT INTO public.fnet_document_filter (fnet_id, filter_name, filter_value)
SELECT fnet_id, 'cnpjFundo', '11111111000088' FROM public.fnet_document
WHERE fnet_id BETWEEN 900000001 AND 900000003;

INSERT INTO public.cvm_fidc_mensal (cnpj, period, vl_patrim_liq, raw)
SELECT '11111111000099', x.period, 1000, '{}'
FROM market_test_dates d
CROSS JOIN LATERAL (
    VALUES (d.fidc_period), ((date_trunc('month', d.fidc_period) - INTERVAL '1 day')::date)
) x(period);

INSERT INTO public.cvm_fidc_aging (
    cnpj, period, vl_inad_120, vl_inad_150, vl_inad_180, vl_inad_360, vl_inad_720,
    vl_inad_1080, vl_inad_maior_1080, raw
)
SELECT '11111111000099', m.period,
       CASE WHEN m.period = d.fidc_period THEN 30 ELSE 10 END,
       0, 0, 0, 0, 0, 0, '{}'
FROM public.cvm_fidc_mensal m, market_test_dates d
WHERE m.cnpj = '11111111000099';

SET ROLE silo_api;
DO $test$
DECLARE
    sellers RECORD;
    marks RECORD;
    repeat_filing RECORD;
    assembly RECORD;
    fidc_jump RECORD;
BEGIN
    SELECT * INTO STRICT sellers FROM api.signal_forced_sellers('debenture');
    IF sellers.identified_quantity <> 100 OR sellers.outflowing_quantity <> 40
       OR sellers.outflowing_share_pct <> 40 OR sellers.assessed_funds <> 2
       OR sellers.flow_through <> (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date - 2
       OR (sellers.holders->0->>'outflow_15d_pct')::numeric <> 5
       OR (sellers.holders->0->>'outflow_30d_pct')::numeric <> 5 THEN
        RAISE EXCEPTION 'Incorrect subclass fold, coverage or crowding: %', sellers;
    END IF;
    IF EXISTS (SELECT 1 FROM api.signal_forced_sellers('debenture', 5)) THEN
        RAISE EXCEPTION 'Outflows must strictly cross the configured threshold';
    END IF;

    SELECT * INTO STRICT marks FROM api.signal_mark_dispersion('debenture');
    IF marks.min_unit_mark_brl <> 90 OR marks.median_unit_mark_brl <> 100
       OR marks.max_unit_mark_brl <> 110 OR marks.peer_range_bps_of_median <> 2000
       OR marks.par_trigger_status <> 'reference_unavailable' THEN
        RAISE EXCEPTION 'Incorrect mark range or reference status: %', marks;
    END IF;
    IF EXISTS (SELECT 1 FROM api.signal_mark_dispersion('debenture', 2000, 15, 'peer_median')) THEN
        RAISE EXCEPTION 'The peer range must strictly cross the configured threshold';
    END IF;
    BEGIN
        PERFORM api.signal_mark_dispersion('debenture', 300);
        RAISE EXCEPTION 'Threshold without an explicit peer basis was accepted';
    EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
    END;

    SELECT * INTO STRICT repeat_filing FROM api.signal_carveout_events('fii')
    WHERE event_type = 'fnet_repeat_refiling';
    IF (repeat_filing.details->>'distinct_document_count')::integer <> 2
       OR repeat_filing.entity_id <> '11111111000088' THEN
        RAISE EXCEPTION 'Incorrect repeat refiling scope: %', repeat_filing;
    END IF;
    SELECT * INTO STRICT assembly FROM api.signal_carveout_events('fii')
    WHERE event_type = 'fnet_document';
    IF assembly.details->'fii_monthly_context'->>'cri_value_as_filed' IS DISTINCT FROM '500.00' THEN
        RAISE EXCEPTION 'Assembly context must use the most recent official filing version: %', assembly;
    END IF;

    SELECT * INTO STRICT fidc_jump FROM api.signal_carveout_events('fidc_delinquency');
    IF (fidc_jump.details->>'change_bps_of_nav')::numeric <> 200 THEN
        RAISE EXCEPTION 'Incorrect consecutive-month change: %', fidc_jump;
    END IF;
END
$test$;
RESET ROLE;

-- Each screen now has more than one page of qualifying observations.
INSERT INTO public.cvm_fi_cda_acoes (
    cnpj, period, tp_fundo, tp_aplic, tp_ativo, cd_ativo, cd_isin, tp_negoc,
    qt_pos_final, vl_merc_pos_final, raw
)
SELECT f.cnpj, f.period, f.tp_fundo, f.tp_aplic, f.tp_ativo, 'CAPTEST' || i,
       'BR' || lpad(i::text, 10, '0'), f.tp_negoc, f.qt_pos_final, f.vl_merc_pos_final, f.raw
FROM public.cvm_fi_cda_acoes f CROSS JOIN generate_series(1, 1000) i
WHERE f.cd_isin = 'BRTESTDBS9A1';

REFRESH MATERIALIZED VIEW public.special_situations_positions_cache;

INSERT INTO public.fnet_document (fnet_id, categoria, delivered_at, versao, status)
SELECT i, 'Assembleia', d.today - 3, 1, 'AC'
FROM market_test_dates d CROSS JOIN generate_series(900001001, 900002000) i;

INSERT INTO public.fnet_document_filter (fnet_id, filter_name, filter_value)
SELECT i, 'tipoFundo', '1' FROM generate_series(900001001, 900002000) i;

SET ROLE silo_api;
DO $cap$
BEGIN
    BEGIN
        PERFORM api.signal_forced_sellers('debenture');
        RAISE EXCEPTION 'Forced sellers silently trimmed more than 1000 matches';
    EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
    END;
    BEGIN
        PERFORM api.signal_mark_dispersion('debenture');
        RAISE EXCEPTION 'Mark dispersion silently trimmed more than 1000 matches';
    EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
    END;
    BEGIN
        PERFORM api.signal_carveout_events('fnet');
        RAISE EXCEPTION 'Carveout events silently trimmed more than 1000 matches';
    EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
    END;
END
$cap$;
RESET ROLE;

DO $privileges$
BEGIN
    IF NOT has_function_privilege('api_gateway', 'api.signal_forced_sellers(text,numeric,integer)', 'EXECUTE')
       OR NOT has_function_privilege('api_gateway', 'api.signal_mark_dispersion(text,numeric,integer,text)', 'EXECUTE')
       OR NOT has_function_privilege('api_gateway', 'api.signal_carveout_events(text,integer,integer)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Read-only market signal RPC grants are missing';
    END IF;
    IF has_table_privilege('anon', 'public.special_situations_positions_cache', 'SELECT')
       OR has_table_privilege('anon', 'public.special_situations_flows_cache', 'SELECT') THEN
        RAISE EXCEPTION 'Private Special Situations sources became accessible to anon';
    END IF;
END
$privileges$;

ROLLBACK;

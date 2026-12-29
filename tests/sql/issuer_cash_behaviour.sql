-- Run in the disposable SQL compile database. Only the dates, rates and prices
-- of the four reviewed instalments are real. The prior distribution is a fixture.
BEGIN;

INSERT INTO public.cia_event
    (cd_cvm, cnpj_cia, categoria, data_refer, protocolo, versao, link_download)
SELECT '9512', '33000167000101', 'Fato Relevante', d, protocol, 1,
       'https://www.rad.cvm.gov.br/ENET/frmDownloadDocumento.aspx?Tela=ext&descTipo=IPE&CodigoInstituicao=1&numProtocolo='
       || number || '&numSequencia=' || sequence || '&numVersao=1'
FROM (VALUES
    (1587545,1112251,'009512IPE101120260183459808-97',date '2026-11-10'),
    (1592677,1117383,'009512IPE231120260140470306-42',date '2026-11-23'),
    (1599431,1124137,'009512IPE101220260192515534-44',date '2026-12-10')
) refs(number, sequence, protocol, d);

INSERT INTO public.b3_cotahist
    (codneg, trade_date, tpmerc, codbdi, especi, preco_fechamento, fator_cotacao, moeda, isin, raw)
SELECT 'PETR4', d, '010', '02', 'PN      N2', close_price, 1, 'R$', 'BRPETRACNPR6', '{}'
FROM (VALUES (date '2026-11-30', 42), ('2026-12-01', 41), ('2026-12-07', 42.18),
             ('2026-12-08', 40.59), ('2026-12-21', 41.57), ('2026-12-22', 40.80),
             ('2026-12-23', 41.04)) p(d, close_price);

INSERT INTO public.b3_corporate_event_sweep (issuing_company, n_events, proven_at)
VALUES ('PETR', 4, '2026-12-24T12:00Z');

INSERT INTO public.b3_corporate_event
    (issuing_company, isin, asset_issued, event_class, label, last_date_prior, approved_on,
     payment_date, rate, raw)
SELECT 'PETR', 'BRPETRACNPR6', 'BRPETRACNPR6', 'cash', action, entitlement, approved, pay, gross, '{}'
FROM (VALUES
    ('DIVIDENDO', date '2026-12-07', date '2026-11-23', date '2026-12-23', 1.21035949),
    ('DIVIDENDO', '2026-12-21', '2026-12-02', '2027-03-22', 0.36193960),
    ('JRS CAP PROPRIO', '2026-12-21', '2026-12-02', '2027-03-22', 0.23172427),
    ('JRS CAP PROPRIO', '2026-12-21', '2026-12-02', '2027-02-22', 0.59366387)
) s(action, entitlement, approved, pay, gross);

-- No other security inherits these confirmations.
INSERT INTO public.b3_corporate_event
    (issuing_company, isin, asset_issued, event_class, label, last_date_prior, payment_date, rate, raw)
VALUES ('PETR', 'BRPETRACNOR9', 'BRPETRACNOR9', 'cash', 'DIVIDENDO',
        '2026-12-07', '2026-12-23', 1.21035949, '{}');

CREATE FUNCTION pg_temp.refresh_cash() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    REFRESH MATERIALIZED VIEW public.mv_b3_cash_event;
    REFRESH MATERIALIZED VIEW public.mv_b3_cash_review;
END $$;

CREATE FUNCTION pg_temp.tr_check() RETURNS void LANGUAGE plpgsql AS $$
DECLARE c record; q jsonb;
    f numeric := (1 + 1.21035949 / 40.59) * (1 + 0.36193960 / 40.80)
                 * (1 + 0.23172427 / 40.80) * (1 + 0.59366387 / 40.80);
BEGIN
    PERFORM pg_temp.refresh_cash();
    SELECT * INTO c FROM api.close_total_return_cash('BRPETRACNPR6','PETR4','PN','2026-12-07','2026-12-23');
    ASSERT c.n_pending = 0 AND c.n_unresolved = 0 AND c.n_no_ex_close = 0, row_to_json(c)::text;
    ASSERT abs(exp(c.log_cash_factor) - f) < 0.0000000001, row_to_json(c)::text;
    SELECT * INTO q FROM api.quote_history('PETR4','2026-12-07','2026-12-07',NULL,NULL,
        ARRAY['close','close_adj','close_total_return','close_total_return_null_reason']);
    ASSERT (q->>'close')::numeric = 42.18 AND (q->>'close_adj')::numeric = 42.18, q::text;
    ASSERT (q->>'close_total_return')::numeric = round(42.18 / f, 6), q::text;
    ASSERT q->>'close_total_return_null_reason' IS NULL, q::text;
    SELECT * INTO c FROM api.close_total_return_cash('BRPETRACNPR6','PETR4','PN','2026-12-22','2026-12-23');
    ASSERT c.log_cash_factor IS NULL, 'no ex-day double count';
    SELECT * INTO c FROM api.close_total_return_cash('BRPETRACNOR9','PETR3','ON','2026-12-07','2026-12-23');
    ASSERT c.n_pending = 1 AND c.log_cash_factor IS NULL, 'another share class was changed';
END $$;

CREATE FUNCTION pg_temp.tr_blocked() RETURNS void LANGUAGE plpgsql AS $$
DECLARE c record; q jsonb;
BEGIN
    PERFORM pg_temp.refresh_cash();
    SELECT * INTO c FROM api.close_total_return_cash('BRPETRACNPR6','PETR4','PN','2026-12-07','2026-12-23');
    ASSERT c.n_pending > 0, row_to_json(c)::text;
    SELECT * INTO q FROM api.quote_history('PETR4','2026-12-07','2026-12-07',NULL,NULL,
        ARRAY['close','close_total_return','close_total_return_null_reason']);
    ASSERT (q->>'close')::numeric = 42.18 AND q->>'close_total_return' IS NULL
           AND q->>'close_total_return_null_reason' IS NOT NULL, q::text;
END $$;

SELECT pg_temp.refresh_cash();
DO $$
BEGIN
    ASSERT NOT (SELECT has_cash_evidence FROM api.close_total_return_cash(
        'BRPETRACNPR6','PETR4','PN','2026-12-07','2026-12-23')), 'unseen history gained cash evidence';
    ASSERT NOT has_table_privilege('anon','public.mv_b3_cash_review','SELECT');
    ASSERT NOT has_table_privilege('authenticated','public.vw_issuer_cash_notice','SELECT');
END $$;

INSERT INTO public.b3_cash_dividend
    (issuing_company, trading_name, type_stock, corporate_action, last_date_prior_ex,
     value_cash, quoted_per_shares, closing_price_prior_ex, raw)
VALUES ('PETR', 'PETROBRAS', 'PN', 'DIVIDENDO', '2026-11-30', 1, 1, 42, '{}');
SELECT pg_temp.tr_check();

SAVEPOINT intact;
DELETE FROM public.cia_event WHERE protocolo = '009512IPE101120260183459808-97';
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;
INSERT INTO public.cia_event (cd_cvm, protocolo, versao)
VALUES ('9512', '009512IPE101220260192515534-44', 2);
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;
UPDATE public.cia_event SET link_download = NULL WHERE protocolo = '009512IPE231120260140470306-42';
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;
UPDATE public.b3_corporate_event SET rate = 0.23172426 WHERE rate = 0.23172427;
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;
UPDATE public.b3_corporate_event SET payment_date = '2027-03-23' WHERE rate = 0.36193960;
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;
UPDATE public.b3_corporate_event SET asset_issued = 'BRPETRACNOR9' WHERE rate = 0.36193960;
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;
DELETE FROM public.b3_corporate_event WHERE rate = 0.23172427;
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;
UPDATE public.b3_cotahist SET preco_fechamento = 0 WHERE codneg = 'PETR4' AND trade_date = '2026-12-22';
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;
UPDATE public.b3_cotahist SET especi = 'ON' WHERE codneg = 'PETR4' AND trade_date = '2026-12-22';
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;

-- A republication on a different approval date cannot add a second payment.
INSERT INTO public.b3_corporate_event
    (issuing_company, isin, asset_issued, event_class, label, last_date_prior, approved_on,
     payment_date, rate, raw)
VALUES ('PETR','BRPETRACNPR6','BRPETRACNPR6','cash','JRS CAP PROPRIO',
        '2026-12-21','2026-12-10','2027-02-22',0.59366387,'{}');
SELECT pg_temp.tr_check();
UPDATE public.b3_corporate_event SET payment_date = '2027-02-23' WHERE approved_on = '2026-12-10';
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;

-- The history has no payment dates. Match the entire multiset by action.
INSERT INTO public.b3_cash_dividend
    (issuing_company, trading_name, type_stock, corporate_action, last_date_prior_ex,
     value_cash, quoted_per_shares, closing_price_prior_ex, raw)
VALUES ('PETR', 'PETROBRAS', 'PN', 'JRS CAP PROPRIO', '2026-12-21', 0.23172427, 1, 41.57, '{}');
SELECT pg_temp.tr_blocked();
INSERT INTO public.b3_cash_dividend
    (issuing_company, trading_name, type_stock, corporate_action, last_date_prior_ex,
     value_cash, quoted_per_shares, closing_price_prior_ex, raw)
VALUES ('PETR', 'PETROBRAS', 'PN', 'JRS CAP PROPRIO', '2026-12-21', 0.59366387, 1, 41.57, '{}');
SELECT pg_temp.tr_check();
UPDATE public.b3_cash_dividend SET value_cash = 0.59366386 WHERE value_cash = 0.59366387;
SELECT pg_temp.tr_blocked();
ROLLBACK TO intact;

INSERT INTO public.b3_cash_dividend
    (issuing_company, trading_name, type_stock, corporate_action, last_date_prior_ex,
     value_cash, quoted_per_shares, closing_price_prior_ex, raw)
SELECT issuing_company, 'PETROBRAS', 'PN', label, last_date_prior, rate, 1,
       CASE WHEN last_date_prior = '2026-12-07' THEN 42.18 ELSE 41.57 END, '{}'
FROM public.b3_corporate_event WHERE isin='BRPETRACNPR6';
SELECT pg_temp.tr_check();
DO $$ BEGIN
    ASSERT NOT EXISTS (SELECT FROM public.mv_b3_cash_review WHERE kind <> 'history');
END $$;
ROLLBACK;

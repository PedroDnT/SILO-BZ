-- Private evidence for distributions whose full history is late. See
-- docs/reference/research/issuer-cash.md for document links and checksums.
-- Two independent sources must match. Never create a history row, assume
-- that a declared payment was made, or fill a price from a notice.
BEGIN;

-- The filed record and ex dates can be in a different notice from the
-- payment breakdown. Amounts are the original gross BRL per share.
-- The instrument identifiers come from the listing and tape, not the PDF.
CREATE OR REPLACE VIEW public.vw_issuer_cash_notice AS
WITH filings(number, sequence, protocol, filed_on) AS (VALUES
    (1587545,1112251,'009512IPE101120260183459808-97',date '2026-11-10'),
    (1592677,1117383,'009512IPE231120260140470306-42',date '2026-11-23'),
    (1599431,1124137,'009512IPE101220260192515534-44',date '2026-12-10')
), indexed AS (
    -- Delivery protocol and download number are different identifiers.
    -- A missing, changed or superseded filing suspends the confirmation.
    SELECT f.number
    FROM filings f
    JOIN public.cia_event d ON d.protocolo = f.protocol
    GROUP BY f.number, f.sequence, f.filed_on
    HAVING count(*) = 1 AND bool_and((
        d.cnpj_cia = '33000167000101' AND d.cd_cvm = '9512' AND d.versao = 1
        AND d.categoria = 'Fato Relevante' AND d.data_refer = f.filed_on
        AND d.link_download LIKE 'https://www.rad.cvm.gov.br/%&numProtocolo='
            || f.number || '&numSequencia=' || f.sequence || '&numVersao=1'
    ) IS TRUE)
)
SELECT n.*, dates.number IS NOT NULL AND amounts.number IS NOT NULL AS indexed
FROM (VALUES
    ('PETR4','BRPETRACNPR6','PN',date '2026-12-07',date '2026-12-08',
     'DIVIDENDO',date '2026-12-23',1.21035949,1592677,1592677),
    ('PETR4','BRPETRACNPR6','PN','2026-12-21','2026-12-22',
     'JRS CAP PROPRIO','2027-02-22',0.59366387,1587545,1599431),
    ('PETR4','BRPETRACNPR6','PN','2026-12-21','2026-12-22',
     'JRS CAP PROPRIO','2027-03-22',0.23172427,1587545,1599431),
    ('PETR4','BRPETRACNPR6','PN','2026-12-21','2026-12-22',
     'DIVIDENDO','2027-03-22',0.36193960,1587545,1599431)
) n(ticker, isin, type_stock, event_date, ex_date, action, payment_date,
    gross, dates_protocol, amounts_protocol)
LEFT JOIN indexed dates ON dates.number = n.dates_protocol
LEFT JOIN indexed amounts ON amounts.number = n.amounts_protocol;
REVOKE ALL ON public.vw_issuer_cash_notice FROM PUBLIC, anon, authenticated, api_gateway, silo_api;

-- All instalments of one action must agree. Unlike the supplement, the
-- history has no payment dates. Compare the multiset, including repetitions.
-- Even one history row hides a whole pending group in mv_b3_cash_event, so
-- an incomplete history needs an explicit blocker.
CREATE OR REPLACE VIEW public.vw_b3_cash_review AS
WITH expected AS (
    SELECT ticker, isin, type_stock, event_date, ex_date, action,
           bool_and(indexed) AS indexed,
           array_agg(gross ORDER BY gross) AS amounts,
           jsonb_agg(jsonb_build_array(payment_date, gross) ORDER BY payment_date, gross) AS payments
    FROM public.vw_issuer_cash_notice
    GROUP BY ticker, isin, type_stock, event_date, ex_date, action
),
checked AS (
    SELECT n.*, x.ex_close,
           CASE
             WHEN m.amounts = n.amounts THEN 'history'
             WHEN m.amounts IS NULL AND m.pending AND n.indexed AND e.valid AND e.payments = n.payments
                  AND x.valid AND n.ex_date BETWEEN n.event_date + 1 AND n.event_date + 7
             THEN 'confirmed'
             ELSE 'pending'
           END AS kind
    FROM expected n
    CROSS JOIN LATERAL (
        SELECT array_agg(b.per_share ORDER BY b.per_share) FILTER (WHERE b.src = 'history') AS amounts,
               bool_or(b.kind = 'pending') AS pending
        FROM public.mv_b3_cash_event b
        WHERE b.isin = n.isin AND b.event_date = n.event_date AND b.action = n.action
    ) m
    CROSS JOIN LATERAL (
        SELECT bool_and((s.issuing_company = left(n.ticker, 4) AND s.event_class = 'cash'
                         AND s.asset_issued = n.isin AND s.rate > 0) IS TRUE) AS valid,
               jsonb_agg(jsonb_build_array(s.payment_date, s.rate) ORDER BY s.payment_date, s.rate) AS payments
        FROM (
            -- Republishing a payment on a new approval date does not add cash.
            SELECT DISTINCT t.issuing_company, t.event_class, t.asset_issued, t.payment_date, t.rate
            FROM public.b3_corporate_event t
            WHERE t.isin = n.isin AND t.last_date_prior = n.event_date AND t.label = n.action
        ) s
    ) e
    CROSS JOIN LATERAL (
        -- Exactly one cum and one ex print, with no intervening session,
        -- class change, ambiguous board, unit conversion or currency change.
        SELECT count(*) = 2 AND count(DISTINCT b.trade_date) = 2 AND
               bool_and((b.trade_date IN (n.event_date, n.ex_date) AND b.codneg = n.ticker
                         AND b.codbdi = '02' AND b.fator_cotacao = 1 AND b.moeda = 'R$'
                         AND b.preco_fechamento > 0
                         AND split_part(btrim(b.especi), ' ', 1) = n.type_stock) IS TRUE) AS valid,
               max(b.preco_fechamento) FILTER (WHERE b.trade_date = n.ex_date) AS ex_close
        FROM public.b3_cotahist b
        WHERE b.tpmerc = '010' AND b.isin = n.isin
          AND b.trade_date BETWEEN n.event_date AND n.ex_date
    ) x
)
SELECT n.isin, n.event_date, n.action, n.payment_date, n.gross,
       n.dates_protocol, n.amounts_protocol, c.kind,
       CASE WHEN c.kind = 'confirmed' THEN 1 + n.gross / c.ex_close END AS factor
FROM public.vw_issuer_cash_notice n
JOIN checked c USING (ticker, isin, type_stock, event_date, ex_date, action);

REVOKE ALL ON public.vw_b3_cash_review FROM PUBLIC, anon, authenticated, api_gateway, silo_api;

-- Keep the price and event checks off the per-session path. The tiny review
-- and its source snapshot refresh in the same transaction in file 22.
CREATE MATERIALIZED VIEW IF NOT EXISTS public.mv_b3_cash_review AS
SELECT r.*, transaction_timestamp() AS reviewed_at FROM public.vw_b3_cash_review r
WITH NO DATA;
CREATE UNIQUE INDEX IF NOT EXISTS uq_mv_b3_cash_review
    ON public.mv_b3_cash_review (isin, event_date, action, payment_date);
REVOKE ALL ON public.mv_b3_cash_review FROM PUBLIC, anon, authenticated, api_gateway, silo_api;

-- Upgrade a serving database before file 19 starts reading the new view.
-- On an empty bootstrap both views receive their first contents in file 22.
DO $initial$
BEGIN
    IF (SELECT relispopulated FROM pg_class WHERE oid = 'public.mv_b3_cash_event'::regclass)
       AND NOT (SELECT relispopulated FROM pg_class WHERE oid = 'public.mv_b3_cash_review'::regclass)
    THEN
        REFRESH MATERIALIZED VIEW public.mv_b3_cash_review;
    END IF;
END
$initial$;
COMMIT;

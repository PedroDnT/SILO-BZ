-- Synthetic paired dates. Run after the analytical layer in a disposable DB.
BEGIN;
INSERT INTO public.fnet_document(fnet_id, delivered_at, versao, modalidade, fund_name) VALUES
  (9910001, '2003-01-28 23:59:59', 3, 'RE', 'before start'),
  (9910002, '2003-01-29',          2, 'RE', 'original label'),
  (9910003, '2003-02-28 18:10:00', 2, 'RC', 'earlier id'),
  (9910004, '2003-02-28 18:10:00', 1, NULL, 'latest label'),
  (9910005, '2003-03-01',          4, 'RE', 'after end'),
  (9910006, '2003-02-25',          5, 'RE', 'latest label');
INSERT INTO public.fnet_document_filter(fnet_id, filter_name, filter_value)
SELECT id, 'cnpjFundo', '00000000000001' FROM generate_series(9910001,9910005) id;
INSERT INTO public.fnet_document_filter(fnet_id, filter_name, filter_value) VALUES
  (9910002, 'tipoFundo', '1'), (9910002, 'tipoFundo', '2'),
  (9910003, 'tipoFundo', '2'), (9910005, 'tipoFundo', '3');

DO $check$
DECLARE r RECORD;
BEGIN
    SELECT * INTO STRICT r FROM api.screen_restatements(1, '2003-02-28', 1, 30, 'RE');
    IF (r.fund_name, r.documents, r.restatements, r.restatements_re, r.restatements_rc,
        r.last_restated_at, r.restatement_pct, r.tipo_fundo)
       IS DISTINCT FROM
       ('latest label'::text, 3::bigint, 1::bigint, 1::bigint, 1::bigint,
        timestamp '2003-01-29', 33.3::numeric, 'FIDC,FII'::text)
    THEN RAISE EXCEPTION 'Changed label, denominator, window or type links: %', r;
    END IF;
    IF EXISTS (SELECT FROM api.screen_restatements(1, '2003-02-28', 1, 34, 'RE')) THEN
        RAISE EXCEPTION 'Rate threshold must include original filings in its denominator';
    END IF;
END $check$;
ROLLBACK;

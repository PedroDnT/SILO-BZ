-- row_sha256 as BYTEA (32 B) in the once-per-row credit tables (#1431).
-- Migration 103 stored the SHA-256 of each source row as 64 hex characters in
-- fact_credit_observation and b3_credit_capture_row: in the heap, in both
-- unique keys and in idx_b3_credit_capture_row_sha. The #1395 dry-run measured
-- about 450 B per observation that way, more than the legacy table's 353 B, so
-- converting the legacy rows freed nothing. The raw 32 bytes halve the column.
-- The legacy fact_credit_market keeps its hex TEXT. fact_credit_market_full
-- returns hex text from both arms, so every reader and api output is unchanged.
-- schema.sql runs the same conversion before its own copy of the view (it is
-- applied before the migrations on every run), so on a database that applied
-- schema.sql this file finds BYTEA and only re-sets the view and comments,
-- which migration 103's replay overwrote.
BEGIN;

-- Guarded per table on the column's type, so a replay changes nothing. The
-- views that read the column block ALTER TYPE: fact_credit_market_full comes
-- back right below, and vw_fre_debt_terms_ticker (analytical, file 46) is
-- recreated here from its own definition, so its readers never miss it.
DO $credit_sha_bytea$
DECLARE
    pending TEXT[];
    t TEXT;
    c RECORD;
    ticker_def TEXT;
    ticker_comment TEXT;
    role_name TEXT;
BEGIN
    SELECT array_agg(a.attrelid::regclass::text) INTO pending
      FROM pg_attribute a
     WHERE a.attrelid IN (to_regclass('public.fact_credit_observation'),
                          to_regclass('public.b3_credit_capture_row'))
       AND a.attname = 'row_sha256' AND NOT a.attisdropped
       AND a.atttypid = 'text'::regtype;
    IF pending IS NULL THEN
        RETURN;
    END IF;
    IF to_regclass('public.vw_fre_debt_terms_ticker') IS NOT NULL THEN
        ticker_def := pg_get_viewdef('public.vw_fre_debt_terms_ticker'::regclass);
        ticker_comment := obj_description('public.vw_fre_debt_terms_ticker'::regclass, 'pg_class');
        DROP VIEW public.vw_fre_debt_terms_ticker;
    END IF;
    DROP VIEW IF EXISTS public.fact_credit_market_full;
    FOREACH t IN ARRAY pending LOOP
        FOR c IN SELECT conname FROM pg_constraint
                  WHERE conrelid = t::regclass AND contype = 'c'
                    AND pg_get_constraintdef(oid) LIKE '%row_sha256%' LOOP
            EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', t, c.conname);
        END LOOP;
        EXECUTE format('ALTER TABLE %s ALTER COLUMN row_sha256 TYPE BYTEA '
                       'USING decode(row_sha256, ''hex'')', t);
        EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I CHECK (octet_length(row_sha256) = 32)',
                       t, (SELECT relname FROM pg_class WHERE oid = t::regclass) || '_row_sha256_check');
    END LOOP;
    IF ticker_def IS NOT NULL THEN
        EXECUTE 'CREATE VIEW public.vw_fre_debt_terms_ticker AS ' || ticker_def;
        EXECUTE format('COMMENT ON VIEW public.vw_fre_debt_terms_ticker IS %L', ticker_comment);
        REVOKE ALL ON public.vw_fre_debt_terms_ticker FROM PUBLIC;
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
                EXECUTE format('REVOKE ALL ON public.vw_fre_debt_terms_ticker FROM %I', role_name);
            END IF;
        END LOOP;
    END IF;
END
$credit_sha_bytea$;

-- Every reader of a capture's facts reads them here, never a table: legacy rows
-- keyed by capture, and the rows each newer capture links to.
CREATE OR REPLACE VIEW fact_credit_market_full WITH (security_invoker = true) AS
SELECT f.capture_id, f.source, f.instrument_code, f.trade_date, f.settlement_date,
       f.trade_classification, f.isin, f.issuer_name, f.metric, f.unit, f.value,
       f.row_sha256
FROM public.fact_credit_market f
UNION ALL
SELECT r.capture_id, o.source, o.instrument_code, o.trade_date, o.settlement_date,
       o.trade_classification, o.isin, o.issuer_name, o.metric, o.unit, o.value,
       encode(o.row_sha256, 'hex') AS row_sha256
FROM public.b3_credit_capture_row r
JOIN public.fact_credit_observation o
  ON o.trade_date = r.trade_date AND o.row_sha256 = r.row_sha256;

COMMENT ON TABLE fact_credit_observation IS
    'Long DEB-only observations stored once per source row: source instrument/date/settlement/classification/metric plus row_sha256, the SHA-256 of the whole source row as 32 bytes (fact_credit_market_full returns it as hex). A capture reaches its rows through b3_credit_capture_row; read both through fact_credit_market_full. A revised row is a new row_sha256 and a new fact. Same metric semantics as fact_credit_market. Private until a reviewed serving contract exists.';
COMMENT ON TABLE b3_credit_capture_row IS
    'The source rows one B3 credit capture held, by trade date and row_sha256. A row absent here was not in that capture, so selecting the latest eligible capture per trade date keeps removed rows removed.';
COMMENT ON VIEW fact_credit_market_full IS
    'Every credit fact by capture, in fact_credit_market''s columns (row_sha256 as hex text in both arms): legacy rows of fact_credit_market and the fact_credit_observation rows each newer capture links to in b3_credit_capture_row. Choose the latest eligible capture per trade date before joining.';

ALTER TABLE fact_credit_observation ENABLE ROW LEVEL SECURITY;
ALTER TABLE b3_credit_capture_row ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON fact_credit_observation, b3_credit_capture_row, fact_credit_market_full FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON fact_credit_observation, b3_credit_capture_row, fact_credit_market_full FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;

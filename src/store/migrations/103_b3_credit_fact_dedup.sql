-- B3 credit facts stored once per source row (#1388), the design of #1364 (102).
-- fact_credit_market keys on capture_id, so every unchanged observation of a
-- session was stored again under each capture of the moving window. A new
-- capture writes its facts once, keyed by the source natural key plus the
-- row_sha256 of the whole source row, and links itself to the rows it held.
-- A revised row has a new row_sha256, so it is a new fact and the old one stays:
-- an earlier as-of read and an A -> B -> A revision still read what they read.
-- A row the source removed is not linked to the later capture, so selecting the
-- latest eligible capture per trade date still drops it.
-- Existing fact_credit_market rows are not rewritten here; readers read the
-- union of both layouts through fact_credit_market_full.
BEGIN;

CREATE TABLE IF NOT EXISTS fact_credit_observation (
    source                TEXT NOT NULL,
    instrument_code       TEXT NOT NULL CHECK (btrim(instrument_code) <> ''),
    trade_date            DATE NOT NULL,
    settlement_date       DATE NOT NULL CHECK (settlement_date >= trade_date),
    trade_classification  TEXT NOT NULL CHECK (btrim(trade_classification) <> ''),
    isin                  TEXT,
    issuer_name           TEXT,
    metric                TEXT NOT NULL,
    unit                  TEXT NOT NULL,
    value                 NUMERIC,
    row_sha256            TEXT NOT NULL CHECK (row_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT uq_fact_credit_observation UNIQUE (
        instrument_code, trade_date, settlement_date, trade_classification, metric, row_sha256
    )
);
CREATE INDEX IF NOT EXISTS idx_fact_credit_observation_row
    ON fact_credit_observation (row_sha256, trade_date);

-- One row per source row a capture held, never per metric. The capture row is
-- written (status captured) before its facts and links, so the key holds.
CREATE TABLE IF NOT EXISTS b3_credit_capture_row (
    capture_id    UUID NOT NULL REFERENCES b3_credit_capture(capture_id),
    trade_date    DATE NOT NULL,
    row_sha256    TEXT NOT NULL CHECK (row_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT uq_b3_credit_capture_row UNIQUE (capture_id, trade_date, row_sha256)
);
CREATE INDEX IF NOT EXISTS idx_b3_credit_capture_row_sha
    ON b3_credit_capture_row (row_sha256, trade_date);

-- Every reader of a capture's facts reads them here, never a table: legacy rows
-- keyed by capture, and the rows each newer capture links to.
-- Edited by #1431: migration 106 makes row_sha256 BYTEA in both new tables,
-- and schema.sql converts it before this file replays. A TEXT/BYTEA UNION
-- fails, so the view encodes the column to hex when it is BYTEA and selects it
-- as it is while it is still TEXT (this file applied on its own).
DO $credit_full_view$
BEGIN
    EXECUTE format($view$
CREATE OR REPLACE VIEW fact_credit_market_full WITH (security_invoker = true) AS
SELECT f.capture_id, f.source, f.instrument_code, f.trade_date, f.settlement_date,
       f.trade_classification, f.isin, f.issuer_name, f.metric, f.unit, f.value,
       f.row_sha256
FROM public.fact_credit_market f
UNION ALL
SELECT r.capture_id, o.source, o.instrument_code, o.trade_date, o.settlement_date,
       o.trade_classification, o.isin, o.issuer_name, o.metric, o.unit, o.value,
       %s AS row_sha256
FROM public.b3_credit_capture_row r
JOIN public.fact_credit_observation o
  ON o.trade_date = r.trade_date AND o.row_sha256 = r.row_sha256
$view$,
        CASE WHEN (SELECT a.atttypid FROM pg_attribute a
                    WHERE a.attrelid = 'public.fact_credit_observation'::regclass
                      AND a.attname = 'row_sha256' AND NOT a.attisdropped) = 'bytea'::regtype
             THEN 'encode(o.row_sha256, ''hex'')' ELSE 'o.row_sha256' END);
END
$credit_full_view$;

COMMENT ON TABLE fact_credit_observation IS
    'Long DEB-only observations stored once per source row: source instrument/date/settlement/classification/metric plus row_sha256, the SHA-256 of the whole source row. A capture reaches its rows through b3_credit_capture_row; read both through fact_credit_market_full. A revised row is a new row_sha256 and a new fact. Same metric semantics as fact_credit_market. Private until a reviewed serving contract exists.';
COMMENT ON TABLE b3_credit_capture_row IS
    'The source rows one B3 credit capture held, by trade date and row_sha256. A row absent here was not in that capture, so selecting the latest eligible capture per trade date keeps removed rows removed.';
COMMENT ON VIEW fact_credit_market_full IS
    'Every credit fact by capture, in fact_credit_market''s columns: legacy rows of fact_credit_market and the fact_credit_observation rows each newer capture links to in b3_credit_capture_row. Choose the latest eligible capture per trade date before joining.';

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

-- B3 credit raw files stored once per trade-date piece (#1364). A capture keeps
-- its own row, payload_sha256 and audit identity; its bytes move to pieces keyed
-- by their SHA-256, so a session repeated in later captures is stored once.
-- Existing captures keep raw_csv inline and are not rewritten here.
BEGIN;

CREATE TABLE IF NOT EXISTS b3_credit_raw_piece (
    piece_sha256  TEXT NOT NULL CHECK (piece_sha256 ~ '^[0-9a-f]{64}$'),
    byte_length   INTEGER NOT NULL CHECK (byte_length >= 0),
    body          TEXT NOT NULL,
    CONSTRAINT uq_b3_credit_raw_piece UNIQUE (piece_sha256),
    CONSTRAINT ck_b3_credit_raw_piece_hash CHECK (
        encode(sha256(convert_to(body, 'UTF8')), 'hex') = piece_sha256
        AND octet_length(convert_to(body, 'UTF8')) = byte_length
    )
);

-- No foreign key to b3_credit_capture, on purpose: the manifest is written
-- BEFORE its capture row, so a capture row exists only once every piece of its
-- file is listed. A failed run can leave a manifest with no capture; its
-- capture_id is the cvm_ingest_log run_id of that failed run.
CREATE TABLE IF NOT EXISTS b3_credit_capture_piece (
    capture_id    UUID NOT NULL,
    ordinal       INTEGER NOT NULL CHECK (ordinal >= 0),
    piece_sha256  TEXT NOT NULL REFERENCES b3_credit_raw_piece(piece_sha256),
    trade_date    DATE,
    CONSTRAINT uq_b3_credit_capture_piece UNIQUE (capture_id, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_b3_credit_capture_piece_sha
    ON b3_credit_capture_piece (piece_sha256);

ALTER TABLE public.b3_credit_capture ALTER COLUMN raw_csv DROP NOT NULL;
ALTER TABLE public.b3_credit_capture
    ADD COLUMN IF NOT EXISTS raw_pieces INTEGER
    CONSTRAINT ck_credit_capture_raw_storage CHECK (
        (raw_csv IS NOT NULL AND raw_pieces IS NULL)
        OR (raw_csv IS NULL AND raw_pieces IS NOT NULL AND raw_pieces > 0)
    );

-- Every reader of a capture's file reads raw_csv here, never the table: inline
-- for an old capture, rebuilt from its pieces for a new one. A manifest that
-- does not hold every piece yields NULL, never a partial file.
CREATE OR REPLACE VIEW b3_credit_capture_full WITH (security_invoker = true) AS
SELECT c.capture_id, c.source, c.requested_from, c.requested_to, c.observed_at,
       c.source_url, c.payload_sha256,
       COALESCE(c.raw_csv, (
           SELECT CASE WHEN count(*) = c.raw_pieces
                       THEN string_agg(p.body, '' ORDER BY m.ordinal) END
           FROM public.b3_credit_capture_piece m
           JOIN public.b3_credit_raw_piece p USING (piece_sha256)
           WHERE m.capture_id = c.capture_id
       )) AS raw_csv,
       c.status, c.expected_dates, c.delivered_dates, c.missing_dates,
       c.source_rows, c.debenture_rows, c.dropped_rows, c.debenture_gap_dates,
       c.raw_pieces
FROM public.b3_credit_capture c;

COMMENT ON TABLE b3_credit_raw_piece IS
    'Raw B3 ConsolidatedRecords bytes, one row per distinct piece (a run of lines of one trade date, or the header). Keyed by the SHA-256 of its UTF-8 bytes, so a session repeated across captures is stored once and a changed session is stored again.';
COMMENT ON TABLE b3_credit_capture_piece IS
    'The ordered pieces that rebuild one capture''s exact raw file. trade_date is NULL for the header and for lines without a parseable trade date.';
COMMENT ON COLUMN public.b3_credit_capture.raw_csv IS
    'Inline raw file for captures stored before migration 102; NULL when the file is stored as pieces (raw_pieces). Read the file through b3_credit_capture_full.';
COMMENT ON COLUMN public.b3_credit_capture.raw_pieces IS
    'Number of b3_credit_capture_piece rows that rebuild this capture''s raw file; NULL for an inline raw_csv.';
COMMENT ON VIEW b3_credit_capture_full IS
    'b3_credit_capture with raw_csv always holding the full raw file: inline, or rebuilt from its pieces in order. Its SHA-256 equals payload_sha256. NULL raw_csv means the manifest is incomplete.';

ALTER TABLE b3_credit_raw_piece ENABLE ROW LEVEL SECURITY;
ALTER TABLE b3_credit_capture_piece ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON b3_credit_raw_piece, b3_credit_capture_piece, b3_credit_capture_full FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON b3_credit_raw_piece, b3_credit_capture_piece, b3_credit_capture_full FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;

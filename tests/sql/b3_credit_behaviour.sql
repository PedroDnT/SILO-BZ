-- Synthetic captures only. Runs after schema and migrations (74, 102, 103); rolls back all rows.
BEGIN;

INSERT INTO b3_credit_capture (
    capture_id, source, requested_from, requested_to, observed_at, source_url,
    payload_sha256, raw_csv, status, expected_dates, delivered_dates, missing_dates,
    source_rows, debenture_rows, dropped_rows
)
SELECT v.id::uuid, 'b3_bdi_consolidated_records', DATE '2026-10-05', DATE '2026-10-05',
       v.seen::timestamptz, 'test-only', repeat(v.hash, 64), 'synthetic test capture',
       'complete', '["2026-10-05"]'::jsonb, '["2026-10-05"]'::jsonb, '[]'::jsonb,
       2, v.n, 0
FROM (VALUES
    ('11111111-1111-4111-8111-111111111111', '2026-10-06 09:00:00-03', 'a', 2),
    ('22222222-2222-4222-8222-222222222222', '2026-10-06 10:00:00-03', 'b', 1),
    ('33333333-3333-4333-8333-333333333333', '2026-10-06 11:00:00-03', 'a', 2)
) AS v(id, seen, hash, n)
ON CONFLICT (capture_id) DO UPDATE SET observed_at = EXCLUDED.observed_at;

INSERT INTO fact_credit_market (
    capture_id, source, instrument_code, trade_date, settlement_date,
    trade_classification, metric, unit, value, row_sha256
)
SELECT v.id::uuid, 'b3_bdi_consolidated_records', v.code, DATE '2026-10-05',
       DATE '2026-10-05', 'Extragrupo', 'volume_brl', 'BRL', v.amount, repeat('a', 64)
FROM (VALUES
    ('11111111-1111-4111-8111-111111111111', 'TEST11', 100),
    ('11111111-1111-4111-8111-111111111111', 'TEST22', 200),
    ('22222222-2222-4222-8222-222222222222', 'TEST11', 110),
    ('33333333-3333-4333-8333-333333333333', 'TEST11', 100),
    ('33333333-3333-4333-8333-333333333333', 'TEST22', 200)
) AS v(id, code, amount)
ON CONFLICT (capture_id, instrument_code, trade_date, settlement_date, trade_classification, metric)
DO UPDATE SET value = EXCLUDED.value;

-- Same source row, same capture: replay is an upsert, never another observation.
INSERT INTO fact_credit_market (
    capture_id, source, instrument_code, trade_date, settlement_date,
    trade_classification, metric, unit, value, row_sha256
)
VALUES ('11111111-1111-4111-8111-111111111111', 'b3_bdi_consolidated_records',
        'TEST11', '2026-10-05', '2026-10-05', 'Extragrupo', 'volume_brl', 'BRL', 100,
        repeat('a', 64))
ON CONFLICT (capture_id, instrument_code, trade_date, settlement_date, trade_classification, metric)
DO UPDATE SET value = EXCLUDED.value;

DO $test$
DECLARE r RECORD; n INTEGER; amount NUMERIC;
BEGIN
    SELECT count(*) INTO n FROM fact_credit_market
    WHERE capture_id IN ('11111111-1111-4111-8111-111111111111',
                         '22222222-2222-4222-8222-222222222222',
                         '33333333-3333-4333-8333-333333333333');
    IF n <> 5 THEN RAISE EXCEPTION 'capture replay duplicated facts: %', n; END IF;

    FOR r IN SELECT * FROM (VALUES
        ('2026-10-06 08:30:00-03'::timestamptz, 0, NULL::numeric),
        ('2026-10-06 09:30:00-03'::timestamptz, 2, 300::numeric),
        ('2026-10-06 10:30:00-03'::timestamptz, 1, 110::numeric),
        ('2026-10-06 11:30:00-03'::timestamptz, 2, 300::numeric)
    ) AS cut(cutoff, expected_count, expected_amount) LOOP
        -- Select the entire latest capture for each date BEFORE joining facts.
        -- Ranking per instrument would resurrect TEST22 after its removal.
        WITH chosen AS (
            SELECT DISTINCT ON (c.source, d.trade_date)
                   c.capture_id, c.source, d.trade_date
            FROM b3_credit_capture c
            CROSS JOIN LATERAL (
                SELECT value::date AS trade_date
                FROM jsonb_array_elements_text(c.delivered_dates)
            ) d
            WHERE c.status = 'complete' AND c.observed_at <= r.cutoff
              AND c.capture_id IN ('11111111-1111-4111-8111-111111111111',
                                   '22222222-2222-4222-8222-222222222222',
                                   '33333333-3333-4333-8333-333333333333')
              AND d.trade_date = DATE '2026-10-05'
            ORDER BY c.source, d.trade_date, c.observed_at DESC, c.capture_id DESC
        )
        SELECT count(*), sum(f.value) INTO n, amount
        FROM chosen c JOIN fact_credit_market f
          ON f.capture_id = c.capture_id AND f.trade_date = c.trade_date
        WHERE f.metric = 'volume_brl';
        IF n <> r.expected_count OR amount IS DISTINCT FROM r.expected_amount THEN
            RAISE EXCEPTION 'as-of failure at %: count %, amount %', r.cutoff, n, amount;
        END IF;
    END LOOP;

    BEGIN
        UPDATE b3_credit_capture SET missing_dates = '["2026-10-05"]'::jsonb
        WHERE capture_id = '11111111-1111-4111-8111-111111111111';
        RAISE EXCEPTION 'complete capture accepted missing date';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        UPDATE b3_credit_capture SET dropped_rows = 1
        WHERE capture_id = '11111111-1111-4111-8111-111111111111';
        RAISE EXCEPTION 'complete capture accepted dropped row';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    IF EXISTS (
        SELECT 1 FROM pg_roles client_role
        WHERE client_role.rolname IN ('anon', 'authenticated', 'silo_api')
          AND (has_table_privilege(client_role.rolname, 'b3_credit_capture', 'SELECT')
               OR has_table_privilege(client_role.rolname, 'fact_credit_market', 'SELECT'))
    ) THEN RAISE EXCEPTION 'credit landing tables exposed to client role'; END IF;
END
$test$;

-- Migration 103 (#1388): two captures of one session store its facts once. The
-- second capture repeats TEST11 unchanged and drops TEST22; each links its rows.
INSERT INTO b3_credit_capture (
    capture_id, source, requested_from, requested_to, observed_at, source_url,
    payload_sha256, raw_csv, status, expected_dates, delivered_dates, missing_dates,
    source_rows, debenture_rows, dropped_rows
)
SELECT v.id::uuid, 'b3_bdi_consolidated_records', DATE '2026-10-07', DATE '2026-10-07',
       v.seen::timestamptz, 'test-only', repeat('c', 64), 'synthetic test capture',
       'complete', '["2026-10-07"]'::jsonb, '["2026-10-07"]'::jsonb, '[]'::jsonb, 2, v.n, 0
FROM (VALUES
    ('44444444-4444-4444-8444-444444444444', '2026-10-08 09:00:00-03', 2),
    ('55555555-5555-4555-8555-555555555555', '2026-10-08 10:00:00-03', 1)
) AS v(id, seen, n);

-- One upsert per capture, as the ingest writes them.
INSERT INTO fact_credit_observation (
    source, instrument_code, trade_date, settlement_date, trade_classification,
    metric, unit, value, row_sha256
)
SELECT 'b3_bdi_consolidated_records', v.code, DATE '2026-10-07', DATE '2026-10-07',
       'Extragrupo', 'volume_brl', 'BRL', v.amount, decode(repeat(v.hash, 64), 'hex')
FROM (VALUES ('TEST11', 100, 'd'), ('TEST22', 200, 'e')) AS v(code, amount, hash)  -- capture 4
ON CONFLICT (instrument_code, trade_date, settlement_date, trade_classification, metric, row_sha256)
DO UPDATE SET value = EXCLUDED.value;

INSERT INTO fact_credit_observation (
    source, instrument_code, trade_date, settlement_date, trade_classification,
    metric, unit, value, row_sha256
)
SELECT 'b3_bdi_consolidated_records', v.code, DATE '2026-10-07', DATE '2026-10-07',
       'Extragrupo', 'volume_brl', 'BRL', v.amount, decode(repeat(v.hash, 64), 'hex')
FROM (VALUES ('TEST11', 100, 'd')) AS v(code, amount, hash)  -- capture 5: the same row again
ON CONFLICT (instrument_code, trade_date, settlement_date, trade_classification, metric, row_sha256)
DO UPDATE SET value = EXCLUDED.value;

INSERT INTO b3_credit_capture_row (capture_id, trade_date, row_sha256)
SELECT v.id::uuid, DATE '2026-10-07', decode(repeat(v.hash, 64), 'hex')
FROM (VALUES
    ('44444444-4444-4444-8444-444444444444', 'd'),
    ('44444444-4444-4444-8444-444444444444', 'e'),
    ('55555555-5555-4555-8555-555555555555', 'd')
) AS v(id, hash)
ON CONFLICT (capture_id, trade_date, row_sha256) DO NOTHING;

DO $once$
DECLARE r RECORD; n INTEGER; amount NUMERIC;
BEGIN
    SELECT count(*) INTO n FROM fact_credit_observation WHERE trade_date = DATE '2026-10-07';
    IF n <> 2 THEN RAISE EXCEPTION 'repeated session stored its facts again: %', n; END IF;
    SELECT count(*) INTO n FROM fact_credit_market_full
    WHERE capture_id IN ('44444444-4444-4444-8444-444444444444',
                         '55555555-5555-4555-8555-555555555555');
    IF n <> 3 THEN RAISE EXCEPTION 'captures do not read the rows they held: %', n; END IF;
    -- #1431: the tables hold 32 bytes; the view still returns the 64-char hex.
    SELECT count(*) INTO n FROM fact_credit_market_full
    WHERE capture_id = '44444444-4444-4444-8444-444444444444'
      AND row_sha256 IN (repeat('d', 64), repeat('e', 64));
    IF n <> 2 THEN RAISE EXCEPTION 'view does not return row_sha256 as hex: %', n; END IF;
    BEGIN
        INSERT INTO b3_credit_capture_row (capture_id, trade_date, row_sha256)
        VALUES ('44444444-4444-4444-8444-444444444444', DATE '2026-10-07',
                convert_to(repeat('f', 64), 'UTF8'));
        RAISE EXCEPTION 'a 64-byte row_sha256 was accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;

    FOR r IN SELECT * FROM (VALUES
        ('2026-10-08 09:30:00-03'::timestamptz, 2, 300::numeric),
        ('2026-10-08 10:30:00-03'::timestamptz, 1, 100::numeric)
    ) AS cut(cutoff, expected_count, expected_amount) LOOP
        WITH chosen AS (
            SELECT DISTINCT ON (c.source, d.trade_date) c.capture_id, d.trade_date
            FROM b3_credit_capture c
            CROSS JOIN LATERAL (
                SELECT value::date AS trade_date
                FROM jsonb_array_elements_text(c.delivered_dates)
            ) d
            WHERE c.status = 'complete' AND c.observed_at <= r.cutoff
              AND c.capture_id IN ('44444444-4444-4444-8444-444444444444',
                                   '55555555-5555-4555-8555-555555555555')
            ORDER BY c.source, d.trade_date, c.observed_at DESC, c.capture_id DESC
        )
        SELECT count(*), sum(f.value) INTO n, amount
        FROM chosen c JOIN fact_credit_market_full f
          ON f.capture_id = c.capture_id AND f.trade_date = c.trade_date;
        -- TEST22 is stored, but the later capture does not link it: it stays removed.
        IF n <> r.expected_count OR amount IS DISTINCT FROM r.expected_amount THEN
            RAISE EXCEPTION 'as-of failure through links at %: count %, amount %',
                r.cutoff, n, amount;
        END IF;
    END LOOP;
    IF EXISTS (
        SELECT 1 FROM pg_roles client_role
        WHERE client_role.rolname IN ('anon', 'authenticated', 'silo_api')
          AND (has_table_privilege(client_role.rolname, 'fact_credit_observation', 'SELECT')
               OR has_table_privilege(client_role.rolname, 'b3_credit_capture_row', 'SELECT')
               OR has_table_privilege(client_role.rolname, 'fact_credit_market_full', 'SELECT'))
    ) THEN RAISE EXCEPTION 'credit fact tables exposed to client role'; END IF;
END
$once$;

ROLLBACK;

-- Synthetic captures only. Runs after migration 102; rolls back all rows.
-- An old capture keeps its inline raw_csv; a new one is rebuilt from its pieces.
BEGIN;

INSERT INTO b3_credit_raw_piece (piece_sha256, byte_length, body)
SELECT encode(sha256(convert_to(v.body, 'UTF8')), 'hex'),
       octet_length(convert_to(v.body, 'UTF8')), v.body
FROM (VALUES (E'Data Negócio;Instrumento\n'), (E'05/10/2026;DEB\n'), (E'06/10/2026;DEB\n'))
    AS v(body)
ON CONFLICT (piece_sha256) DO UPDATE SET body = EXCLUDED.body;

INSERT INTO b3_credit_capture (
    capture_id, source, requested_from, requested_to, observed_at, source_url,
    payload_sha256, raw_csv, raw_pieces, status, expected_dates, delivered_dates,
    missing_dates, source_rows, debenture_rows, dropped_rows
)
SELECT v.id::uuid, 'b3_bdi_consolidated_records', DATE '2026-10-05', DATE '2026-10-06',
       '2026-10-07 09:00:00-03'::timestamptz, 'test-only',
       encode(sha256(convert_to(v.full_text, 'UTF8')), 'hex'), v.inline, v.pieces,
       'captured', '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, 0, 0, 0
FROM (VALUES
    ('44444444-4444-4444-8444-444444444444', E'Data Negócio;Instrumento\n05/10/2026;DEB\n06/10/2026;DEB\n',
     E'Data Negócio;Instrumento\n05/10/2026;DEB\n06/10/2026;DEB\n', NULL::integer),
    ('55555555-5555-4555-8555-555555555555', E'Data Negócio;Instrumento\n05/10/2026;DEB\n06/10/2026;DEB\n',
     NULL, 3),
    ('66666666-6666-4666-8666-666666666666', E'Data Negócio;Instrumento\n06/10/2026;DEB\n',
     NULL, 2),
    ('77777777-7777-4777-8777-777777777777', E'Data Negócio;Instrumento\n05/10/2026;DEB\n06/10/2026;DEB\n',
     NULL, 3)
) AS v(id, full_text, inline, pieces)
ON CONFLICT (capture_id) DO UPDATE SET observed_at = EXCLUDED.observed_at;

INSERT INTO b3_credit_capture_piece (capture_id, ordinal, piece_sha256, trade_date)
SELECT v.id::uuid, v.ordinal, encode(sha256(convert_to(v.body, 'UTF8')), 'hex'), v.day::date
FROM (VALUES
    ('55555555-5555-4555-8555-555555555555', 0, E'Data Negócio;Instrumento\n', NULL),
    ('55555555-5555-4555-8555-555555555555', 1, E'05/10/2026;DEB\n', '2026-10-05'),
    ('55555555-5555-4555-8555-555555555555', 2, E'06/10/2026;DEB\n', '2026-10-06'),
    ('66666666-6666-4666-8666-666666666666', 0, E'Data Negócio;Instrumento\n', NULL),
    ('66666666-6666-4666-8666-666666666666', 1, E'06/10/2026;DEB\n', '2026-10-06'),
    -- An interrupted manifest: 2 of 3 pieces. It must never read as a file.
    ('77777777-7777-4777-8777-777777777777', 0, E'Data Negócio;Instrumento\n', NULL),
    ('77777777-7777-4777-8777-777777777777', 1, E'05/10/2026;DEB\n', '2026-10-05')
) AS v(id, ordinal, body, day)
ON CONFLICT (capture_id, ordinal) DO UPDATE SET piece_sha256 = EXCLUDED.piece_sha256;

DO $test$
DECLARE n INTEGER;
BEGIN
    SELECT count(*) INTO n FROM b3_credit_capture_full
    WHERE capture_id IN ('44444444-4444-4444-8444-444444444444',
                         '55555555-5555-4555-8555-555555555555',
                         '66666666-6666-4666-8666-666666666666')
      AND encode(sha256(convert_to(raw_csv, 'UTF8')), 'hex') = payload_sha256;
    IF n <> 3 THEN RAISE EXCEPTION 'raw files rebuilt with the right hash: % of 3', n; END IF;

    IF (SELECT raw_csv FROM b3_credit_capture_full
        WHERE capture_id = '77777777-7777-4777-8777-777777777777') IS NOT NULL THEN
        RAISE EXCEPTION 'a short manifest read as a file';
    END IF;

    -- The 06/10 piece is shared by two captures and stored once.
    SELECT count(DISTINCT piece_sha256) INTO n FROM b3_credit_capture_piece
    WHERE capture_id IN ('55555555-5555-4555-8555-555555555555',
                         '66666666-6666-4666-8666-666666666666');
    IF n <> 3 THEN RAISE EXCEPTION 'shared piece stored % times', n; END IF;

    BEGIN
        INSERT INTO b3_credit_raw_piece (piece_sha256, byte_length, body)
        VALUES (repeat('0', 64), 3, 'abc');
        RAISE EXCEPTION 'a piece was accepted under a wrong hash';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        UPDATE b3_credit_capture SET raw_pieces = 1
        WHERE capture_id = '44444444-4444-4444-8444-444444444444';
        RAISE EXCEPTION 'a capture held both an inline file and pieces';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        UPDATE b3_credit_capture SET raw_pieces = NULL
        WHERE capture_id = '55555555-5555-4555-8555-555555555555';
        RAISE EXCEPTION 'a capture was accepted with no raw file at all';
    EXCEPTION WHEN check_violation THEN NULL;
    END;

    IF EXISTS (
        SELECT 1 FROM pg_roles client_role
        WHERE client_role.rolname IN ('anon', 'authenticated', 'silo_api')
          AND (has_table_privilege(client_role.rolname, 'b3_credit_raw_piece', 'SELECT')
               OR has_table_privilege(client_role.rolname, 'b3_credit_capture_piece', 'SELECT')
               OR has_table_privilege(client_role.rolname, 'b3_credit_capture_full', 'SELECT'))
    ) THEN RAISE EXCEPTION 'credit raw pieces exposed to client role'; END IF;
END
$test$;

ROLLBACK;

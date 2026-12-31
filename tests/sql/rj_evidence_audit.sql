-- From the repository root after schema.sql, on a disposable local database:
-- psql -X -d silo_rj_audit_test -f tests/sql/rj_evidence_audit.sql
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL plpgsql.check_asserts = on;
\if :{?rj_actions}
    SELECT :'rj_actions' = 'true' AND current_database() = 'silo_ci'
           AND (:'HOST' = 'localhost' OR inet_server_addr() IS NULL) AS rj_test_db \gset
\else
    SELECT current_database() = 'silo_rj_audit_test' AND inet_server_addr() IS NULL AS rj_test_db \gset
\endif
\if :rj_test_db
\else
    DO $$ BEGIN RAISE EXCEPTION 'Use the disposable local database or the SQL CI job'; END $$;
\endif
DO $$
BEGIN
    IF EXISTS (SELECT FROM public.rj_case LIMIT 1)
       OR EXISTS (SELECT FROM public.rj_document LIMIT 1)
       OR EXISTS (SELECT FROM public.cvm_ingest_log LIMIT 1) THEN
        RAISE EXCEPTION 'Need empty test tables';
    END IF;
END $$;

-- Run the actual standalone query, including its limits and visibility guard.
\set audit_sql `cat scripts/audit_rj_evidence.sql`
CREATE TEMP VIEW audit_result WITH (security_invoker = true) AS :audit_sql;
DO $$
BEGIN
    ASSERT (SELECT status = 'empty_frame' AND inventory IS NULL FROM audit_result);
END $$;

-- Case 1 has multiple sources and links. Cases 7 and 9 need two sources.
-- Only 7 lacks a site receipt. Case 8 has an old success and a newer skip.
INSERT INTO public.rj_case (id, numero_processo, source, tribunal, devedor_nome, devedor_cnpj)
SELECT id, lpad(n::text, 20, '0'), source, court, name, direct_id
FROM (VALUES
    (1,    1, 'aj_site:a.example', NULL,    'Synthetic A', NULL),
    (2,    1, 'djen',              'COURT', NULL,          NULL),
    (3,    2, 'djen',              'COURT', NULL,          NULL),
    (4,    3, 'aj_site:a.example', NULL,    'Synthetic C', '00000000000000'),
    (5,    4, 'aj_site:a.example', NULL,    E'\t \n',      NULL),
    (6,    5, 'aj_site:a.example', NULL,    'Synthetic E', NULL),
    (7,    6, 'djen',              NULL,    NULL,          NULL),
    (8,    7, 'aj_site:b.example', NULL,    'Synthetic G', NULL),
    (9,    7, 'djen',              'COURT', NULL,          NULL),
    (2000, 8, 'aj_site:c.example', NULL,    'Synthetic H', NULL),
    (2001, 9, 'aj_site:a.example', NULL,    'Synthetic I', NULL),
    (1000000000001, 9, 'djen',     'COURT', NULL,          NULL)
) t(id, n, source, court, name, direct_id);

DO $$
BEGIN
    ASSERT (SELECT inventory @> '{"cases":9,"links":0,"receipts":0,
            "strata":{"named_no_link":6,"unnamed_no_link":3},
            "case_receipts":{"missing":12,"no_completed_success":12},
            "digests":{"links_sha256":null,"receipts_sha256":null}}'
            FROM audit_result), 'keep the full denominator when evidence is empty';
END $$;

INSERT INTO public.rj_document (id, numero_processo, source, url, found_on, tipo, http_status, data_publicacao)
SELECT id, lpad(n::text, 20, '0'), source, 'https://test.invalid/' || id,
       'https://test.invalid/link-page', 'outros', code, publication
FROM (VALUES
    (1,     1, 'aj_site:a.example', 200, DATE '2026-01-03'),
    (2,     1, 'aj_site:a.example', 299, NULL),
    (3,     1, 'djen',              200, NULL),
    (4,     2, 'djen',              204, NULL),
    (5,     3, 'aj_site:a.example', NULL,NULL),
    (6,     4, 'aj_site:a.example', 199, NULL),
    (7,     4, 'aj_site:a.example', 300, NULL),
    (8,     7, 'aj_site:b.example', 404, NULL),
    (20000, 7, 'djen',              200, NULL),
    (20001, 8, 'aj_site:c.example', 201, NULL),
    (1000000000001, 9, 'djen',       299, NULL)
) t(id, n, source, code, publication);

INSERT INTO public.cvm_ingest_log (id, entity, doc_type, status, started_at, finished_at)
SELECT id, entity, key, status, TIMESTAMPTZ '2026-01-01 00:00-03' + id * interval '1 hour',
       TIMESTAMPTZ '2026-01-01 00:01-03' + id * interval '1 hour'
FROM (VALUES
    (1, 'rj',    'aj_site:a.example', 'ok'),
    (2, 'rj',    'djen:COURT',        'ok'),
    (3, 'rj',    'resolver',          'ok'),
    (4, 'rj',    'aj_site:c.example', 'ok'),
    (5, 'rj',    'aj_site:c.example', 'skipped'),
    (6, 'other', 'aj_site:b.example', 'ok')
) t(id, entity, key, status);

CREATE TEMP TABLE baseline AS SELECT * FROM audit_result;
SAVEPOINT restricted_reader;
CREATE ROLE rj_evidence_test_reader NOLOGIN;
GRANT USAGE ON SCHEMA public TO rj_evidence_test_reader;
GRANT SELECT ON public.rj_case, public.rj_document, public.cvm_ingest_log TO rj_evidence_test_reader;
GRANT SELECT ON audit_result TO rj_evidence_test_reader;
SET LOCAL ROLE rj_evidence_test_reader;
DO $$
BEGIN
    ASSERT NOT EXISTS (SELECT FROM public.rj_case) AND NOT EXISTS (SELECT FROM public.rj_document),
           'the restricted role must see no case or link rows';
    ASSERT (SELECT status = 'restricted_visibility' AND inventory IS NULL FROM audit_result),
           'a restricted reader must never get an apparent population';
END $$;
ROLLBACK TO restricted_reader;

DO $$
DECLARE
    result jsonb;
BEGIN
    SELECT inventory INTO STRICT result FROM baseline WHERE status = 'inventory_only';
    ASSERT result @> '{
        "case_rows":12, "cases":9, "links":11, "direct_id_cases":1,
        "links_without_publication_date":10, "links_without_status":1,
        "dated_2xx_links":1, "dated_2xx_cases":1, "ok_clock_anomalies":0,
        "links_without_case":0, "links_without_case_source":0,
        "same_source_name_2xx":2, "same_source_latest_ok":1, "same_source_skipped_prior_ok":1,
        "cross_source_only_name_2xx":2, "cross_source_no_name_success":1,
        "cross_source_no_name_receipt":1,
        "strata":{"named_2xx":4,"unnamed_2xx":1,"named_link_no_2xx":1,
                  "unnamed_link_no_2xx":1,"named_no_link":1,"unnamed_no_link":1},
        "receipts":5, "case_receipts":{"missing":2,"missing_site":1,"no_completed_success":2,
                                      "latest_skipped":1,"latest_not_ok_or_missing":3}
    }'::jsonb, result::text;
    ASSERT result::text !~ '(Synthetic|test[.]invalid|example|COURT|00000000000000)';
    ASSERT (SELECT count(*) = 3 AND bool_and(value ~ '^[a-f0-9]{64}$')
            FROM jsonb_each_text(result->'digests'));
END $$;

SAVEPOINT check_receipt_semantics;
-- An explicit error for a naming site is different from a missing receipt.
-- Simulate a finish that inserted its own start row and a fast client clock.
UPDATE public.cvm_ingest_log SET entity = 'rj', status = 'error' WHERE id = 6;
UPDATE public.cvm_ingest_log SET finished_at = started_at - interval '1 second' WHERE id = 1;
UPDATE public.cvm_ingest_log SET finished_at = statement_timestamp() + interval '1 day' WHERE id = 2;
UPDATE public.rj_document SET data_publicacao = DATE '2026-01-03' WHERE id = 2;
DO $$
BEGIN
    ASSERT (SELECT inventory @> '{"dated_2xx_links":2,"dated_2xx_cases":1,
        "same_source_latest_ok":1,"ok_clock_anomalies":2,"cross_source_no_name_receipt":0,
        "cross_source_no_name_success":1,"case_receipts":{"missing":1,"missing_site":0,
        "no_completed_success":2}}' FROM audit_result), 'receipt status, clock and source';
END $$;
ROLLBACK TO check_receipt_semantics;

SET LOCAL TIME ZONE 'Asia/Tokyo';
SET LOCAL DateStyle = 'SQL, DMY';
DO $$
BEGIN
    ASSERT (SELECT inventory - 'observed_brt' FROM audit_result)
         = (SELECT inventory - 'observed_brt' FROM baseline), 'session settings changed the audit';
END $$;
UPDATE public.rj_case SET devedor_nome = 'Synthetic rename' WHERE id = 1;
UPDATE public.rj_document SET last_seen_at = last_seen_at + interval '1 second' WHERE id = 2;
UPDATE public.cvm_ingest_log SET parser_version = 'changed' WHERE id = 3;
DO $$
BEGIN
    ASSERT (SELECT inventory - 'observed_brt' - 'digests' FROM audit_result)
         = (SELECT inventory - 'observed_brt' - 'digests' FROM baseline);
    ASSERT (SELECT bool_and(sig.value <> (b.inventory->'digests'->>sig.key))
            FROM audit_result a CROSS JOIN baseline b, jsonb_each_text(a.inventory->'digests') sig),
            'same counts can hide changed evidence';
END $$;

INSERT INTO public.rj_document (id, numero_processo, source, url, found_on, tipo, http_status)
SELECT id, lpad(n::text, 20, '0'), 'aj_site:missing.example', 'https://test.invalid/' || id,
       'https://test.invalid/link-page', 'outros', 200
FROM (VALUES (65001, 1), (65002, 10)) t(id, n);
UPDATE public.cvm_ingest_log SET status = 'error' WHERE id = 5;
UPDATE public.cvm_ingest_log SET finished_at = NULL WHERE id = 1;
DO $$
BEGIN
    ASSERT (SELECT inventory @> '{"cases":9,"links":13,"links_without_case":1,
             "links_without_case_source":2,"same_source_latest_ok":0,
             "case_receipts":{"latest_skipped":0,"no_completed_success":7,
                              "latest_not_ok_or_missing":8}}'
            FROM audit_result), 'orphans, errors and unfinished receipts';
END $$;

SAVEPOINT check_case_cap;
INSERT INTO public.rj_case (id, numero_processo, source)
SELECT i, lpad(i::text, 20, '0'), 'aj_site:a.example' FROM generate_series(10000, 29987) i;
DO $$
BEGIN
    ASSERT (SELECT inventory->>'case_rows' = '20000' FROM audit_result), 'exact cap is valid';
END $$;
INSERT INTO public.rj_case (id, numero_processo, source)
VALUES (29988, '00000000000000029988', 'aj_site:a.example');
DO $$
BEGIN
    ASSERT (SELECT status = 'case_limit' AND inventory IS NULL FROM audit_result),
           'a clipped population must never produce totals or digests';
END $$;
ROLLBACK TO check_case_cap;

SAVEPOINT check_link_cap;
INSERT INTO public.rj_document (id, numero_processo, source, url, found_on, tipo)
SELECT i, '00000000000000000001', 'aj_site:a.example', 'https://test.invalid/' || i,
       'https://test.invalid/link-page', 'outros' FROM generate_series(100000, 199986) i;
DO $$
BEGIN
    ASSERT (SELECT inventory->>'links' = '100000' FROM audit_result), 'exact link cap is valid';
END $$;
INSERT INTO public.rj_document (id, numero_processo, source, url, found_on, tipo)
VALUES (199987, '00000000000000000001', 'aj_site:a.example', 'https://test.invalid/199987',
        'https://test.invalid/link-page', 'outros');
DO $$
BEGIN
    ASSERT (SELECT status = 'link_limit' AND inventory IS NULL FROM audit_result);
END $$;
ROLLBACK TO check_link_cap;

INSERT INTO public.cvm_ingest_log (id, entity, doc_type)
SELECT i, 'rj', 'resolver' FROM generate_series(100, 50094) i;
DO $$
BEGIN
    ASSERT (SELECT inventory->>'receipts' = '50000' FROM audit_result), 'exact receipt cap is valid';
END $$;
INSERT INTO public.cvm_ingest_log (id, entity, doc_type) VALUES (50095, 'rj', 'resolver');
DO $$
BEGIN
    ASSERT (SELECT status = 'receipt_limit' AND inventory IS NULL FROM audit_result);
END $$;
ROLLBACK;

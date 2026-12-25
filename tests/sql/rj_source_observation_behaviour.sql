-- public.rj_source_observation (36_rj_coverage.sql, #1404) on synthetic rows. Rolled back.
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO public.cvm_ingest_log (run_id, entity, doc_type, status, error_msg, started_at, finished_at) VALUES
    (gen_random_uuid(), 'rj', 'aj_site:down.example', 'error',   'before',           '2031-01-01 11:00Z', '2031-01-01 11:01Z'),
    (gen_random_uuid(), 'rj', 'aj_site:down.example', 'ok',      'cases=2',          '2031-01-02 11:00Z', '2031-01-02 11:01Z'),
    (gen_random_uuid(), 'rj', 'aj_site:down.example', 'skipped', 'site unreachable', '2031-01-03 11:00Z', '2031-01-03 11:01Z'),
    (gen_random_uuid(), 'rj', 'aj_site:down.example', 'error',   'too long',         '2031-01-10 11:00Z', '2031-01-10 11:01Z'),
    (gen_random_uuid(), 'rj', 'aj_site:up.example',   'error',   'x',                '2031-01-09 11:00Z', '2031-01-09 11:01Z'),
    (gen_random_uuid(), 'rj', 'aj_site:up.example',   'ok',      'cases=1',          '2031-01-10 11:00Z', '2031-01-10 11:01Z'),
    (gen_random_uuid(), 'rj', 'aj_site:never.example','error',   'x',                '2031-01-10 11:00Z', '2031-01-10 11:01Z'),
    (gen_random_uuid(), 'rj', 'djen:TJSP',            'ok',      NULL,               '2031-01-10 11:00Z', '2031-01-10 11:01Z');

-- One case only on the down site, one also on the other site.
INSERT INTO public.rj_case (numero_processo, source, last_seen_at) VALUES
    ('90000001120318260100', 'aj_site:down.example', '2031-01-02 11:00Z'),
    ('90000002120318260100', 'aj_site:down.example', '2031-01-02 11:00Z'),
    ('90000002120318260100', 'aj_site:up.example', '2031-01-10 11:00Z');
INSERT INTO public.rj_document (numero_processo, url, tipo, source, found_on, last_seen_at) VALUES
    ('90000001120318260100', 'https://down.example/1.pdf', 'outros', 'aj_site:down.example', 'https://down.example/1', '2031-01-02 11:00Z');

DO $$
DECLARE r public.rj_source_observation%ROWTYPE;
BEGIN
    SELECT * INTO STRICT r FROM public.rj_source_observation WHERE source = 'aj_site:down.example';
    ASSERT r.last_status = 'error' AND r.last_message = 'too long', 'last receipt';
    ASSERT r.last_ok_at = '2031-01-02 11:01Z', 'a skipped row must not move the last good read';
    ASSERT r.failing_since = '2031-01-03 11:01Z', 'failing since the first row after the last ok';
    ASSERT r.n_cases = 2 AND r.n_cases_only_here = 1 AND r.n_documents = 1, 'held history';

    SELECT * INTO STRICT r FROM public.rj_source_observation WHERE source = 'aj_site:up.example';
    ASSERT r.last_status = 'ok' AND r.failing_since IS NULL, 'a recovered site is not failing';

    SELECT * INTO STRICT r FROM public.rj_source_observation WHERE source = 'aj_site:never.example';
    ASSERT r.last_ok_at IS NULL AND r.failing_since = '2031-01-10 11:01Z' AND r.n_cases = 0, 'never read';

    ASSERT NOT EXISTS (SELECT 1 FROM public.rj_source_observation WHERE source LIKE 'djen:%'), 'websites only';
    ASSERT NOT EXISTS (SELECT 1 FROM pg_roles x WHERE x.rolname IN ('anon', 'authenticated', 'silo_api')
                       AND has_table_privilege(x.rolname, 'public.rj_source_observation', 'SELECT')), 'no client grant';
END
$$;

ROLLBACK;

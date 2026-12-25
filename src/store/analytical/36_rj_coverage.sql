-- =============================================================================
-- 36_rj_coverage.sql
-- RJ coverage metric (#846, epic #841): of the cases each source discovered,
-- how many have at least one document link, per tribunal and per source.
--
--   public.rj_coverage            internal view, one row per (tribunal, source).
--   public.rj_source_observation  internal view, one row per collected source (#1404).
--
-- The tribunal is read from the CNJ number itself (Res. CNJ 65/2008:
-- NNNNNNN-DD.AAAA.J.TR.OOOO; J = 8 is the state courts, TR the state), so a
-- case from any source lands on the same tribunal. A number from another
-- branch of justice (J <> 8) is reported under its J.TR code, never guessed.
--
-- n_with_documents counts any document of the same process, from any source;
-- n_with_aj_documents counts only links read from an administrador judicial
-- website (source aj_site:*), which is what #847 needs to judge the free route
-- (reject it if coverage stays under about 40 % after all AJ adapters run).
--
-- No client grant: rj_case / rj_document are landing tables.
-- =============================================================================

BEGIN;
SET statement_timeout = '30s';

DO $guard$
BEGIN
    IF to_regclass('public.rj_document') IS NULL OR to_regclass('public.rj_case') IS NULL THEN
        RAISE EXCEPTION '36_rj_coverage.sql reads rj_case and rj_document; apply migration 75 first';
    END IF;
END
$guard$;

CREATE OR REPLACE VIEW public.rj_coverage AS
WITH tr(code, sigla) AS (
    VALUES ('801','TJAC'),('802','TJAL'),('803','TJAP'),('804','TJAM'),('805','TJBA'),('806','TJCE'),
           ('807','TJDFT'),('808','TJES'),('809','TJGO'),('810','TJMA'),('811','TJMT'),('812','TJMS'),
           ('813','TJMG'),('814','TJPA'),('815','TJPB'),('816','TJPR'),('817','TJPE'),('818','TJPI'),
           ('819','TJRJ'),('820','TJRN'),('821','TJRS'),('822','TJRO'),('823','TJRR'),('824','TJSC'),
           ('825','TJSE'),('826','TJSP'),('827','TJTO')
),
cases AS (
    SELECT c.numero_processo,
           CASE WHEN c.source LIKE 'aj_site:%' THEN 'aj_site' ELSE c.source END AS source,
           substr(c.numero_processo, 14, 3) AS jtr
    FROM public.rj_case c
),
docs AS (
    SELECT d.numero_processo,
           bool_or(true) AS any_doc,
           bool_or(d.source LIKE 'aj_site:%') AS aj_doc
    FROM public.rj_document d
    GROUP BY d.numero_processo
)
SELECT COALESCE(tr.sigla, 'J.TR ' || substr(k.jtr, 1, 1) || '.' || substr(k.jtr, 2, 2)) AS tribunal,
       k.source,
       count(DISTINCT k.numero_processo)                                        AS n_cases,
       count(DISTINCT k.numero_processo) FILTER (WHERE d.any_doc)               AS n_with_documents,
       count(DISTINCT k.numero_processo) FILTER (WHERE d.aj_doc)                AS n_with_aj_documents,
       round(100.0 * count(DISTINCT k.numero_processo) FILTER (WHERE d.aj_doc)
             / NULLIF(count(DISTINCT k.numero_processo), 0), 1)                 AS pct_with_aj_documents
FROM (SELECT DISTINCT numero_processo, source, jtr FROM cases) k
LEFT JOIN tr ON tr.code = k.jtr
LEFT JOIN docs d ON d.numero_processo = k.numero_processo
GROUP BY 1, 2;

REVOKE ALL ON public.rj_coverage FROM PUBLIC;

COMMENT ON VIEW public.rj_coverage IS
    'Internal (no client grant): RJ coverage per (tribunal read from the CNJ number, source family). n_with_aj_documents = cases with at least one link read from an administrador judicial website; #847 judges the free route on pct_with_aj_documents (#846).';

-- When each source was last read, since when it fails, and what is held from it.
-- Facts only: src/pipeline/rj_lifecycle.py names the state, for any date.
-- failing_since is the first row that did not end ok after the last ok row.
-- n_cases_only_here counts cases no other source lists: what an outage hides.
-- http_status is not shown: it is one undated check, not today's availability.
CREATE OR REPLACE VIEW public.rj_source_observation AS
WITH receipts AS (
    SELECT l.doc_type AS source, l.finished_at, l.status, l.error_msg,
           max(l.finished_at) FILTER (WHERE l.status = 'ok') OVER (PARTITION BY l.doc_type) AS last_ok_at
    FROM public.cvm_ingest_log l
    WHERE l.entity = 'rj' AND l.doc_type LIKE 'aj_site:%' AND l.finished_at IS NOT NULL
),
runs AS (
    SELECT r.source,
           max(r.last_ok_at)                                                 AS last_ok_at,
           max(r.finished_at)                                                AS last_attempt_at,
           (array_agg(r.status ORDER BY r.finished_at DESC))[1]              AS last_status,
           (array_agg(r.error_msg ORDER BY r.finished_at DESC))[1]           AS last_message,
           min(r.finished_at) FILTER (WHERE r.last_ok_at IS NULL
                                         OR r.finished_at > r.last_ok_at)    AS failing_since
    FROM receipts r
    GROUP BY r.source
),
cases AS (
    SELECT c.source, count(*) AS n_cases,
           count(*) FILTER (WHERE NOT EXISTS (
               SELECT 1 FROM public.rj_case o
               WHERE o.numero_processo = c.numero_processo AND o.source <> c.source)) AS n_cases_only_here,
           max(c.last_seen_at) AS cases_last_seen_at
    FROM public.rj_case c
    GROUP BY c.source
),
docs AS (
    SELECT d.source, count(*) AS n_documents, max(d.first_seen_at) AS newest_document_first_seen_at
    FROM public.rj_document d
    GROUP BY d.source
)
SELECT runs.source, runs.last_attempt_at, runs.last_status, runs.last_ok_at, runs.failing_since,
       runs.last_message,
       COALESCE(cases.n_cases, 0)           AS n_cases,
       COALESCE(cases.n_cases_only_here, 0) AS n_cases_only_here,
       COALESCE(docs.n_documents, 0)        AS n_documents,
       cases.cases_last_seen_at,
       docs.newest_document_first_seen_at
FROM runs
LEFT JOIN cases ON cases.source = runs.source
LEFT JOIN docs  ON docs.source = runs.source;

REVOKE ALL ON public.rj_source_observation FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.rj_source_observation FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMENT ON VIEW public.rj_source_observation IS
    'Internal (no client grant): one row per administrador judicial website. When it was last read, since when it fails, and the cases and links held from it. Facts from cvm_ingest_log and the landing tables; the state name comes from src/pipeline/rj_lifecycle.py (#1404).';

COMMIT;

-- #1537. One statement, one snapshot of the visible state. Aggregate output only.
-- Never backdate the current name, URL or status by filtering on first_seen_at.
-- The three digests fingerprint the inspected fields, not a recoverable export.
WITH case_rows AS MATERIALIZED (
    -- At most 64 indexed ranges, even if upserts left large gaps in the IDs.
    -- A single page hitting the sentinel is also a refusal of the entire read.
    SELECT c.id, c.numero_processo, c.source,
           CASE WHEN c.source = 'djen' THEN 'djen:' || nullif(c.tribunal, '')
                WHEN starts_with(c.source, 'aj_site:') THEN c.source END AS receipt_key,
           coalesce(c.devedor_nome ~ '[^[:space:]]', false) AS named,
           c.devedor_cnpj IS NOT NULL AS direct_id,
           sha256(convert_to(jsonb_build_array(
               c.id, c.numero_processo, c.source, c.tribunal, c.vara, c.classe, c.devedor_nome,
               c.devedor_cnpj, c.aj_name, c.aj_case_url, extract(epoch FROM c.first_seen_at),
               extract(epoch FROM c.last_seen_at)
           )::text, 'UTF8')) AS fingerprint
    FROM (SELECT min(id) AS lo, max(id) AS hi FROM public.rj_case) span
    CROSS JOIN LATERAL (SELECT (span.hi - span.lo) / 64 + 1 AS width) stride
    CROSS JOIN LATERAL generate_series(span.lo, span.hi, stride.width) AS page(lo)
    CROSS JOIN LATERAL (
        SELECT id, numero_processo, source, tribunal, vara, classe, devedor_nome, devedor_cnpj,
               aj_name, aj_case_url, first_seen_at, last_seen_at
        FROM public.rj_case WHERE id >= page.lo AND id < page.lo + stride.width
        ORDER BY id LIMIT 20001
    ) c
    LIMIT 20001
), links AS MATERIALIZED (
    SELECT d.id, d.numero_processo, d.source, d.http_status, d.data_publicacao,
           sha256(convert_to(jsonb_build_array(
               d.id, d.numero_processo, d.source, d.url, d.tipo, d.titulo, d.found_on,
               d.data_publicacao, d.http_status, extract(epoch FROM d.first_seen_at),
               extract(epoch FROM d.last_seen_at)
           )::text, 'UTF8')) AS fingerprint
    FROM (SELECT min(id) AS lo, max(id) AS hi FROM public.rj_document) span
    CROSS JOIN LATERAL (SELECT (span.hi - span.lo) / 64 + 1 AS width) stride
    CROSS JOIN LATERAL generate_series(span.lo, span.hi, stride.width) AS page(lo)
    CROSS JOIN LATERAL (
        SELECT id, numero_processo, source, url, tipo, titulo, found_on, data_publicacao,
               http_status, first_seen_at, last_seen_at
        FROM public.rj_document WHERE id >= page.lo AND id < page.lo + stride.width
        ORDER BY id LIMIT 100001
    ) d
    LIMIT 100001
), receipts AS MATERIALIZED (
    -- A finish can insert a missing start row. Keep the recorded outcome
    -- separate from whether the two clocks form a usable interval.
    SELECT id, doc_type, started_at, finished_at, status,
           status = 'ok' AND finished_at IS NOT NULL AS completed_ok,
           sha256(convert_to(jsonb_build_array(
               id, run_id, doc_type, period_year, period_month, status, rows_upserted, rows_deleted,
               extract(epoch FROM started_at), extract(epoch FROM finished_at), git_sha, parser_version
           )::text, 'UTF8')) AS fingerprint
    FROM public.cvm_ingest_log WHERE entity = 'rj'
    ORDER BY doc_type, period_year DESC, period_month DESC
    LIMIT 50001
), case_stats AS (
    -- Digest inputs are ordered concatenations of fixed-width row hashes.
    SELECT count(*) AS case_rows,
           encode(sha256(string_agg(fingerprint, ''::bytea ORDER BY id)), 'hex') AS cases_sha256
    FROM case_rows
), link_stats AS (
    SELECT count(*) AS links,
           count(*) FILTER (WHERE data_publicacao IS NULL) AS links_without_publication_date,
           count(*) FILTER (WHERE http_status IS NULL) AS links_without_status,
           count(*) FILTER (WHERE data_publicacao IS NOT NULL AND http_status BETWEEN 200 AND 299) AS dated_2xx_links,
           encode(sha256(string_agg(fingerprint, ''::bytea ORDER BY id)), 'hex') AS links_sha256
    FROM links
), receipt_stats AS (
    SELECT count(*) AS receipts,
           count(*) FILTER (WHERE completed_ok AND
               (finished_at < started_at OR finished_at > statement_timestamp())) AS ok_clock_anomalies,
           encode(sha256(string_agg(fingerprint, ''::bytea ORDER BY id)), 'hex') AS receipts_sha256
    FROM receipts
), bounds AS MATERIALIZED (
    -- Stop before the joins and ordered digests on a refusal. Check visibility
    -- first so an RLS-filtered empty result cannot be mistaken for no cases.
    SELECT CASE
        WHEN row_security_active('public.rj_case') OR row_security_active('public.rj_document')
          OR row_security_active('public.cvm_ingest_log') THEN 'restricted_visibility'
        WHEN NOT EXISTS (SELECT FROM case_rows LIMIT 1) THEN 'empty_frame'
        WHEN EXISTS (SELECT FROM case_rows LIMIT 1 OFFSET 20000) THEN 'case_limit'
        WHEN EXISTS (SELECT FROM links LIMIT 1 OFFSET 100000) THEN 'link_limit'
        WHEN EXISTS (SELECT FROM receipts LIMIT 1 OFFSET 50000) THEN 'receipt_limit'
        ELSE 'inventory_only'
    END AS status
), last_receipt AS (
    -- Source-level context only. Never assign a resolver run to a specific case.
    SELECT DISTINCT ON (doc_type) doc_type, status, completed_ok AS latest_ok,
           max(finished_at) FILTER (WHERE completed_ok) OVER (PARTITION BY doc_type) AS last_ok
    FROM receipts ORDER BY doc_type, started_at DESC, id DESC
), checked_cases AS (
    SELECT c.*, r.status AS latest_status, r.last_ok, coalesce(r.latest_ok, false) AS latest_ok
    FROM case_rows c LEFT JOIN last_receipt r ON c.receipt_key = r.doc_type
), by_source AS (
    SELECT numero_processo, source, count(*) AS n_links,
           bool_or(data_publicacao IS NOT NULL AND http_status BETWEEN 200 AND 299) AS dated_2xx,
           bool_or(coalesce(http_status BETWEEN 200 AND 299, false)) AS reached
    FROM links GROUP BY numero_processo, source
), frame AS (
    -- Collapse by source before combining signals. Preserve both kinds of orphan.
    SELECT numero_processo, bool_or(c.id IS NOT NULL) AS in_frame,
           coalesce(bool_or(c.named), false) AS named, bool_or(c.direct_id) AS direct_id,
           count(d.source) > 0 AS linked, coalesce(bool_or(d.reached), false) AS reached,
           bool_or(d.dated_2xx) AS dated_2xx,
           coalesce(bool_or(c.named AND d.reached), false) AS same_source,
           coalesce(bool_or(c.named AND d.reached AND c.latest_ok), false) AS same_latest_ok,
           bool_or(c.named AND d.reached AND c.latest_status = 'skipped' AND c.last_ok IS NOT NULL)
               AS same_skipped_with_success,
           coalesce(bool_or(c.named AND c.latest_status IS NOT NULL), false) AS named_with_receipt,
           coalesce(bool_or(c.named AND c.last_ok IS NOT NULL), false) AS named_with_success,
           sum(d.n_links) FILTER (WHERE c.id IS NULL) AS unmatched_links
    FROM checked_cases c FULL JOIN by_source d USING (numero_processo, source)
    GROUP BY numero_processo
)
SELECT status,
       CASE WHEN status = 'inventory_only' THEN (
           SELECT jsonb_build_object(
               'observed_brt', to_char(statement_timestamp() AT TIME ZONE 'America/Sao_Paulo',
                                      'YYYY-MM-DD"T"HH24:MI:SS.US"-03:00"'),
               'cases', count(*) FILTER (WHERE in_frame),
               'direct_id_cases', count(*) FILTER (WHERE in_frame AND direct_id),
               'dated_2xx_cases', count(*) FILTER (WHERE in_frame AND dated_2xx),
               'links_without_case', coalesce(sum(unmatched_links) FILTER (WHERE NOT in_frame), 0),
               'links_without_case_source', coalesce(sum(unmatched_links), 0),
               'same_source_name_2xx', count(*) FILTER (WHERE same_source),
               'same_source_latest_ok', count(*) FILTER (WHERE same_latest_ok),
               'same_source_skipped_prior_ok', count(*) FILTER
                   (WHERE same_skipped_with_success AND NOT same_latest_ok),
               'cross_source_only_name_2xx', count(*) FILTER (WHERE named AND reached AND NOT same_source),
               'cross_source_no_name_receipt', count(*) FILTER
                   (WHERE named AND reached AND NOT same_source AND NOT named_with_receipt),
               'cross_source_no_name_success', count(*) FILTER
                   (WHERE named AND reached AND NOT same_source AND NOT named_with_success),
               'strata', jsonb_build_object(
                   'named_2xx', count(*) FILTER (WHERE named AND reached),
                   'unnamed_2xx', count(*) FILTER (WHERE in_frame AND NOT named AND reached),
                   'named_link_no_2xx', count(*) FILTER (WHERE named AND linked AND NOT reached),
                   'unnamed_link_no_2xx', count(*) FILTER (WHERE in_frame AND NOT named AND linked AND NOT reached),
                   'named_no_link', count(*) FILTER (WHERE named AND NOT linked),
                   'unnamed_no_link', count(*) FILTER (WHERE in_frame AND NOT named AND NOT linked)
               ),
               'case_receipts', (SELECT jsonb_build_object(
                   'missing', count(*) FILTER (WHERE latest_status IS NULL),
                   'missing_site', count(*) FILTER
                       (WHERE starts_with(source, 'aj_site:') AND latest_status IS NULL),
                   'no_completed_success', count(*) FILTER (WHERE last_ok IS NULL),
                   'latest_skipped', count(*) FILTER (WHERE latest_status = 'skipped'),
                   'latest_not_ok_or_missing', count(*) FILTER (WHERE NOT latest_ok)
               ) FROM checked_cases)
           ) FROM frame
       ) || (
           SELECT jsonb_build_object(
               'case_rows', c.case_rows, 'links', l.links, 'receipts', r.receipts,
               'links_without_publication_date', l.links_without_publication_date,
               'links_without_status', l.links_without_status,
               'dated_2xx_links', l.dated_2xx_links, 'ok_clock_anomalies', r.ok_clock_anomalies,
               'digests', jsonb_build_object('cases_sha256', c.cases_sha256,
                   'links_sha256', l.links_sha256, 'receipts_sha256', r.receipts_sha256)
           ) FROM case_stats c CROSS JOIN link_stats l CROSS JOIN receipt_stats r
       ) END AS inventory
FROM bounds;

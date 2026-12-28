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
    SELECT id, doc_type, started_at, finished_at, status,
           status = 'ok' AND finished_at BETWEEN started_at AND statement_timestamp() AS completed_ok,
           sha256(convert_to(jsonb_build_array(
               id, run_id, doc_type, period_year, period_month, status, rows_upserted, rows_deleted,
               extract(epoch FROM started_at), extract(epoch FROM finished_at), git_sha, parser_version
           )::text, 'UTF8')) AS fingerprint
    FROM public.cvm_ingest_log WHERE entity = 'rj'
    ORDER BY doc_type, period_year DESC, period_month DESC
    LIMIT 50001
), bounds AS (
    -- One extra row is a refusal, never a partial denominator or partial digest.
    SELECT CASE
        WHEN row_security_active('public.rj_case') OR row_security_active('public.rj_document')
          OR row_security_active('public.cvm_ingest_log') THEN 'restricted_visibility'
        WHEN (SELECT count(*) FROM case_rows) > 20000 THEN 'case_limit'
        WHEN (SELECT count(*) FROM links) > 100000 THEN 'link_limit'
        WHEN (SELECT count(*) FROM receipts) > 50000 THEN 'receipt_limit'
        WHEN NOT EXISTS (SELECT FROM case_rows) THEN 'empty_frame'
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
           bool_or(coalesce(http_status BETWEEN 200 AND 299, false)) AS reached
    FROM links GROUP BY numero_processo, source
), frame AS (
    -- Collapse by source before combining signals. Preserve both kinds of orphan.
    SELECT numero_processo, bool_or(c.id IS NOT NULL) AS in_frame,
           coalesce(bool_or(c.named), false) AS named, bool_or(c.direct_id) AS direct_id,
           count(d.source) > 0 AS linked, coalesce(bool_or(d.reached), false) AS reached,
           coalesce(bool_or(c.named AND d.reached), false) AS same_source,
           coalesce(bool_or(c.named AND d.reached AND c.latest_ok), false) AS same_latest_ok,
           coalesce(bool_or(c.named AND c.last_ok IS NOT NULL), false) AS named_with_success,
           sum(d.n_links) FILTER (WHERE c.id IS NULL) AS unmatched_links
    FROM checked_cases c FULL JOIN by_source d USING (numero_processo, source)
    GROUP BY numero_processo
), signatures AS (
    -- Each SHA-256 input is a concatenation of ordered, fixed-width row hashes.
    SELECT (SELECT encode(sha256(string_agg(fingerprint, ''::bytea ORDER BY id)), 'hex')
            FROM case_rows) AS cases_sha256,
           (SELECT encode(sha256(string_agg(fingerprint, ''::bytea ORDER BY id)), 'hex')
            FROM links) AS links_sha256,
           (SELECT encode(sha256(string_agg(fingerprint, ''::bytea ORDER BY id)), 'hex')
            FROM receipts) AS receipts_sha256
)
SELECT status,
       CASE WHEN status = 'inventory_only' THEN (
           SELECT jsonb_build_object(
               'observed_brt', to_char(statement_timestamp() AT TIME ZONE 'America/Sao_Paulo',
                                      'YYYY-MM-DD"T"HH24:MI:SS.US"-03:00"'),
               'case_rows', (SELECT count(*) FROM case_rows),
               'cases', count(*) FILTER (WHERE in_frame),
               'direct_id_cases', count(*) FILTER (WHERE in_frame AND direct_id),
               'links', (SELECT count(*) FROM links),
               'links_without_publication_date', (SELECT count(*) FROM links WHERE data_publicacao IS NULL),
               'links_without_status', (SELECT count(*) FROM links WHERE http_status IS NULL),
               'links_without_case', coalesce(sum(unmatched_links) FILTER (WHERE NOT in_frame), 0),
               'links_without_case_source', coalesce(sum(unmatched_links), 0),
               'same_source_name_2xx', count(*) FILTER (WHERE same_source),
               'same_source_latest_ok', count(*) FILTER (WHERE same_latest_ok),
               'cross_source_only_name_2xx', count(*) FILTER (WHERE named AND reached AND NOT same_source),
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
               'receipts', (SELECT count(*) FROM receipts),
               'case_receipts', (SELECT jsonb_build_object(
                   'missing', count(*) FILTER (WHERE latest_status IS NULL),
                   'no_completed_success', count(*) FILTER (WHERE last_ok IS NULL),
                   'latest_skipped', count(*) FILTER (WHERE latest_status = 'skipped'),
                   'latest_not_ok_or_missing', count(*) FILTER (WHERE NOT latest_ok)
               ) FROM checked_cases),
               'digests', (SELECT to_jsonb(s) FROM signatures s)
           ) FROM frame
       ) END AS inventory
FROM bounds;

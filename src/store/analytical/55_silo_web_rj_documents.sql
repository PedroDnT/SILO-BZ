-- Private read contract for SILO web. Keep the RJ landing tables private.
BEGIN;

CREATE SCHEMA IF NOT EXISTS silo_web;
REVOKE ALL ON SCHEMA silo_web FROM PUBLIC, anon, authenticated;
GRANT USAGE ON SCHEMA silo_web TO silo_api;

CREATE OR REPLACE FUNCTION silo_web.rj_case_documents(
    p_process text,
    p_type text DEFAULT NULL,
    p_before bigint DEFAULT NULL
)
RETURNS TABLE (
    cursor_id text,
    document_type text,
    document_url text,
    source text,
    source_url text,
    published_on date,
    first_seen_on date
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
    SELECT d.id::text, d.tipo, d.url, d.source, d.found_on, d.data_publicacao,
           (d.first_seen_at AT TIME ZONE 'America/Sao_Paulo')::date
    FROM public.rj_document AS d
    WHERE p_process ~ '^[0-9]{20}$'
      AND d.numero_processo = p_process
      AND (d.source = 'djen' OR d.source LIKE 'aj_site:%')
      AND (p_type IS NULL OR d.tipo = p_type)
      AND (p_before IS NULL OR d.id < p_before)
    ORDER BY d.id DESC
    LIMIT 51
$$;

REVOKE ALL ON FUNCTION silo_web.rj_case_documents(text, text, bigint) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION silo_web.rj_case_documents(text, text, bigint) TO silo_api;

COMMENT ON FUNCTION silo_web.rj_case_documents(text, text, bigint) IS
    'Web-only exact CNJ lookup, newest indexed rows first. Returns 50 rows plus one lookahead. Document links and provenance only.';

COMMIT;

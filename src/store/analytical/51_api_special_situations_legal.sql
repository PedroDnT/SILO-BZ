BEGIN;
SET statement_timeout = '30s';

CREATE OR REPLACE FUNCTION api.rj_cases(
    p_process TEXT DEFAULT NULL,
    p_from DATE DEFAULT NULL,
    p_to DATE DEFAULT NULL,
    p_limit INTEGER DEFAULT 15
)
RETURNS TABLE (
    process_number TEXT, tribunal TEXT, filed_class TEXT, publication_date DATE,
    document_type TEXT, source_url TEXT, document_url TEXT
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER SET search_path = ''
AS $fn$
#variable_conflict use_column
DECLARE
    v_process TEXT := translate(btrim(p_process), '.-', '');
    v_to DATE := coalesce(p_to, (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date);
    v_from DATE := coalesce(p_from, v_to - 89);
BEGIN
    IF p_process IS NOT NULL AND btrim(p_process) !~ '^([0-9]{20}|[0-9]{7}-[0-9]{2}[.][0-9]{4}[.][0-9][.][0-9]{2}[.][0-9]{4})$' THEN
        RAISE EXCEPTION 'rj_cases requires a full CNJ process number' USING ERRCODE = '22023';
    END IF;
    IF v_to - v_from NOT BETWEEN 0 AND 365 OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
        RAISE EXCEPTION 'rj_cases requires a window of at most 366 days and limit 1..1000' USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    SELECT c.numero_processo, c.tribunal, c.classe, d.data_publicacao, d.tipo, d.found_on, d.url
    FROM public.rj_case c
    JOIN public.rj_document d ON d.numero_processo = c.numero_processo AND d.source = c.source
    WHERE c.source = 'djen'
      AND (v_process IS NULL OR c.numero_processo = v_process)
      AND d.data_publicacao BETWEEN v_from AND v_to
      AND d.found_on ~ '^https://comunicaapi[.]pje[.]jus[.]br/api/v1/comunicacao/[A-Za-z0-9_-]+/certidao$'
    ORDER BY d.data_publicacao DESC, c.numero_processo, d.found_on, d.url
    LIMIT p_limit;
END;
$fn$;

REVOKE ALL ON FUNCTION api.rj_cases(TEXT, DATE, DATE, INTEGER) FROM PUBLIC;
REVOKE ALL ON FUNCTION api.rj_cases(TEXT, DATE, DATE, INTEGER) FROM anon, authenticated;
GRANT EXECUTE ON FUNCTION api.rj_cases(TEXT, DATE, DATE, INTEGER) TO anon, authenticated, silo_api;
GRANT EXECUTE ON FUNCTION api.rj_cases(TEXT, DATE, DATE, INTEGER) TO api_gateway;
COMMENT ON FUNCTION api.rj_cases(TEXT, DATE, DATE, INTEGER) IS
    'Archived official judicial notices with exact process number, filed class, publication date and certificate link. Default 90 days, up to 366 inclusive. The explicit limit selects the newest rows.';

CREATE OR REPLACE FUNCTION api.signal_legal_escalations(
    p_identifier TEXT,
    p_days_back INTEGER DEFAULT 90,
    p_limit INTEGER DEFAULT 15
)
RETURNS TABLE (
    process_number TEXT, tribunal TEXT, class_code INTEGER, filed_class TEXT,
    publication_date DATE, signal_type TEXT, matched_cnpj TEXT, matched_cnpj_root TEXT,
    linkage_type TEXT, source_url TEXT
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER SET search_path = ''
AS $fn$
#variable_conflict use_column
DECLARE
    v_id TEXT := translate(btrim(p_identifier), './-', '');
    v_to DATE := (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date;
BEGIN
    IF p_identifier IS NULL OR btrim(p_identifier) !~
        '^([0-9]{8}|[0-9]{14}|[0-9]{2}[.][0-9]{3}[.][0-9]{3}/[0-9]{4}-[0-9]{2}|[0-9]{20}|[0-9]{7}-[0-9]{2}[.][0-9]{4}[.][0-9][.][0-9]{2}[.][0-9]{4})$'
       OR p_days_back IS NULL OR p_days_back NOT BETWEEN 1 AND 90
       OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
        RAISE EXCEPTION 'signal_legal_escalations requires a full CNPJ, CNPJ root or CNJ number, days_back 1..90 and limit 1..1000'
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    WITH notices AS (
        SELECT n.numero_processo, n.tribunal, n.class_code, n.class_name,
               n.data_disponibilizacao,
               CASE
                   WHEN n.class_code IN (12134, 12084) THEN 'precautionary_relief_class'
                   WHEN n.class_code = 129 THEN 'judicial_recovery_class'
                   WHEN n.class_code = 128 THEN 'extrajudicial_recovery_class'
                   WHEN n.class_code = 108 THEN 'bankruptcy_class'
                   WHEN n.class_code IN (81, 1117) THEN 'collateral_enforcement_class'
                   WHEN n.class_code = 1116 THEN 'tax_enforcement_class'
                   WHEN n.class_code IN (159, 990, 12154) THEN 'extrajudicial_enforcement_class'
                   ELSE 'watchlisted_publication'
               END AS kind,
               CASE WHEN length(v_id) <> 20 THEN n.matched_cnpj END AS cnpj,
               CASE WHEN length(v_id) <> 20 THEN n.matched_cnpj_root END AS cnpj_root,
               CASE WHEN length(v_id) = 20 THEN 'exact_process_number' ELSE 'cnpj_mention' END AS link,
               n.source_url
        FROM public.legal_djen_notice n
        WHERE n.data_disponibilizacao BETWEEN v_to - p_days_back + 1 AND v_to
          AND ((length(v_id) = 20 AND n.numero_processo = v_id)
            OR (length(v_id) = 14 AND n.matched_cnpj = v_id)
            OR (length(v_id) = 8 AND n.matched_cnpj_root = v_id))
    ), events AS (
        SELECT DISTINCT n.* FROM notices n
        UNION ALL
        SELECT a.process_number, a.tribunal, NULL::INTEGER, a.filed_class,
               a.publication_date, 'archived_recovery_publication',
               NULL::TEXT, NULL::TEXT, 'exact_process_number', a.source_url
        FROM api.rj_cases(CASE WHEN length(v_id) = 20 THEN v_id END, v_to - p_days_back + 1, v_to, p_limit) a
        WHERE length(v_id) = 20 AND NOT EXISTS (SELECT 1 FROM notices n WHERE n.source_url = a.source_url)
    )
    SELECT e.* FROM events e
    ORDER BY e.data_disponibilizacao DESC, e.numero_processo, e.source_url, e.cnpj
    LIMIT p_limit;
END;
$fn$;

REVOKE ALL ON FUNCTION api.signal_legal_escalations(TEXT, INTEGER, INTEGER) FROM PUBLIC;
REVOKE ALL ON FUNCTION api.signal_legal_escalations(TEXT, INTEGER, INTEGER) FROM anon, authenticated;
GRANT EXECUTE ON FUNCTION api.signal_legal_escalations(TEXT, INTEGER, INTEGER) TO silo_api;
COMMENT ON FUNCTION api.signal_legal_escalations(TEXT, INTEGER, INTEGER) IS
    'Judicial notice by exact process number or observed corporate identifier mention. A mention establishes no party role. A class label records the filed classification; precautionary relief alone does not establish a recovery stay.';

COMMIT;

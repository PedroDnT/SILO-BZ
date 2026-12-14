-- Read the two independent public-source scopes for a verified identifier.
BEGIN;

CREATE OR REPLACE FUNCTION api.signal_legal_fiscal_pulse(
    p_identifier TEXT,
    p_days_back INTEGER DEFAULT 90,
    p_limit INTEGER DEFAULT 15
)
RETURNS TABLE (
    identifier TEXT,
    legal_status TEXT,
    fiscal_status TEXT,
    legal_events JSONB,
    fiscal_signals JSONB
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE
    normalized TEXT := translate(btrim(p_identifier), './-', '');
    root TEXT;
    legal_rows JSONB;
    fiscal_rows JSONB := '[]'::jsonb;
    fiscal_state TEXT;
BEGIN
    SELECT coalesce(jsonb_agg(to_jsonb(e) ORDER BY e.publication_date DESC, e.process_number,
                                                  e.source_url, e.matched_cnpj), '[]'::jsonb)
    INTO legal_rows
    FROM api.signal_legal_escalations(p_identifier, p_days_back, p_limit) e;

    IF length(normalized) = 20 THEN
        fiscal_state := 'verified_defendant_identity_unavailable';
    ELSE
        root := left(normalized, 8);
        SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY f.reference_month DESC, f.signal), '[]'::jsonb)
        INTO fiscal_rows
        FROM api.signal_pgfn_velocity(root, 5000000, p_limit) f;

        IF jsonb_array_length(fiscal_rows) > 0 THEN
            fiscal_state := 'observations_available';
        ELSIF EXISTS (SELECT 1 FROM public.pgfn_group_arrears a WHERE a.cnpj_root = root AND a.is_complete) THEN
            fiscal_state := 'no_trigger_in_retained_scope';
        ELSE
            fiscal_state := 'root_absent_from_retained_scope';
        END IF;
    END IF;

    RETURN QUERY
    SELECT normalized,
           CASE WHEN jsonb_array_length(legal_rows) > 0 THEN 'observations_available'
                ELSE 'no_matching_notice_in_retained_scope' END,
           fiscal_state, legal_rows, fiscal_rows;
END;
$fn$;

REVOKE ALL ON FUNCTION api.signal_legal_fiscal_pulse(TEXT, INTEGER, INTEGER) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.signal_legal_fiscal_pulse(TEXT, INTEGER, INTEGER) TO anon, authenticated, silo_api;
GRANT EXECUTE ON FUNCTION api.signal_legal_fiscal_pulse(TEXT, INTEGER, INTEGER) TO api_gateway;
COMMENT ON FUNCTION api.signal_legal_fiscal_pulse(TEXT, INTEGER, INTEGER) IS
    'Official notice observations by exact CNJ or corporate identifier and scoped fiscal velocity by CNPJ root. A corporate mention establishes no party role or solvency. Fiscal data is unavailable for a case number without verified defendant identity. The limit applies to each evidence list.';

COMMIT;

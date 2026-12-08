-- Scoped PGFN root signals. All comparisons require complete official releases.
BEGIN;

CREATE OR REPLACE FUNCTION api.signal_pgfn_velocity(
    p_cnpj_root TEXT DEFAULT NULL,
    p_min_irregular_brl NUMERIC DEFAULT 5000000,
    p_limit INTEGER DEFAULT 15
)
RETURNS TABLE (
    cnpj_root TEXT,
    signal TEXT,
    reference_month DATE,
    prior_reference_month DATE,
    amount_brl NUMERIC,
    prior_amount_brl NUMERIC,
    growth_pct NUMERIC,
    source_evidence JSONB
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
    IF p_cnpj_root IS NOT NULL AND p_cnpj_root !~ '^[0-9]{8}$' THEN
        RAISE EXCEPTION 'p_cnpj_root requires an eight-digit CNPJ root' USING ERRCODE = '22023';
    END IF;
    IF p_min_irregular_brl IS NULL
       OR p_min_irregular_brl < 0
       OR p_min_irregular_brl IN ('NaN'::numeric, 'Infinity'::numeric) THEN
        RAISE EXCEPTION 'p_min_irregular_brl requires a finite nonnegative BRL value' USING ERRCODE = '22023';
    END IF;
    IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN
        RAISE EXCEPTION 'p_limit must be between 1 and 1000' USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    WITH release_scope AS MATERIALIZED (
        -- A reissued ZIP supersedes the previous bytes for the same release
        -- across all roots. A root needs to be included in that edition.
        SELECT DISTINCT ON (a.system, a.release_year, a.release_quarter)
               a.system, a.release_year, a.release_quarter, a.archive_sha256,
               a.release_year * 4 + a.release_quarter AS quarter_no
        FROM public.pgfn_archive_editions a
        ORDER BY a.system, a.release_year, a.release_quarter, a.captured_at DESC, a.archive_sha256 DESC
    ), scoped AS MATERIALIZED (
        SELECT a.cnpj_root, a.system, r.quarter_no, a.reference_month, a.amount_brl, a.inscription_count,
               a.raw, jsonb_build_object(
                   'system', a.system, 'reference_month', a.reference_month, 'source_url', a.source_url,
                   'archive_sha256', a.archive_sha256, 'inscription_count', a.inscription_count, 'amount_brl', a.amount_brl
               ) AS evidence
        FROM release_scope r
        JOIN public.pgfn_group_arrears a
          ON (a.system, a.release_year, a.release_quarter, a.archive_sha256) =
             (r.system, r.release_year, r.release_quarter, r.archive_sha256)
        WHERE a.is_complete AND (p_cnpj_root IS NULL OR a.cnpj_root = p_cnpj_root)
    ), latest_fgts AS (
        SELECT max(s.quarter_no) AS quarter_no FROM release_scope s WHERE s.system = 'fgts'
    ), fgts AS (
        SELECT cur.cnpj_root, 'fgts_first_observed'::text AS signal, cur.reference_month,
               prev.reference_month AS prior_reference_month,
               cur.amount_brl, prev.amount_brl AS prior_amount_brl,
               NULL::numeric AS growth_pct,
               jsonb_build_object(
                   'scope', 'cnpj_root', 'debtor_role', 'principal',
                   'coverage_begin', history.start_month,
                   'current', cur.evidence, 'prior', prev.evidence,
                   'inscriptions', (
                       SELECT jsonb_agg(jsonb_build_object(
                           'inscription', item.value->>'inscription',
                           'cnpj', item.value->>'cnpj',
                           'inscribed_at', item.value->>'inscribed_at',
                           'member', item.value->>'member'
                       ) ORDER BY item.ordinal)
                       FROM jsonb_array_elements(cur.raw->'inscriptions') WITH ORDINALITY AS item(value, ordinal)
                       WHERE item.ordinal <= 15
                   )
               ) AS source_evidence
        FROM latest_fgts latest
        JOIN scoped cur ON cur.system = 'fgts' AND cur.quarter_no = latest.quarter_no
        JOIN scoped prev
          ON prev.system = 'fgts' AND prev.cnpj_root = cur.cnpj_root AND prev.quarter_no = cur.quarter_no - 1
        CROSS JOIN LATERAL (
            SELECT min(s.reference_month) AS start_month
            FROM scoped s
            WHERE s.system = 'fgts' AND s.cnpj_root = cur.cnpj_root
            HAVING count(*) = cur.quarter_no - min(s.quarter_no) + 1
               AND bool_and(s.quarter_no = cur.quarter_no OR s.inscription_count = 0)
        ) history
        WHERE cur.inscription_count > 0
    ), latest_federal AS (
        SELECT s.quarter_no
        FROM release_scope s
        WHERE s.system IN ('sida', 'divida')
        GROUP BY s.quarter_no
        HAVING count(*) = 2
        ORDER BY s.quarter_no DESC
        LIMIT 1
    ), federal_period AS (
        SELECT s.cnpj_root, s.quarter_no, max(s.reference_month) AS reference_month, sum(s.amount_brl) AS amount_brl,
               jsonb_agg(s.evidence ORDER BY s.system) AS sources
        FROM scoped s
        JOIN latest_federal l ON s.quarter_no BETWEEN l.quarter_no - 1 AND l.quarter_no
        WHERE s.system IN ('sida', 'divida')
        GROUP BY s.cnpj_root, s.quarter_no
        HAVING count(*) = 2 AND count(DISTINCT s.reference_month) = 1
    ), federal AS (
        SELECT cur.cnpj_root, 'federal_qoq_growth'::text AS signal, cur.reference_month,
               prev.reference_month AS prior_reference_month, cur.amount_brl, prev.amount_brl AS prior_amount_brl,
               (cur.amount_brl - prev.amount_brl) * 100 / prev.amount_brl AS growth_pct,
               jsonb_build_object(
                   'scope', 'cnpj_root', 'debtor_role', 'principal',
                   'current', cur.sources, 'prior', prev.sources
               ) AS source_evidence
        FROM latest_federal l
        JOIN federal_period cur ON cur.quarter_no = l.quarter_no
        JOIN federal_period prev ON prev.quarter_no = cur.quarter_no - 1 AND prev.cnpj_root = cur.cnpj_root
        WHERE prev.amount_brl > 0
          AND cur.amount_brl > p_min_irregular_brl
          AND cur.amount_brl > prev.amount_brl * 1.25
    ), combined AS (
        SELECT * FROM fgts
        UNION ALL
        SELECT * FROM federal
    )
    SELECT g.cnpj_root, g.signal, g.reference_month, g.prior_reference_month,
           g.amount_brl, g.prior_amount_brl, g.growth_pct, g.source_evidence
    FROM combined g
    ORDER BY g.reference_month DESC, g.amount_brl DESC, g.cnpj_root, g.signal
    LIMIT p_limit;
END
$fn$;

REVOKE ALL ON FUNCTION api.signal_pgfn_velocity(TEXT, NUMERIC, INTEGER) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION api.signal_pgfn_velocity(TEXT, NUMERIC, INTEGER) TO silo_api;
COMMENT ON FUNCTION api.signal_pgfn_velocity(TEXT, NUMERIC, INTEGER) IS
    'Observed irregular principal PGFN debt per exact CNPJ root. FGTS first-observed returns roots without irregular FGTS in earlier complete retained releases. Federal change compares both debt systems over adjacent complete quarters above the configured BRL floor.';

COMMIT;

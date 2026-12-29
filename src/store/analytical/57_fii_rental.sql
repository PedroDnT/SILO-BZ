-- =============================================================================
-- 57_fii_rental.sql: tenant sectors and contract descriptions of FIIs (#1525)
--
-- Internal readers over cvm_fii_locacao_* (migration 123). Not part of schema
-- api and no client grant: nothing is loaded in production (#1527).
--
--   * The two members are always reduced to the filing BEFORE they meet, so
--     tenant lines never multiply contract lines.
--   * Percentages are fractions as filed. The source dictionary does not
--     describe them, so a filing whose fund-revenue shares do not hold together
--     gets a status and no concentration. Nothing is rescaled to 100%.
--   * A property is linked only when its filed name occurs exactly once in the
--     register (cvm_fii_imovel) of the same fund, date and version. Everything
--     else keeps a reason. A content hash is never used as an identity.
--   * p_as_of selects the last filing state observed by that time. The register
--     keeps no observation history, so with a cutoff no property is linked.
--   * A link is unresolved when there is no register to compare with: a cutoff,
--     or no register rows for that version. The summary then returns NULL link
--     counts and share. Zero always means that the comparison found nothing.
-- =============================================================================

BEGIN;

-- Template text the filer left in place, or an explicit "nothing to report".
CREATE OR REPLACE FUNCTION public.fii_rental_is_blank(p_text TEXT)
RETURNS BOOLEAN LANGUAGE sql IMMUTABLE SET search_path = '' AS $fn$
    SELECT coalesce(lower(btrim(p_text)), '') ~ ('^(setor ?([0-9]+|n)|[-.* ]*|0|nada|nda|n[/.]?[ad]\.?'
        || '|n[aã]o (se aplica|aplic[aá]vel|h[aá]|possui|informado)'
        || '|(sem|n[aã]o h[aá]|n[aã]o possui) informaç([aã]o|[oõ]es)( apresentadas?)?'
        || '|informação não apresentada)\.?$')
$fn$;

CREATE OR REPLACE FUNCTION public.fii_rental_filings(
    p_cnpj TEXT, p_from DATE DEFAULT NULL, p_to DATE DEFAULT NULL, p_as_of TIMESTAMPTZ DEFAULT NULL
)
RETURNS TABLE (filing_id BIGINT, reference_date DATE, version INTEGER, first_observed_at TIMESTAMPTZ,
               tenant_rows INTEGER, contract_rows INTEGER)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    SELECT DISTINCT ON (f.data_referencia)
           f.id, f.data_referencia, f.versao, r.first_observed_at, f.tenant_rows, f.contract_rows
    FROM public.cvm_fii_locacao_filing f
    JOIN public.cvm_fii_locacao_release r ON r.id = f.release_id
    WHERE f.cnpj = p_cnpj
      AND (p_from IS NULL OR f.data_referencia >= p_from)
      AND (p_to IS NULL OR f.data_referencia <= p_to)
      AND (p_as_of IS NULL OR r.first_observed_at <= p_as_of)
    ORDER BY f.data_referencia, r.first_observed_at DESC
$fn$;

-- One row per filing, filed property name and member. The register is counted
-- by name before the join, so an ambiguous name cannot multiply lines. The
-- summary reads this helper without a page cap, because it returns one row per
-- filing. A direct reader uses fii_rental_properties, which refuses a long page.
CREATE OR REPLACE FUNCTION public.fii_rental_property_links(
    p_cnpj TEXT, p_from DATE, p_to DATE, p_as_of TIMESTAMPTZ DEFAULT NULL
)
RETURNS TABLE (reference_date DATE, version INTEGER, member TEXT, property_name TEXT,
               filed_rows BIGINT, reported_fund_revenue_share NUMERIC, link_status TEXT, link_reason TEXT,
               vacancy NUMERIC, delinquency NUMERIC)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    WITH filings AS MATERIALIZED (
        SELECT * FROM public.fii_rental_filings(p_cnpj, p_from, p_to, p_as_of)
    ), named AS (
        SELECT f.filing_id, f.reference_date, f.version, 'tenants'::text AS member, t.nome_imovel AS name,
               count(*) AS n,
               -- A partial total would count a missing share as zero.
               CASE WHEN count(*) = count(t.pr_receitas_fii) THEN sum(t.pr_receitas_fii) END AS share
        FROM filings f JOIN public.cvm_fii_inquilino_setor t ON t.filing_id = f.filing_id
        GROUP BY 1, 2, 3, 5
        UNION ALL
        SELECT f.filing_id, f.reference_date, f.version, 'contracts', c.nome_endereco_imovel,
               count(*), NULL::numeric
        FROM filings f JOIN public.cvm_fii_contrato_locacao c ON c.filing_id = f.filing_id
        GROUP BY 1, 2, 3, 5
    ), register AS (
        SELECT i.data_referencia, i.versao, i.nome_imovel AS name, count(*) AS n,
               min(i.pr_vacancia) AS vacancy, min(i.pr_inadimplencia) AS delinquency
        FROM public.cvm_fii_imovel i
        JOIN filings f ON f.reference_date = i.data_referencia AND f.version = i.versao
        WHERE i.cnpj = p_cnpj
        GROUP BY 1, 2, 3
    ), page AS (
        SELECT n.*, r.n AS candidates, r.vacancy, r.delinquency,
               EXISTS (SELECT FROM register x
                       WHERE x.data_referencia = n.reference_date AND x.versao = n.version) AS registered
        FROM named n
        LEFT JOIN register r ON r.data_referencia = n.reference_date AND r.versao = n.version
                            AND r.name = n.name
    ), linked AS (
        SELECT p.*,
               CASE WHEN p_as_of IS NOT NULL OR NOT p.registered THEN 'unresolved'
                    WHEN public.fii_rental_is_blank(p.name) THEN 'unmatched'
                    WHEN p.candidates = 1 THEN 'unique'
                    WHEN p.candidates > 1 THEN 'ambiguous'
                    ELSE 'unmatched' END AS status
        FROM page p
    )
    SELECT l.reference_date, l.version, l.member, l.name, l.n, l.share, l.status,
           CASE WHEN l.status = 'unique' THEN NULL
                WHEN p_as_of IS NOT NULL THEN 'register_has_no_observation_history'
                WHEN l.status = 'unresolved' THEN 'register_version_absent'
                WHEN l.status = 'ambiguous' THEN 'name_repeats_in_register'
                WHEN public.fii_rental_is_blank(l.name) THEN 'no_property_name'
                ELSE 'name_not_in_register' END,
           CASE WHEN l.status = 'unique' THEN l.vacancy END,
           CASE WHEN l.status = 'unique' THEN l.delinquency END
    FROM linked l
$fn$;

CREATE OR REPLACE FUNCTION public.fii_rental_properties(
    p_cnpj TEXT, p_from DATE, p_to DATE, p_as_of TIMESTAMPTZ DEFAULT NULL
)
RETURNS TABLE (reference_date DATE, version INTEGER, member TEXT, property_name TEXT,
               filed_rows BIGINT, reported_fund_revenue_share NUMERIC, link_status TEXT, link_reason TEXT,
               vacancy NUMERIC, delinquency NUMERIC)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    WITH links AS MATERIALIZED (
        SELECT * FROM public.fii_rental_property_links(p_cnpj, p_from, p_to, p_as_of)
    )
    SELECT l.* FROM links l
    WHERE api.assert_row_cap((SELECT count(*) FROM links), FALSE, 'fii_rental_properties')
    ORDER BY l.reference_date, l.member, l.property_name
$fn$;

-- Sector labels exactly as filed: 'Serviço' and 'Serviços' stay apart.
CREATE OR REPLACE FUNCTION public.fii_rental_sector_lines(
    p_cnpj TEXT, p_from DATE, p_to DATE, p_as_of TIMESTAMPTZ DEFAULT NULL
)
RETURNS TABLE (reference_date DATE, version INTEGER, sector TEXT, filed_rows BIGINT,
               rows_without_share BIGINT, reported_fund_revenue_share NUMERIC)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    SELECT f.reference_date, f.version,
           CASE WHEN NOT public.fii_rental_is_blank(t.setor_atuacao) THEN t.setor_atuacao END,
           count(*), count(*) FILTER (WHERE t.pr_receitas_fii IS NULL), sum(t.pr_receitas_fii)
    FROM public.fii_rental_filings(p_cnpj, p_from, p_to, p_as_of) f
    JOIN public.cvm_fii_inquilino_setor t ON t.filing_id = f.filing_id
    GROUP BY 1, 2, 3
$fn$;

CREATE OR REPLACE FUNCTION public.fii_rental_sectors(
    p_cnpj TEXT, p_from DATE, p_to DATE, p_as_of TIMESTAMPTZ DEFAULT NULL
)
RETURNS TABLE (reference_date DATE, version INTEGER, sector TEXT, filed_rows BIGINT,
               rows_without_share BIGINT, reported_fund_revenue_share NUMERIC)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    WITH sectors AS MATERIALIZED (
        SELECT * FROM public.fii_rental_sector_lines(p_cnpj, p_from, p_to, p_as_of)
    )
    SELECT s.* FROM sectors s
    WHERE api.assert_row_cap((SELECT count(*) FROM sectors), FALSE, 'fii_rental_sectors')
    ORDER BY s.reference_date, s.reported_fund_revenue_share DESC NULLS LAST, s.sector
$fn$;

CREATE OR REPLACE FUNCTION public.fii_rental_summary(
    p_cnpj TEXT, p_from DATE DEFAULT NULL, p_to DATE DEFAULT NULL, p_as_of TIMESTAMPTZ DEFAULT NULL
)
RETURNS TABLE (
    reference_date DATE, version INTEGER, first_observed_at TIMESTAMPTZ,
    tenant_rows INTEGER, sectors BIGINT, tenant_rows_without_sector BIGINT,
    weight_status TEXT, reported_fund_revenue_share NUMERIC, share_without_sector NUMERIC,
    unreported_share NUMERIC, top_sector TEXT, top_sector_share NUMERIC,
    contract_rows INTEGER, contract_rows_with_text BIGINT,
    tenant_rows_unique BIGINT, tenant_rows_ambiguous BIGINT, tenant_rows_unmatched BIGINT,
    tenant_share_unique NUMERIC,
    contract_rows_unique BIGINT, contract_rows_ambiguous BIGINT, contract_rows_unmatched BIGINT
)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    WITH filings AS MATERIALIZED (
        SELECT * FROM public.fii_rental_filings(p_cnpj, p_from, p_to, p_as_of)
    ), properties AS MATERIALIZED (
        SELECT p.*, p.member = 'tenants' AS tenant
        FROM public.fii_rental_property_links(p_cnpj, p_from, p_to, p_as_of) p
    ), links AS (
        SELECT p.reference_date, bool_and(p.link_status <> 'unresolved') AS resolved,
               sum(p.filed_rows) FILTER (WHERE tenant AND link_status = 'unique') AS tu,
               sum(p.filed_rows) FILTER (WHERE tenant AND link_status = 'ambiguous') AS ta,
               sum(p.filed_rows) FILTER (WHERE tenant AND link_status = 'unmatched') AS tn,
               sum(p.reported_fund_revenue_share) FILTER (WHERE tenant AND link_status = 'unique') AS ts,
               sum(p.filed_rows) FILTER (WHERE NOT tenant AND link_status = 'unique') AS cu,
               sum(p.filed_rows) FILTER (WHERE NOT tenant AND link_status = 'ambiguous') AS ca,
               sum(p.filed_rows) FILTER (WHERE NOT tenant AND link_status = 'unmatched') AS cn
        FROM properties p GROUP BY 1
    ), weights AS (
        SELECT f.filing_id, sum(t.pr_receitas_fii) AS total,
               CASE WHEN f.tenant_rows = 0 THEN 'no_rows'
                    WHEN bool_or(t.pr_receitas_fii < 0) THEN 'inconsistent'
                    -- Six published decimals: allow the rounding of each line, no more.
                    WHEN sum(t.pr_receitas_fii) > 1 + 0.000001 * f.tenant_rows THEN 'inconsistent'
                    WHEN bool_or(t.pr_receitas_fii IS NULL) THEN 'missing'
                    WHEN sum(t.pr_receitas_fii) = 0 THEN 'all_zero'
                    ELSE 'reported' END AS status
        FROM filings f LEFT JOIN public.cvm_fii_inquilino_setor t ON t.filing_id = f.filing_id
        GROUP BY f.filing_id, f.tenant_rows
    ), sectors AS MATERIALIZED (
        SELECT * FROM public.fii_rental_sector_lines(p_cnpj, p_from, p_to, p_as_of)
    ), sector_totals AS (
        SELECT s.reference_date, count(s.sector) AS n,
               coalesce(sum(s.filed_rows) FILTER (WHERE s.sector IS NULL), 0) AS blank_rows,
               coalesce(sum(s.reported_fund_revenue_share) FILTER (WHERE s.sector IS NULL), 0) AS blank_share
        FROM sectors s GROUP BY 1
    ), top AS (
        SELECT DISTINCT ON (s.reference_date) s.reference_date, s.sector, s.reported_fund_revenue_share AS share
        FROM sectors s WHERE s.sector IS NOT NULL AND s.reported_fund_revenue_share > 0
        ORDER BY s.reference_date, s.reported_fund_revenue_share DESC, s.sector
    ), contracts AS (
        SELECT c.filing_id, count(*) FILTER (
                   WHERE NOT public.fii_rental_is_blank(c.caracteristicas_contratuais)) AS with_text
        FROM filings f JOIN public.cvm_fii_contrato_locacao c ON c.filing_id = f.filing_id
        GROUP BY 1
    )
    SELECT f.reference_date, f.version, f.first_observed_at,
           f.tenant_rows, coalesce(s.n, 0), coalesce(s.blank_rows, 0)::bigint,
           w.status, w.total,
           CASE WHEN w.status = 'reported' THEN s.blank_share END,
           CASE WHEN w.status = 'reported' THEN greatest(1 - w.total, 0) END,
           CASE WHEN w.status = 'reported' THEN t.sector END,
           CASE WHEN w.status = 'reported' THEN t.share END,
           f.contract_rows, coalesce(c.with_text, 0),
           CASE WHEN l.resolved THEN coalesce(l.tu, 0)::bigint END,
           CASE WHEN l.resolved THEN coalesce(l.ta, 0)::bigint END,
           CASE WHEN l.resolved THEN coalesce(l.tn, 0)::bigint END,
           CASE WHEN w.status = 'reported' AND l.resolved THEN coalesce(l.ts, 0) END,
           CASE WHEN l.resolved THEN coalesce(l.cu, 0)::bigint END,
           CASE WHEN l.resolved THEN coalesce(l.ca, 0)::bigint END,
           CASE WHEN l.resolved THEN coalesce(l.cn, 0)::bigint END
    FROM filings f
    JOIN weights w ON w.filing_id = f.filing_id
    LEFT JOIN sector_totals s ON s.reference_date = f.reference_date
    LEFT JOIN top t ON t.reference_date = f.reference_date
    LEFT JOIN links l ON l.reference_date = f.reference_date
    LEFT JOIN contracts c ON c.filing_id = f.filing_id
    WHERE api.assert_row_cap((SELECT count(*) FROM filings), FALSE, 'fii_rental_summary')
    ORDER BY f.reference_date
$fn$;

COMMENT ON FUNCTION public.fii_rental_summary(TEXT, DATE, DATE, TIMESTAMPTZ) IS
    'Internal (#1525). One row per FII quarterly filing: tenant-sector concentration and contract counts, each reduced to the filing before they meet. Shares are fractions of fund revenue as filed. weight_status says when they cannot be read as weights: no_rows, all_zero, missing, inconsistent (negative, or above 1 beyond rounding); concentration is then NULL. contract_rows are filed descriptions, not leases: the source publishes no term, area or amount. p_as_of reads the state first observed by that time and links no property. The link counts and tenant_share_unique are NULL, not zero, with p_as_of or when the register has no rows for that filing version.';

DO $grants$
DECLARE
    fn REGPROCEDURE;
    role_name TEXT;
BEGIN
    FOR fn IN SELECT p.oid::regprocedure FROM pg_proc p
              WHERE p.pronamespace = 'public'::regnamespace AND p.proname LIKE 'fii\_rental\_%' LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', fn);
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api', 'api_gateway'] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
                EXECUTE format('REVOKE ALL ON FUNCTION %s FROM %I', fn, role_name);
            END IF;
        END LOOP;
    END LOOP;
END
$grants$;

COMMIT;

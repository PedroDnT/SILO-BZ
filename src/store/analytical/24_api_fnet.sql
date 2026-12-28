-- =============================================================================
-- 24_api_fnet.sql
-- The B3 Fundos.NET (FNET) document register, served through schema `api`
-- (catalog v33; COMPETITIVE_GAPS.md §7 B1, DATA_INVENTORY.md §3), and what a
-- restatement changed (catalog v40; backlog B4, docs/planning/DOCUMENTS.md).
--
--   api.fund_documents         every FNET document LINKED to one fund, newest
--                              delivery first, with a source_url a caller can open.
--   api.fund_restatements      restatement events: documents with versao > 1,
--                              each paired with the version it most plausibly
--                              replaced, the lag between the two deliveries,
--                              and whether that pair has been diffed.
--   api.fund_restatement_diff  one row per field a restatement changed, for the
--                              documents SILO has diffed (FIDC informe mensal).
--
-- WHAT THE REGISTER IS (migration 42, src/fetchers/fnet_fetcher.py). CVM's
-- dados.cvm CSVs are republished in place, so a restated informe overwrites
-- the original there. FNET keeps every version as its OWN document id:
--   * versao      1 for the first filing, 2.. for each re-filing;
--   * modalidade  AP = Apresentação (original), RE = Reapresentação Espontânea
--                 (voluntary restatement), RC = Reapresentação por Exigência
--                 (a restatement CVM required) — served as published;
--   * status      AC active, IC inactive (superseded), CC cancelled — AS OF
--                 fetched_at: a document fetched while active reads AC until
--                 a later fetch sees it superseded;
--   * delivered_at FNET's dataEntrega, São Paulo local time, stored as printed.
-- The register is metadata only. The diff (migration 46,
-- src/pipeline/fnet_diff.py) downloads the two bodies of a pair, stores their
-- hashes and the fields that differ, and keeps no body. source_url is FNET's
-- own public download link for the id, so every row carries provenance a
-- caller can open.
--
-- THE FUND IS KNOWN ONLY BY LINK. FNET rows carry NO CNPJ (cnpjFundo is null
-- on every row, even when the query filters on it) and no fund type. The
-- ingest records what it ASKED: fnet_document_filter holds "FNET returned this
-- id for cnpjFundo = X" (the fortnightly per-fund sweep) and "for tipoFundo =
-- 1/2/3" (the per-type daily crawl). A document's fund is a cnpjFundo row or it
-- is unknown. fund_name is FNET's label, served for reading and NEVER joined
-- on (docs/agents/dataset-notes.md: no name matching, ever). Because the sweep is fortnightly, a
-- document delivered this week may not be linked to its fund yet — it is in
-- the register and reaches fund_documents after the next sweep of that fund.
-- coverage()'s fnet_documents row says so.
--
-- FNET DOES NOT LINK VERSIONS. Nothing in a FNET row points a v2 at its v1, so
-- fund_restatements PAIRS them by a group key it states instead of inventing
-- a link:
--     (cnpj link, categoria, tipo_documento, especie, reference_raw)
-- group_key_v2 requires one exact fund on both filings and nonblank reference
-- text. Match category, type and species null-safely. Prefer the highest lower
-- version then latest strictly earlier delivery. If order is unresolved, keep
-- the re-filing without asserting a comparison. Never join by fund_name.
--
-- ROW CAP. The api.assert_row_cap pattern from 19: fetch one page plus one row
-- (LIMIT 1001) and REFUSE with 22023 above 1000, never trim. No cursor: a
-- fund's documents over a year, or a month of restatements, is a window to
-- narrow, not a series to walk. Not tiered.
--
-- PRIVILEGES. Same model as 19: SECURITY DEFINER with an empty pinned
-- search_path, every relation schema-qualified; EXECUTE revoked from PUBLIC,
-- granted to api_gateway / authenticated and to silo_api (the read bundle serve/
-- connects through), exactly as api.fidc_tranches is. The landing tables
-- fnet_document / fnet_document_filter and the diff tables of migration 46
-- carry no client grant.
--
-- Ordering: after 19 (api.assert_row_cap) and the schema (migrations 42 and
-- 46). The guard below fails the apply loudly if any is missing.
-- =============================================================================

BEGIN;
-- Apply-time guard for this DDL transaction only (the runtime timeout is the
-- calling role's, as in 19).
SET statement_timeout = '30s';

DO $guard$
BEGIN
    IF to_regprocedure('api.assert_row_cap(bigint, boolean, text)') IS NULL THEN
        RAISE EXCEPTION '24_api_fnet.sql needs api.assert_row_cap from 19_api_contract.sql; apply 19 first';
    END IF;
    IF to_regclass('public.fnet_document') IS NULL
       OR to_regclass('public.fnet_document_filter') IS NULL THEN
        RAISE EXCEPTION '24_api_fnet.sql serves the FNET register; apply migration 42_fnet_document.sql first';
    END IF;
    IF to_regclass('public.fnet_document_pair') IS NULL
       OR to_regclass('public.fnet_document_diff') IS NULL
       OR to_regclass('public.fnet_document_body') IS NULL THEN
        RAISE EXCEPTION '24_api_fnet.sql serves restatement diffs; apply migration 46_fnet_document_diff.sql first';
    END IF;
END
$guard$;

-- Internal only. Reconcile printed precision with the local timestamp instead
-- of parsing arbitrary JSON as a date. A date alone occupies the whole day.
CREATE OR REPLACE FUNCTION public.fnet_delivery_end(p_at timestamp, p_printed text)
RETURNS timestamp
LANGUAGE sql STABLE STRICT SECURITY INVOKER SET search_path = ''
AS $fn$
    SELECT CASE btrim(p_printed)
        WHEN to_char(p_at, 'DD/MM/YYYY HH24:MI:SS') THEN
            CASE WHEN p_at = date_trunc('second', p_at) THEN p_at + interval '1 second' END
        WHEN to_char(p_at, 'DD/MM/YYYY HH24:MI') THEN
            CASE WHEN p_at = date_trunc('minute', p_at) THEN p_at + interval '1 minute' END
        WHEN to_char(p_at, 'DD/MM/YYYY') THEN
            CASE WHEN p_at = date_trunc('day', p_at) THEN p_at + interval '1 day' END
    END
$fn$;

-- A single internal decision for the queue, reads and direct dashboard sources.
-- No new RPC. Resolve one document once, before joining any changed leaves.
-- p_as_of limits retained observations. It cannot recover overwritten receipts.
CREATE OR REPLACE FUNCTION public.fnet_revision(
    p_fnet_id bigint, p_as_of timestamptz DEFAULT 'infinity'
)
RETURNS TABLE (
    cnpj text, prev_fnet_id bigint, previous_delivered_at timestamp,
    reason text, version_gap integer, diff_status text, n_fields_changed integer,
    held_legacy boolean
)
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path = '' ROWS 1
AS $fn$
DECLARE
    r record;
    winner record;
    receipt public.fnet_document_pair%ROWTYPE;
    body_status text;
BEGIN
    SELECT d.fnet_id, d.categoria, d.tipo_documento, d.especie, d.reference_raw,
           d.versao, d.delivered_at,
           public.fnet_delivery_end(d.delivered_at, d.raw->>'dataEntrega') AS until_at,
           links.n, links.fund
      INTO r
      FROM public.fnet_document d
      CROSS JOIN LATERAL (
          SELECT count(*) AS n, min(l.filter_value) AS fund
          FROM public.fnet_document_filter l
          WHERE l.fnet_id = d.fnet_id AND l.filter_name = 'cnpjFundo'
            AND l.fetched_at <= p_as_of
      ) links
     WHERE d.fnet_id = p_fnet_id AND d.versao > 1
       AND d.fetched_at <= p_as_of
       AND (d.delivered_at AT TIME ZONE 'America/Sao_Paulo') <= p_as_of;
    IF NOT FOUND THEN RETURN; END IF;

    IF r.n = 1 THEN cnpj := r.fund; END IF;
    IF r.n = 0 THEN
        reason := 'unpairable_no_link';
    ELSIF r.n > 1 THEN
        reason := 'ambiguous_link';
    ELSIF NULLIF(btrim(r.reference_raw), '') IS NULL THEN
        reason := 'unpairable_no_reference';
    ELSIF r.until_at IS NULL THEN
        reason := 'unknown_precision';
    ELSE
        -- Discard only provably later intervals before ranking. A v2
        -- overlapping v3 must block fallback to v1. IDs never break ties.
        WITH candidates AS MATERIALIZED (
            SELECT p.fnet_id, p.versao, p.delivered_at,
                   public.fnet_delivery_end(p.delivered_at, p.raw->>'dataEntrega') AS until_at
            FROM public.fnet_document_filter pl
            JOIN public.fnet_document p ON p.fnet_id = pl.fnet_id
            WHERE pl.filter_name = 'cnpjFundo' AND pl.filter_value = r.fund
              AND pl.fetched_at <= p_as_of AND p.fetched_at <= p_as_of
              AND (p.delivered_at AT TIME ZONE 'America/Sao_Paulo') <= p_as_of
              AND p.versao < r.versao
              AND p.categoria      IS NOT DISTINCT FROM r.categoria
              AND p.tipo_documento IS NOT DISTINCT FROM r.tipo_documento
              AND p.especie        IS NOT DISTINCT FROM r.especie
              AND p.reference_raw = r.reference_raw
        ), best AS (
            SELECT * FROM candidates
            WHERE until_at IS NULL OR delivered_at < r.until_at
            ORDER BY versao DESC, delivered_at DESC
            LIMIT 1
        )
        SELECT b.*,
               EXISTS (SELECT 1 FROM candidates c
                       WHERE c.versao = b.versao AND c.fnet_id <> b.fnet_id
                         AND (c.until_at IS NULL OR
                              (c.delivered_at < r.until_at AND c.until_at > b.delivered_at))) AS contested,
               EXISTS (SELECT 1 FROM public.fnet_document_filter l
                       WHERE l.fnet_id = b.fnet_id AND l.filter_name = 'cnpjFundo'
                         AND l.filter_value <> r.fund AND l.fetched_at <= p_as_of) AS multi_link
          INTO winner
          FROM best b;

        IF NOT FOUND THEN
            reason := 'no_predecessor';
        ELSIF winner.until_at IS NULL THEN
            reason := 'unknown_precision';
        ELSIF winner.until_at > r.delivered_at OR winner.contested THEN
            reason := 'ambiguous_delivery';
        ELSIF winner.multi_link THEN
            reason := 'ambiguous_link';
        ELSE
            prev_fnet_id := winner.fnet_id;
            previous_delivered_at := winner.delivered_at;
            version_gap := r.versao - winner.versao - 1;
        END IF;
    END IF;

    -- A wait is evidence only while the very same wait still applies.
    -- A legacy result can be used as-is only if it passes today's tests.
    SELECT dp.* INTO receipt FROM public.fnet_document_pair dp
    WHERE dp.fnet_id = p_fnet_id
      AND dp.prev_fnet_id IS NOT DISTINCT FROM fnet_revision.prev_fnet_id
      AND dp.cnpj IS NOT DISTINCT FROM fnet_revision.cnpj
      AND dp.pair_rule IN ('group_key_v1', 'group_key_v2')
      AND dp.diff_version = 1 AND dp.compared_at <= p_as_of;

    IF FOUND AND prev_fnet_id IS NULL AND receipt.status = reason THEN
        diff_status := receipt.status;
    ELSIF FOUND AND prev_fnet_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM public.fnet_document_filter t
        WHERE t.fnet_id = p_fnet_id AND t.filter_name = 'tipoFundo'
          AND t.filter_value = '2' AND t.fetched_at <= p_as_of
    ) AND r.tipo_documento = 'Informe Mensal Estruturado' THEN
        -- Match judge()'s precedence. A corrected reference can invalidate a
        -- rejection without changing either ID. For a hash conflict, the
        -- replacement bytes are intentionally absent. Keep the recorded finding.
        SELECT CASE
                 WHEN count(*) <> 2 THEN NULL
                 WHEN receipt.status = 'body_hash_mismatch' THEN receipt.status
                 WHEN bool_or(b.parse_status = 'not_xml') THEN 'body_not_xml'
                 WHEN bool_or(b.parse_status = 'parse_error') THEN 'parse_error'
                 WHEN bool_or(b.parse_status = 'unsupported_root') THEN 'unsupported_root'
                 WHEN bool_or(b.declared_cnpj <> r.fund
                              OR b.declared_reference_raw <> btrim(r.reference_raw)) THEN 'declared_mismatch'
                 WHEN bool_and(b.parse_status = 'ok') THEN 'compared'
               END INTO body_status
        FROM public.fnet_document_body b
        WHERE b.fnet_id IN (p_fnet_id, receipt.prev_fnet_id) AND b.fetched_at <= p_as_of;

        IF receipt.status = 'compared' AND body_status = 'compared' AND (
            SELECT count(*) FILTER (WHERE x.change_kind = 'added') = receipt.n_added
               AND count(*) FILTER (WHERE x.change_kind = 'removed') = receipt.n_removed
               AND count(*) FILTER (WHERE x.change_kind NOT IN ('added','removed')) = receipt.n_changed
               AND count(*) FILTER (WHERE x.diff_version <> receipt.diff_version OR btrim(x.field_path) = '') = 0
            FROM public.fnet_document_diff x
            WHERE x.fnet_id = p_fnet_id AND x.prev_fnet_id = receipt.prev_fnet_id
        ) THEN
            diff_status := receipt.status;
            n_fields_changed := receipt.n_changed + receipt.n_added + receipt.n_removed;
        ELSIF receipt.status = body_status AND body_status <> 'compared'
              AND receipt.n_changed IS NULL AND receipt.n_added IS NULL AND receipt.n_removed IS NULL
              AND NOT EXISTS (SELECT 1 FROM public.fnet_document_diff x
                              WHERE x.fnet_id = p_fnet_id AND x.prev_fnet_id = receipt.prev_fnet_id) THEN
            diff_status := receipt.status;
        END IF;
    END IF;

    -- Keep old terminals diagnosable without authorizing an automatic replay.
    held_legacy := diff_status IS NULL AND EXISTS (
        SELECT 1 FROM public.fnet_document_pair old
        WHERE old.fnet_id = p_fnet_id AND old.pair_rule = 'group_key_v1'
          AND old.prev_fnet_id IS NOT NULL AND old.compared_at <= p_as_of
    );
    RETURN NEXT;
END;
$fn$;

-- Hosted default privileges can include explicit grants in addition to PUBLIC.
REVOKE ALL ON FUNCTION public.fnet_delivery_end(timestamp, text),
    public.fnet_revision(bigint, timestamptz) FROM PUBLIC, authenticated, api_gateway, silo_api;
DO $private$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON FUNCTION public.fnet_delivery_end(timestamp, text),
            public.fnet_revision(bigint, timestamptz) FROM anon;
    END IF;
END
$private$;

-- ---------------------------------------------------------------------------
-- fund_documents — one fund's FNET documents, newest delivery first
-- ---------------------------------------------------------------------------
-- Default window: the 12 months before p_to (or today), by delivery DATE
-- (delivered_at::date, São Paulo). An explicit p_from is served verbatim; a
-- NULL p_to leaves the window open at the top.
CREATE OR REPLACE FUNCTION api.fund_documents(
    p_cnpj TEXT,
    p_from DATE DEFAULT NULL,   -- first delivery day; NULL = 12 months before p_to (or today)
    p_to   DATE DEFAULT NULL,   -- last delivery day, inclusive; NULL = no upper bound
    p_tipo TEXT DEFAULT NULL    -- one tipo_documento, matched exactly as FNET labels it; NULL = every type
)
RETURNS TABLE (
    fnet_id        BIGINT,       -- FNET's document id; each version is a new id
    fund_name      TEXT,         -- FNET's label, as published; never a join key
    categoria      TEXT,
    tipo_documento TEXT,
    especie        TEXT,
    reference_raw  TEXT,         -- the reference period as FNET prints it
    reference_date DATE,         -- parsed from dd/mm/yyyy or mm/yyyy only; NULL otherwise
    delivered_at   TIMESTAMP,    -- dataEntrega, São Paulo local time, as printed
    versao         INT,          -- 1 = first filing; > 1 = a re-filing
    modalidade     TEXT,         -- AP original | RE voluntary restatement | RC CVM-required
    status         TEXT,         -- AC active | IC superseded | CC cancelled, AS OF fetched_at
    fetched_at     TIMESTAMPTZ,  -- when SILO last read this row from FNET
    source_url     TEXT          -- FNET's public download link for fnet_id
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
#variable_conflict use_column
DECLARE
    v_cnpj TEXT := NULLIF(regexp_replace(COALESCE(p_cnpj, ''), '\D', '', 'g'), '');
    v_tipo TEXT := NULLIF(btrim(COALESCE(p_tipo, '')), '');
    v_from DATE;
BEGIN
    IF v_cnpj IS NULL OR v_cnpj !~ '^[0-9]{14}$' THEN
        RAISE EXCEPTION
            'fund_documents needs p_cnpj, a fund''s 14-digit CNPJ: FNET documents are linked per fund (find one with search_funds or lookup)'
            USING ERRCODE = '22023';
    END IF;

    v_from := COALESCE(p_from, (COALESCE(p_to, CURRENT_DATE) - INTERVAL '12 months')::date);
    IF p_to IS NOT NULL AND v_from > p_to THEN
        RAISE EXCEPTION 'fund_documents: p_from (%) is after p_to (%)', v_from, p_to
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    -- The link row IS the fund: one (fnet_id, 'cnpjFundo', cnpj) row per
    -- document (uq_fnet_document_filter), so the join cannot fan out.
    -- One page + one, then assert_row_cap REFUSES (22023). No cursor.
    WITH page (fnet_id, fund_name, categoria, tipo_documento, especie,
               reference_raw, reference_date, delivered_at, versao,
               modalidade, status, fetched_at, source_url) AS (
        SELECT d.fnet_id, d.fund_name, d.categoria, d.tipo_documento, d.especie,
               d.reference_raw, d.reference_date, d.delivered_at, d.versao,
               d.modalidade, d.status, d.fetched_at,
               'https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=' || d.fnet_id::text
        FROM public.fnet_document_filter l
        JOIN public.fnet_document d ON d.fnet_id = l.fnet_id
        WHERE l.filter_name = 'cnpjFundo'
          AND l.filter_value = v_cnpj
          AND d.delivered_at >= v_from::timestamp
          AND (p_to IS NULL OR d.delivered_at < (p_to + 1)::timestamp)
          AND (v_tipo IS NULL OR d.tipo_documento = v_tipo)
        ORDER BY d.delivered_at DESC, d.fnet_id DESC
        LIMIT 1001
    )
    SELECT g.fnet_id, g.fund_name, g.categoria, g.tipo_documento, g.especie,
           g.reference_raw, g.reference_date, g.delivered_at, g.versao,
           g.modalidade, g.status, g.fetched_at, g.source_url
    FROM page g
    WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'fund_documents')
    ORDER BY g.delivered_at DESC, g.fnet_id DESC
    LIMIT 1000;
END;
$fn$;

REVOKE ALL ON FUNCTION api.fund_documents(TEXT, DATE, DATE, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.fund_documents(TEXT, DATE, DATE, TEXT)
    TO authenticated;
GRANT EXECUTE ON FUNCTION api.fund_documents(TEXT, DATE, DATE, TEXT) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.fund_documents(TEXT, DATE, DATE, TEXT) TO silo_api;

COMMENT ON FUNCTION api.fund_documents(TEXT, DATE, DATE, TEXT) IS
    'Every B3 Fundos.NET (FNET) document LINKED to one fund, newest delivery first: fnet_id, fund_name (FNET''s label, never a join key), categoria, tipo_documento, especie, reference_raw / reference_date, delivered_at (São Paulo time, as printed), versao, modalidade (AP original, RE voluntary restatement, RC CVM-required), status (AC active, IC superseded, CC cancelled — AS OF fetched_at) and source_url, FNET''s public download link for the id. Metadata only. FNET rows carry NO CNPJ: a document belongs to this fund because FNET returned it for cnpjFundo = p_cnpj in SILO''s fortnightly per-fund sweep, never because of its name — so a document delivered since that fund''s last sweep is not listed yet (coverage() fnet_documents). Each version is its own fnet_id; restatement pairs are api.fund_restatements. Window = delivery date, default the 12 months before p_to (or today); p_tipo matches tipo_documento exactly. A CNPJ that is not 14 digits raises 22023. More than 1000 rows RAISES 22023 (never trimmed): narrow the window or pin p_tipo.';

-- ---------------------------------------------------------------------------
-- fund_restatements — re-filed documents, each paired with its predecessor
-- ---------------------------------------------------------------------------
-- One row per (restated document, cnpjFundo link): a document FNET returned
-- for two fund queries appears once per fund (none observed; nothing is
-- collapsed silently), and one with NO link appears once with cnpj NULL.
-- tipo_fundo is the tipoFundo link's label ('1' FII, '2' FIDC, '3' ETF),
-- comma-joined in that order in the (unobserved) case of several; NULL when
-- the document was never returned by a per-type crawl.
--
-- Window: with p_cnpj, p_from / p_to are served verbatim (NULL = unbounded,
-- the fund's whole restatement history); without p_cnpj, p_from defaults to
-- the 30 days before p_to (or today), so a market-wide call is a recent
-- window rather than a scan of the register.
--
-- The group_key_v2 resolver validates the exact pair and its fields. NULL
-- means no supported result. A confirmed unchanged filing has count zero.
-- Drop the old pre-v40 return shape first.
DROP FUNCTION IF EXISTS api.fund_restatements(TEXT, DATE, DATE, TEXT);
CREATE OR REPLACE FUNCTION api.fund_restatements(
    p_cnpj       TEXT DEFAULT NULL,   -- one fund (its cnpjFundo links); NULL = every fund, in a delivery window
    p_from       DATE DEFAULT NULL,   -- first delivery day of the RESTATED document
    p_to         DATE DEFAULT NULL,   -- last delivery day, inclusive; NULL = no upper bound
    p_tipo_fundo TEXT DEFAULT NULL    -- FII | FIDC | ETF (FNET's tipoFundo link); NULL = any, unlinked included
)
RETURNS TABLE (
    fnet_id               BIGINT,     -- the restated document (versao > 1)
    cnpj                  TEXT,       -- from its cnpjFundo link; NULL = not linked to a fund yet
    tipo_fundo            TEXT,       -- FII | FIDC | ETF from its tipoFundo link; NULL = none
    fund_name             TEXT,       -- FNET's label, as published; never a join key
    tipo_documento        TEXT,
    reference_raw         TEXT,
    reference_date        DATE,
    versao                INT,        -- > 1 on every row
    modalidade            TEXT,       -- RE voluntary | RC CVM-required, as published
    delivered_at          TIMESTAMP,  -- São Paulo local time, as printed
    previous_fnet_id      BIGINT,     -- highest eligible lower version, latest earlier delivery or NULL
    previous_delivered_at TIMESTAMP,
    lag_days              INT,        -- delivered_at::date - previous_delivered_at::date; NULL when unpaired
    n_fields_changed      INT,        -- rows fund_restatement_diff returns for this pair; NULL unless diff_status = 'compared'
    diff_status           TEXT        -- validated status for THIS pair or wait, otherwise NULL
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
#variable_conflict use_column
DECLARE
    v_cnpj TEXT := NULLIF(regexp_replace(COALESCE(p_cnpj, ''), '\D', '', 'g'), '');
    v_tipo TEXT := NULLIF(upper(btrim(COALESCE(p_tipo_fundo, ''))), '');
    v_code TEXT;
    v_from DATE := p_from;
BEGIN
    IF p_cnpj IS NOT NULL AND btrim(p_cnpj) <> ''
       AND (v_cnpj IS NULL OR v_cnpj !~ '^[0-9]{14}$') THEN
        RAISE EXCEPTION
            'fund_restatements: p_cnpj must be a fund''s 14-digit CNPJ, got % (find one with search_funds or lookup; omit it for a market-wide window)',
            p_cnpj
            USING ERRCODE = '22023';
    END IF;

    IF v_tipo IS NOT NULL THEN
        v_code := CASE v_tipo WHEN 'FII' THEN '1' WHEN 'FIDC' THEN '2' WHEN 'ETF' THEN '3' END;
        IF v_code IS NULL THEN
            RAISE EXCEPTION
                'fund_restatements: p_tipo_fundo must be FII, FIDC or ETF (FNET''s tipoFundo 1, 2, 3), got %',
                p_tipo_fundo
                USING ERRCODE = '22023';
        END IF;
    END IF;

    IF v_cnpj IS NULL AND v_from IS NULL THEN
        v_from := COALESCE(p_to, CURRENT_DATE) - 30;
    END IF;
    IF v_from IS NOT NULL AND p_to IS NOT NULL AND v_from > p_to THEN
        RAISE EXCEPTION 'fund_restatements: p_from (%) is after p_to (%)', v_from, p_to
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    WITH restated AS (
        SELECT d.fnet_id, l.filter_value AS cnpj, d.fund_name, d.categoria,
               d.tipo_documento, d.especie, d.reference_raw, d.reference_date,
               d.versao, d.modalidade, d.delivered_at
        FROM public.fnet_document d
        -- LEFT: a restated document the sweep has not linked yet is still an
        -- event; it is served with cnpj NULL, never dropped.
        LEFT JOIN public.fnet_document_filter l
               ON l.fnet_id = d.fnet_id
              AND l.filter_name = 'cnpjFundo'
        WHERE d.versao > 1
          AND (v_cnpj IS NULL OR l.filter_value = v_cnpj)
          AND (v_from IS NULL OR d.delivered_at >= v_from::timestamp)
          AND (p_to   IS NULL OR d.delivered_at < (p_to + 1)::timestamp)
          AND (v_code IS NULL OR EXISTS (
                SELECT 1
                FROM public.fnet_document_filter t
                WHERE t.fnet_id = d.fnet_id
                  AND t.filter_name = 'tipoFundo'
                  AND t.filter_value = v_code))
        ORDER BY d.delivered_at DESC, d.fnet_id DESC, l.filter_value
        LIMIT 1001
    ),
    -- One page + one, then assert_row_cap REFUSES (22023). No cursor.
    page (fnet_id, cnpj, tipo_fundo, fund_name, tipo_documento, reference_raw,
          reference_date, versao, modalidade, delivered_at, previous_fnet_id,
          previous_delivered_at, lag_days, n_fields_changed, diff_status) AS (
        SELECT r.fnet_id, r.cnpj, tf.tipo_fundo, r.fund_name, r.tipo_documento,
               r.reference_raw, r.reference_date, r.versao, r.modalidade,
               r.delivered_at, rev.prev_fnet_id, rev.previous_delivered_at,
               (r.delivered_at::date - rev.previous_delivered_at::date),
               rev.n_fields_changed, rev.diff_status
        FROM restated r
        LEFT JOIN LATERAL (
            SELECT string_agg(
                       CASE t.filter_value WHEN '1' THEN 'FII' WHEN '2' THEN 'FIDC' WHEN '3' THEN 'ETF' END,
                       ',' ORDER BY t.filter_value) AS tipo_fundo
            FROM public.fnet_document_filter t
            WHERE t.fnet_id = r.fnet_id
              AND t.filter_name = 'tipoFundo'
              AND t.filter_value IN ('1', '2', '3')
        ) tf ON TRUE
        LEFT JOIN LATERAL public.fnet_revision(r.fnet_id) rev ON TRUE
        ORDER BY r.delivered_at DESC, r.fnet_id DESC, r.cnpj
        LIMIT 1001
    )
    SELECT g.fnet_id, g.cnpj, g.tipo_fundo, g.fund_name, g.tipo_documento,
           g.reference_raw, g.reference_date, g.versao, g.modalidade,
           g.delivered_at, g.previous_fnet_id, g.previous_delivered_at, g.lag_days,
           g.n_fields_changed, g.diff_status
    FROM page g
    WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'fund_restatements')
    ORDER BY g.delivered_at DESC, g.fnet_id DESC, g.cnpj
    LIMIT 1000;
END;
$fn$;

REVOKE ALL ON FUNCTION api.fund_restatements(TEXT, DATE, DATE, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.fund_restatements(TEXT, DATE, DATE, TEXT)
    TO authenticated;
GRANT EXECUTE ON FUNCTION api.fund_restatements(TEXT, DATE, DATE, TEXT) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.fund_restatements(TEXT, DATE, DATE, TEXT) TO silo_api;

COMMENT ON FUNCTION api.fund_restatements(TEXT, DATE, DATE, TEXT) IS
    'Restatement events from the B3 Fundos.NET (FNET) register: one row per document with versao > 1 (modalidade RE voluntary or RC CVM-required, as published), newest delivery first, with cnpj from its cnpjFundo link (NULL when SILO''s fortnightly sweep has not linked it yet — served, never dropped), tipo_fundo from its tipoFundo link (FII / FIDC / ETF; NULL when none), and previous_fnet_id / previous_delivered_at / lag_days for the version it most plausibly replaced. FNET DOES NOT LINK VERSIONS, so the pairing is by a stated group key — (cnpj link, categoria, tipo_documento, especie, reference_raw) — never by fund_name: require one fund link on both sides and the same nonblank reference. Choose the highest lower version with a strictly earlier delivery, then the latest eligible delivery. For several v1 documents, overlapping times, unknown precision or multiple links can leave previous_* NULL. Never break a tie by ID. lag_days is a calendar difference. diff_status identifies the validated comparison or wait (compared, unpairable_no_link, unpairable_no_reference, no_predecessor, body_not_xml, parse_error, unsupported_root, declared_mismatch, body_hash_mismatch). NULL means no supported result. A version alone proves neither an error nor changed content. n_fields_changed is how many rows api.fund_restatement_diff returns for it (NULL unless compared; 0 = re-filed with no field changed). Filter by p_cnpj (window verbatim, NULL = whole history) or by a delivery window (default the 30 days before p_to or today); p_tipo_fundo takes FII, FIDC or ETF and anything else raises 22023. More than 1000 rows RAISES 22023 (never trimmed): narrow the window or pin p_cnpj / p_tipo_fundo.';

-- ---------------------------------------------------------------------------
-- fund_restatement_diff — what a restatement changed, one row per field
-- ---------------------------------------------------------------------------
-- Reads the diff tables of migration 46, filled by src/pipeline/fnet_diff.py
-- (backlog B4, docs/planning/DOCUMENTS.md). For each re-filed document the
-- queue downloads its body and its predecessor's, the SAME predecessor
-- fund_restatements pairs, and stores one fnet_document_diff row per leaf that
-- differs. Only pairs with status 'compared' have rows here; a document with
-- NO rows was either re-filed with nothing changed or not compared at all —
-- fund_restatements' diff_status and n_fields_changed say which.
--
-- What a row claims:
--   * field_path is the XML path under the root, repeated blocks addressed by
--     their declared key (CLASSE_SENIOR[SERIE=Série 1]) or, lacking one, by
--     position ([#2]); match_basis says which (path | key | position).
--     Position rows are approximate by construction: flagged, never hidden.
--   * old_value / new_value are the text exactly as printed (comma decimals
--     included); NULL is nil or absent, and change_kind tells them apart
--     (changed | added | removed | nil_to_value | value_to_nil).
--   * old_num / new_num are set only where the leaf's number rule parses the
--     text (monetary, quantity, percentage and rate leaves); delta =
--     new_num - old_num, NULL unless both are numbers. Nothing is coerced.
--   * cvm_column is NULL until the XML → CVM CSV crosswalk exists (decision 7).
-- Scope: the FIDC informe mensal only (slice 1), diffed from 2026 deliveries
-- on (decision 6). Tab VIII (debtors) is not in the XML, so its restatements
-- are invisible here. The diff compares FNET's versions of a document, not
-- CVM's CSVs, which are republished in place.
--
-- Filters: p_cnpj (the cnpjFundo link that made the pair) or p_fnet_id (one
-- restated document) is REQUIRED — without either, this would be a scan of
-- every diff. p_from / p_to bound the RESTATED document's delivery day,
-- verbatim (NULL = unbounded); p_tipo matches tipo_documento exactly.
CREATE OR REPLACE FUNCTION api.fund_restatement_diff(
    p_cnpj    TEXT   DEFAULT NULL,  -- one fund (the cnpjFundo link of the pair); this or p_fnet_id is required
    p_from    DATE   DEFAULT NULL,  -- first delivery day of the RESTATED document; NULL = unbounded
    p_to      DATE   DEFAULT NULL,  -- last delivery day, inclusive; NULL = no upper bound
    p_tipo    TEXT   DEFAULT NULL,  -- one tipo_documento, matched exactly as FNET labels it; NULL = every type diffed
    p_fnet_id BIGINT DEFAULT NULL   -- one restated document (versao > 1); this or p_cnpj is required
)
RETURNS TABLE (
    fnet_id               BIGINT,     -- the restated document
    previous_fnet_id      BIGINT,     -- the version it was compared with (fund_restatements' previous_fnet_id)
    cnpj                  TEXT,       -- the cnpjFundo link that made the pair; never a name
    tipo_documento        TEXT,
    reference_raw         TEXT,       -- the reference period as FNET prints it
    versao                INT,        -- the restated document's version (> 1)
    modalidade            TEXT,       -- RE voluntary | RC CVM-required, as published
    delivered_at          TIMESTAMP,  -- São Paulo local time, as printed
    previous_delivered_at TIMESTAMP,
    lag_days              INT,        -- delivered_at::date - previous_delivered_at::date
    field_path            TEXT,       -- XML path under the root; repeated blocks by key or [#n]
    block                 TEXT,       -- the section (CAB_INFORM, or the block under LISTA_INFORM)
    leaf                  TEXT,       -- the last tag of field_path
    change_kind           TEXT,       -- changed | added | removed | nil_to_value | value_to_nil
    old_value             TEXT,       -- as printed; NULL = nil or absent
    new_value             TEXT,       -- as printed; NULL = nil or absent
    old_num               NUMERIC,    -- old_value parsed, numeric leaves only; else NULL
    new_num               NUMERIC,    -- new_value parsed, numeric leaves only; else NULL
    delta                 NUMERIC,    -- new_num - old_num; NULL unless both are numbers
    match_basis           TEXT,       -- path | key | position (approximate by construction)
    cvm_column            TEXT,       -- the CVM CSV column; NULL until the crosswalk exists
    diff_version          INT,        -- the diff algorithm's version that produced the row
    source_url            TEXT,       -- FNET's download link for fnet_id
    previous_source_url   TEXT        -- FNET's download link for previous_fnet_id
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $fn$
#variable_conflict use_column
DECLARE
    v_cnpj TEXT := NULLIF(regexp_replace(COALESCE(p_cnpj, ''), '\D', '', 'g'), '');
    v_tipo TEXT := NULLIF(btrim(COALESCE(p_tipo, '')), '');
BEGIN
    IF p_cnpj IS NOT NULL AND btrim(p_cnpj) <> ''
       AND (v_cnpj IS NULL OR v_cnpj !~ '^[0-9]{14}$') THEN
        RAISE EXCEPTION
            'fund_restatement_diff: p_cnpj must be a fund''s 14-digit CNPJ, got % (find one with search_funds or lookup)',
            p_cnpj
            USING ERRCODE = '22023';
    END IF;
    IF v_cnpj IS NULL AND p_fnet_id IS NULL THEN
        RAISE EXCEPTION
            'fund_restatement_diff needs p_cnpj (one fund) or p_fnet_id (one restated document): find restatements with fund_restatements, whose diff_status says which were diffed'
            USING ERRCODE = '22023';
    END IF;
    IF p_from IS NOT NULL AND p_to IS NOT NULL AND p_from > p_to THEN
        RAISE EXCEPTION 'fund_restatement_diff: p_from (%) is after p_to (%)', p_from, p_to
            USING ERRCODE = '22023';
    END IF;

    RETURN QUERY
    -- One page + one, then assert_row_cap REFUSES (22023). No cursor.
    WITH compared AS MATERIALIZED (
        SELECT pr.fnet_id, pr.prev_fnet_id, pr.cnpj, d.tipo_documento, d.reference_raw,
               d.versao, d.modalidade, d.delivered_at, rev.previous_delivered_at
        FROM public.fnet_document_pair pr
        JOIN public.fnet_document d ON d.fnet_id = pr.fnet_id
        JOIN LATERAL public.fnet_revision(pr.fnet_id) rev
          ON rev.prev_fnet_id = pr.prev_fnet_id AND rev.cnpj = pr.cnpj
         AND rev.diff_status = 'compared'
        WHERE pr.status = 'compared'
          AND (v_cnpj IS NULL OR pr.cnpj = v_cnpj)
          AND (p_fnet_id IS NULL OR pr.fnet_id = p_fnet_id)
          AND (p_from IS NULL OR d.delivered_at >= p_from::timestamp)
          AND (p_to   IS NULL OR d.delivered_at < (p_to + 1)::timestamp)
          AND (v_tipo IS NULL OR d.tipo_documento = v_tipo)
    ),
    page (fnet_id, previous_fnet_id, cnpj, tipo_documento, reference_raw,
               versao, modalidade, delivered_at, previous_delivered_at, lag_days,
               field_path, block, leaf, change_kind, old_value, new_value,
               old_num, new_num, delta, match_basis, cvm_column, diff_version,
               source_url, previous_source_url) AS (
        SELECT x.fnet_id, x.prev_fnet_id, pr.cnpj, pr.tipo_documento, pr.reference_raw,
               pr.versao, pr.modalidade, pr.delivered_at, pr.previous_delivered_at,
               (pr.delivered_at::date - pr.previous_delivered_at::date),
               x.field_path, x.block, x.leaf, x.change_kind, x.old_value, x.new_value,
               x.old_num, x.new_num, (x.new_num - x.old_num), x.match_basis,
               x.cvm_column, x.diff_version,
               'https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=' || x.fnet_id::text,
               'https://fnet.bmfbovespa.com.br/fnet/publico/downloadDocumento?id=' || x.prev_fnet_id::text
        FROM compared pr
        JOIN public.fnet_document_diff x
          ON x.fnet_id = pr.fnet_id
         AND x.prev_fnet_id = pr.prev_fnet_id
        ORDER BY pr.delivered_at DESC, x.fnet_id DESC, x.field_path
        LIMIT 1001
    )
    SELECT g.fnet_id, g.previous_fnet_id, g.cnpj, g.tipo_documento, g.reference_raw,
           g.versao, g.modalidade, g.delivered_at, g.previous_delivered_at, g.lag_days,
           g.field_path, g.block, g.leaf, g.change_kind, g.old_value, g.new_value,
           g.old_num, g.new_num, g.delta, g.match_basis, g.cvm_column, g.diff_version,
           g.source_url, g.previous_source_url
    FROM page g
    WHERE api.assert_row_cap((SELECT count(*) FROM page), FALSE, 'fund_restatement_diff')
    ORDER BY g.delivered_at DESC, g.fnet_id DESC, g.field_path
    LIMIT 1000;
END;
$fn$;

REVOKE ALL ON FUNCTION api.fund_restatement_diff(TEXT, DATE, DATE, TEXT, BIGINT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.fund_restatement_diff(TEXT, DATE, DATE, TEXT, BIGINT)
    TO authenticated;
GRANT EXECUTE ON FUNCTION api.fund_restatement_diff(TEXT, DATE, DATE, TEXT, BIGINT) TO api_gateway;
GRANT EXECUTE ON FUNCTION api.fund_restatement_diff(TEXT, DATE, DATE, TEXT, BIGINT) TO silo_api;

COMMENT ON FUNCTION api.fund_restatement_diff(TEXT, DATE, DATE, TEXT, BIGINT) IS
    'What a restatement changed, one row per field: for each re-filed FNET document SILO has diffed (the FIDC informe mensal, restatements delivered from 2026 on), the fields whose value differs from the version fund_restatements pairs it with (previous_fnet_id, same group key). field_path is the XML path, repeated blocks addressed by their declared key (CLASSE_SENIOR[SERIE=Série 1]) or, lacking one, by position ([#2]) — match_basis says which, and position rows are approximate by construction. old_value / new_value are the text exactly as printed (comma decimals included; NULL = nil or absent, change_kind says which: changed, added, removed, nil_to_value, value_to_nil); old_num / new_num / delta are set only on numeric leaves, never coerced. cvm_column is NULL until the XML-to-CVM crosswalk exists. A document with NO rows was either re-filed with nothing changed or not diffed: fund_restatements'' diff_status and n_fields_changed say which. The diff compares FNET''s versions, not CVM''s CSVs; tab VIII (debtors) is not in the XML. source_url / previous_source_url open both versions. Needs p_cnpj (the cnpjFundo link of the pair) or p_fnet_id (one restated document), else 22023; p_from / p_to bound the restated document''s delivery day, verbatim; p_tipo matches tipo_documento exactly. More than 1000 rows RAISES 22023 (never trimmed): narrow the window or pin p_fnet_id.';

COMMIT;

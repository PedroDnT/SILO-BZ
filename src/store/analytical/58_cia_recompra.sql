-- =============================================================================
-- 58_cia_recompra.sql: share buyback programmes of listed companies (#1526)
--
-- Internal readers over cvm_cia_recompra_* (migration 124). Not part of schema
-- api and no client grant: nothing is loaded in production (#1527).
--
--   * An authorised quantity is a ceiling. The source publishes no execution,
--     so no reader says that a share was bought.
--   * Quantities and intermediaries are reduced to the programme BEFORE they
--     meet, so brokers never multiply shares.
--   * p_as_of selects the last programme state observed by that time. Before the
--     first observation there is no row. Decision dates are not visibility.
--   * An unknown value is NULL and a reason column says why. A programme that
--     left the file is not cancelled, it is not listed.
--   * No size relative to shares outstanding: the source gives no date for
--     Quantidade_Circulacao.
-- =============================================================================

BEGIN;

-- The last accepted state of each programme of one company, and whether the
-- last snapshot still backs it. The company is read from that last state.
CREATE OR REPLACE FUNCTION public.cia_recompra_state(p_cnpj TEXT, p_as_of TIMESTAMPTZ DEFAULT NULL)
RETURNS TABLE (version_id BIGINT, programme_id INTEGER, observed_at TIMESTAMPTZ, source_state TEXT)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    WITH latest AS (
        SELECT r.id FROM public.cvm_cia_recompra_release r
        WHERE p_as_of IS NULL OR r.first_observed_at <= p_as_of
        ORDER BY r.first_observed_at DESC LIMIT 1
    ), states AS (
        SELECT DISTINCT ON (p.id_programa) p.id, p.id_programa, p.cnpj, r.first_observed_at
        FROM public.cvm_cia_recompra_programa p
        JOIN public.cvm_cia_recompra_release r ON r.id = p.release_id
        WHERE p.id_programa IN (SELECT x.id_programa FROM public.cvm_cia_recompra_programa x WHERE x.cnpj = p_cnpj)
          AND (p_as_of IS NULL OR r.first_observed_at <= p_as_of)
        ORDER BY p.id_programa, r.first_observed_at DESC
    )
    SELECT s.id, s.id_programa, s.first_observed_at,
           CASE WHEN EXISTS (SELECT FROM public.cvm_cia_recompra_absence a
                             WHERE a.release_id = l.id AND a.id_programa = s.id_programa) THEN 'not_listed'
                WHEN EXISTS (SELECT FROM public.cvm_cia_recompra_reject j
                             WHERE j.release_id = l.id AND j.id_programa = s.id_programa) THEN 'latest_held_back'
                ELSE 'listed' END
    FROM states s CROSS JOIN latest l
    WHERE s.cnpj = p_cnpj
$fn$;

CREATE OR REPLACE FUNCTION public.cia_recompra_programmes(p_cnpj TEXT, p_as_of TIMESTAMPTZ DEFAULT NULL)
RETURNS TABLE (
    programme_id INTEGER, company_name TEXT, operation TEXT, decided_on DATE, deadline DATE,
    source_state TEXT, status_as_filed TEXT,
    days_to_expiry INTEGER, deadline_status TEXT,
    authorised_shares NUMERIC, authorised_common NUMERIC, authorised_preferred NUMERIC,
    authorised_status TEXT, quantity_rows INTEGER,
    intermediaries BIGINT, intermediary_status TEXT,
    execution_status TEXT, observed_at TIMESTAMPTZ
)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    WITH states AS MATERIALIZED (
        SELECT * FROM public.cia_recompra_state(p_cnpj, p_as_of)
    ), quantities AS (
        SELECT q.version_id, sum(q.quantidade_operacao) AS total,
               sum(q.quantidade_operacao) FILTER (WHERE q.tipo_acao = 'ORDINÁRIAS') AS common,
               sum(q.quantidade_operacao) FILTER (WHERE q.tipo_acao = 'PREFERENCIAIS') AS preferred
        FROM states s JOIN public.cvm_cia_recompra_quantidade q ON q.version_id = s.version_id
        GROUP BY 1
    ), brokers AS (
        SELECT i.version_id, count(DISTINCT i.cnpj_intermediario) AS n,
               bool_or(i.cnpj_intermediario IS NULL) AS unresolved
        FROM states s JOIN public.cvm_cia_recompra_intermediario i ON i.version_id = s.version_id
        GROUP BY 1
    ), dated AS (
        SELECT s.*, p.nome_companhia, p.tipo_operacao, p.data_deliberacao, p.data_final_prazo, p.situacao,
               p.quantity_rows, d.today,
               CASE WHEN s.source_state <> 'listed' THEN s.source_state
                    WHEN p.data_final_prazo IS NULL THEN 'not_reported'
                    WHEN p.data_final_prazo < p.data_deliberacao THEN 'before_decision'
                    -- One published deadline is in the year 2286. The longest other is 9.2 years.
                    WHEN p.data_final_prazo > p.data_deliberacao + interval '10 years' THEN 'implausible'
                    WHEN p.data_final_prazo < d.today THEN 'passed'
                    ELSE 'open' END AS deadline_status
        FROM states s
        JOIN public.cvm_cia_recompra_programa p ON p.id = s.version_id
        CROSS JOIN (SELECT (coalesce(p_as_of, now()) AT TIME ZONE 'America/Sao_Paulo')::date AS today) d
    )
    SELECT s.programme_id, s.nome_companhia, s.tipo_operacao, s.data_deliberacao, s.data_final_prazo,
           s.source_state, s.situacao,
           CASE WHEN s.deadline_status = 'open' THEN s.data_final_prazo - s.today END, s.deadline_status,
           q.total, q.common, q.preferred,
           CASE WHEN q.version_id IS NULL THEN 'not_reported' ELSE 'reported' END, s.quantity_rows,
           CASE WHEN NOT b.unresolved THEN b.n END,
           CASE WHEN b.version_id IS NULL THEN 'not_reported'
                WHEN b.unresolved THEN 'unresolved_identifier' ELSE 'reported' END,
           'not_published_by_source'::text, s.observed_at
    FROM dated s
    LEFT JOIN quantities q ON q.version_id = s.version_id
    LEFT JOIN brokers b ON b.version_id = s.version_id
    WHERE api.assert_row_cap((SELECT count(*) FROM states), FALSE, 'cia_recompra_programmes')
    ORDER BY s.data_deliberacao DESC, s.programme_id DESC
$fn$;

-- One row per filed quantity line. The ticker is the code that the company's
-- registration form in force on the decision date lists for that share type and
-- class, with a trading period that covers that date. That form keeps no
-- observation history here, so with a cutoff no ticker is given.
CREATE OR REPLACE FUNCTION public.cia_recompra_quantities(p_cnpj TEXT, p_as_of TIMESTAMPTZ DEFAULT NULL)
RETURNS TABLE (
    programme_id INTEGER, decided_on DATE, source_state TEXT, share_type TEXT, share_class TEXT,
    authorised_shares NUMERIC, shares_outstanding_as_filed NUMERIC, relative_size_status TEXT,
    ticker TEXT, ticker_status TEXT
)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    WITH lines AS MATERIALIZED (
        SELECT s.programme_id, s.source_state, p.data_deliberacao, q.source_record, q.tipo_acao, q.classe_acao,
               q.quantidade_operacao, q.quantidade_circulacao
        FROM public.cia_recompra_state(p_cnpj, p_as_of) s
        JOIN public.cvm_cia_recompra_programa p ON p.id = s.version_id
        JOIN public.cvm_cia_recompra_quantidade q ON q.version_id = s.version_id
    )
    SELECT l.programme_id, l.data_deliberacao, l.source_state, l.tipo_acao, l.classe_acao,
           l.quantidade_operacao, nullif(l.quantidade_circulacao, 0),
           CASE WHEN coalesce(l.quantidade_circulacao, 0) = 0 THEN 'denominator_not_reported'
                ELSE 'denominator_not_dated' END,
           CASE WHEN p_as_of IS NULL AND t.codes = 1 THEN t.code END,
           CASE WHEN p_as_of IS NOT NULL THEN 'ticker_map_has_no_observation_history'
                WHEN f.data_refer IS NULL THEN 'no_registration_form_by_decision_date'
                WHEN t.codes = 1 THEN 'listed_on_decision_date'
                WHEN t.codes > 1 THEN 'several_codes'
                ELSE 'no_code_in_force_on_decision_date' END
    FROM lines l
    LEFT JOIN LATERAL (
        SELECT c.data_refer, c.versao FROM public.cia_ticker c
        WHERE c.cnpj_cia = p_cnpj AND c.data_refer <= l.data_deliberacao
        ORDER BY c.data_refer DESC, c.versao DESC NULLS LAST LIMIT 1
    ) f ON TRUE
    LEFT JOIN LATERAL (
        SELECT count(DISTINCT c.codneg) AS codes, min(c.codneg) AS code
        FROM public.cia_ticker c
        WHERE c.cnpj_cia = p_cnpj AND c.data_refer = f.data_refer AND c.versao IS NOT DISTINCT FROM f.versao
          AND c.mercado = 'Bolsa' AND c.codneg ~ '^[A-Z][A-Z0-9]{3}[0-9]{1,2}$'
          AND c.valor_mobiliario = CASE l.tipo_acao WHEN 'ORDINÁRIAS' THEN 'Ações Ordinárias'
                                                    ELSE 'Ações Preferenciais' END
          -- The programme writes class A as 'A' or 'PNA', the form as 'PNA'.
          AND c.sigla_classe IS NOT DISTINCT FROM
              CASE WHEN l.classe_acao ~ '^[A-H]$' THEN 'PN' || l.classe_acao ELSE l.classe_acao END
          AND c.dt_inicio_neg <= l.data_deliberacao
          AND (c.dt_fim_neg IS NULL OR c.dt_fim_neg >= l.data_deliberacao)
    ) t ON TRUE
    WHERE api.assert_row_cap((SELECT count(*) FROM lines), FALSE, 'cia_recompra_quantities')
    ORDER BY l.data_deliberacao DESC, l.programme_id DESC, l.source_record
$fn$;

-- What changed between two observed states of a programme, and when it left or
-- came back to the file. observed_at is when it was seen, not when it happened.
CREATE OR REPLACE FUNCTION public.cia_recompra_changes(p_cnpj TEXT, p_as_of TIMESTAMPTZ DEFAULT NULL)
RETURNS TABLE (
    observed_at TIMESTAMPTZ, programme_id INTEGER, event TEXT, changed TEXT[],
    authorised_before NUMERIC, authorised_after NUMERIC, authorised_change NUMERIC,
    deadline_before DATE, deadline_after DATE, status_before TEXT, status_after TEXT
)
LANGUAGE sql STABLE SET search_path = '' AS $fn$
    WITH releases AS (
        SELECT r.id, r.first_observed_at, lag(r.id) OVER (ORDER BY r.first_observed_at) AS prior
        FROM public.cvm_cia_recompra_release r
        WHERE p_as_of IS NULL OR r.first_observed_at <= p_as_of
    ), mine AS MATERIALIZED (
        SELECT s.programme_id FROM public.cia_recompra_state(p_cnpj, p_as_of) s
    ), quantities AS (
        SELECT q.version_id, sum(q.quantidade_operacao) AS total,
               array_agg(concat_ws('|', q.tipo_acao, coalesce(q.classe_acao, '-'), q.quantidade_operacao)
                         ORDER BY q.tipo_acao, q.classe_acao, q.quantidade_operacao) AS authorised,
               array_agg(concat_ws('|', q.tipo_acao, coalesce(q.classe_acao, '-'), q.quantidade_circulacao)
                         ORDER BY q.tipo_acao, q.classe_acao, q.quantidade_circulacao) AS outstanding
        FROM public.cvm_cia_recompra_quantidade q WHERE q.id_programa IN (SELECT m.programme_id FROM mine m)
        GROUP BY 1
    ), brokers AS (
        SELECT i.version_id, array_agg(i.row_hash ORDER BY i.row_hash) AS lines
        FROM public.cvm_cia_recompra_intermediario i WHERE i.id_programa IN (SELECT m.programme_id FROM mine m)
        GROUP BY 1
    ), versions AS (
        SELECT r.first_observed_at, p.*, q.total, q.authorised, q.outstanding, b.lines
        FROM public.cvm_cia_recompra_programa p
        JOIN releases r ON r.id = p.release_id
        LEFT JOIN quantities q ON q.version_id = p.id
        LEFT JOIN brokers b ON b.version_id = p.id
        WHERE p.id_programa IN (SELECT m.programme_id FROM mine m)
    ), paired AS (
        SELECT v.first_observed_at, v.id_programa, v.total, v.data_final_prazo, v.situacao,
               lag(v.id) OVER w AS prior_id, lag(v.total) OVER w AS prior_total,
               lag(v.data_final_prazo) OVER w AS prior_deadline, lag(v.situacao) OVER w AS prior_status,
               array_remove(ARRAY[
                   CASE WHEN v.authorised IS DISTINCT FROM lag(v.authorised) OVER w THEN 'authorised_quantity' END,
                   CASE WHEN v.data_final_prazo IS DISTINCT FROM lag(v.data_final_prazo) OVER w THEN 'deadline' END,
                   CASE WHEN v.situacao IS DISTINCT FROM lag(v.situacao) OVER w THEN 'status' END,
                   CASE WHEN v.lines IS DISTINCT FROM lag(v.lines) OVER w THEN 'intermediaries' END,
                   CASE WHEN v.outstanding IS DISTINCT FROM lag(v.outstanding) OVER w THEN 'shares_outstanding' END,
                   CASE WHEN v.data_deliberacao IS DISTINCT FROM lag(v.data_deliberacao) OVER w THEN 'decision_date' END,
                   CASE WHEN v.tipo_operacao IS DISTINCT FROM lag(v.tipo_operacao) OVER w THEN 'operation' END,
                   CASE WHEN (v.motivo, v.finalidade_compra) IS DISTINCT FROM
                             (lag(v.motivo) OVER w, lag(v.finalidade_compra) OVER w) THEN 'purpose' END,
                   CASE WHEN (v.cnpj, v.nome_companhia) IS DISTINCT FROM
                             (lag(v.cnpj) OVER w, lag(v.nome_companhia) OVER w) THEN 'company' END], NULL) AS changed
        FROM versions v WINDOW w AS (PARTITION BY v.id_programa ORDER BY v.first_observed_at)
    ), presence AS (
        SELECT r.first_observed_at, m.programme_id,
               EXISTS (SELECT FROM public.cvm_cia_recompra_absence a
                       WHERE a.release_id = r.id AND a.id_programa = m.programme_id) AS gone,
               EXISTS (SELECT FROM public.cvm_cia_recompra_absence a
                       WHERE a.release_id = r.prior AND a.id_programa = m.programme_id) AS was_gone
        FROM releases r CROSS JOIN mine m
    ), events AS MATERIALIZED (
        SELECT p.first_observed_at AS seen, p.id_programa AS programme,
               CASE WHEN p.prior_id IS NULL THEN 'first_observed' ELSE 'revised' END AS event,
               CASE WHEN p.prior_id IS NOT NULL THEN p.changed END AS changed,
               p.prior_total, p.total, p.prior_deadline, p.data_final_prazo, p.prior_status, p.situacao
        FROM paired p
        UNION ALL
        SELECT x.first_observed_at, x.programme_id, CASE WHEN x.gone THEN 'not_listed' ELSE 'listed_again' END,
               NULL, NULL, NULL, NULL, NULL, NULL, NULL
        FROM presence x WHERE x.gone <> x.was_gone
    )
    SELECT e.seen, e.programme, e.event, e.changed, e.prior_total, e.total, e.total - e.prior_total,
           e.prior_deadline, e.data_final_prazo, e.prior_status, e.situacao
    FROM events e
    WHERE api.assert_row_cap((SELECT count(*) FROM events), FALSE, 'cia_recompra_changes')
    ORDER BY e.seen, e.programme, e.event
$fn$;

COMMENT ON FUNCTION public.cia_recompra_programmes(TEXT, TIMESTAMPTZ) IS
    'Internal (#1526). One row per buyback programme of a company, last accepted state observed by p_as_of. authorised_shares is a ceiling summed from the quantity lines alone, across share types. It is not an execution. operation Venda is a disposal of treasury shares. source_state: listed, not_listed (left the file, not a cancellation) or latest_held_back (a newer state exists and could not be read, so this one is older). days_to_expiry is NULL unless deadline_status is open.';
COMMENT ON FUNCTION public.cia_recompra_changes(TEXT, TIMESTAMPTZ) IS
    'Internal (#1526). Observed revisions of the buyback programmes of a company. observed_at is when SILO saw the state, not when the company decided or announced it. A status that turns Encerrado follows the deadline and is no evidence of purchases.';

DO $grants$
DECLARE
    fn REGPROCEDURE;
    role_name TEXT;
BEGIN
    FOR fn IN SELECT p.oid::regprocedure FROM pg_proc p
              WHERE p.pronamespace = 'public'::regnamespace AND p.proname LIKE 'cia\_recompra\_%' LOOP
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

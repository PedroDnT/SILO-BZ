-- Verify the gateway role and close any old client access on every rebuild.
-- Each definition grants the gateway exactly its own operations in the same
-- transaction. Reconcile using those same declarations, never a client role.
-- Stale objects, overloads, write access and grant options cannot survive.
BEGIN;
SET LOCAL search_path = pg_catalog;

DO $gateway$
DECLARE
    gateway_oid OID;
    target record;
    -- BEGIN GENERATED grants (scripts/gen_gateway_grants.py)
    allowed_views CONSTANT text[] := ARRAY[
        'api.auctions',
        'api.bdrs',
        'api.cash_securities',
        'api.di_settlement',
        'api.equities',
        'api.fund_quotas',
        'api.funds',
        'api.investor_flow',
        'api.lending_participants',
        'api.lending_trades',
        'api.ptax_daily',
        'api.quotes',
        'api.reference_rate',
        'api.short_interest',
        'api.short_interest_by_sector',
        'api.units'
    ];
    allowed_functions CONSTANT text[] := ARRAY[
        'api.anbima_classes(text, text, text, date, date)',
        'api.balance_sheets(text, date, date, text, text, date)',
        'api.bank_financials(text, text, date, date)',
        'api.cash_flow_statements(text, date, date, text, text, date)',
        'api.catalog()',
        'api.class_return_distribution(text, text, date)',
        'api.company_events(text, date, date, text)',
        'api.company_financials(text, date, date, text, date, text)',
        'api.company_governance(text, text, date, date)',
        'api.coverage()',
        'api.credit_implied_rate(text, date, date)',
        'api.credit_market_history(text, date, date, timestamptz)',
        'api.credit_market_session_status(date, date, timestamptz)',
        'api.curve(text, date)',
        'api.curve_history(text, int, date, date)',
        'api.debt_issues(text, date, date)',
        'api.dividends(text, date, date)',
        'api.fidc_aging(text, date, date)',
        'api.fidc_cedentes(text, text, date, date, int)',
        'api.fidc_portfolio(text, text, date, date, int)',
        'api.fidc_sacados(text, date, date, int)',
        'api.fidc_tranches(text, date, date, text)',
        'api.fii_property_history(text, date, date)',
        'api.financial_statement_history(text, text, date, date, text, text)',
        'api.financials(text, text, date, date, text, text, date)',
        'api.focus_expectations(text, text, text, date, date)',
        'api.free_float(text, date, date)',
        'api.fund_debentures(text, text, date, date, int)',
        'api.fund_documents(text, date, date, text)',
        'api.fund_holdings(text, text, date, date, text, int)',
        'api.fund_investors(text, date, date)',
        'api.fund_nav(text, date, date, text, text)',
        'api.fund_performance(text)',
        'api.fund_profile(text)',
        'api.fund_restatement_diff(text, date, date, text, bigint)',
        'api.fund_restatements(text, date, date, text)',
        'api.fund_scorecard(text)',
        'api.future_curve(text, date)',
        'api.future_nth_series(text, integer, date, date)',
        'api.future_series(text, date, date)',
        'api.get_fidc_subordination_tracker(text[], date, date, timestamptz, boolean, integer)',
        'api.income_statements(text, date, date, text, text, date)',
        'api.index_history(text, date, date, text)',
        'api.inflation(text, text, date, date)',
        'api.inflation_items(int, text, date, date)',
        'api.insider_trades(text, date, date)',
        'api.lookup(text)',
        'api.macro_series(text, date, date)',
        'api.metric_coverage()',
        'api.my_tier()',
        'api.option_chain(text, date, date, int)',
        'api.option_exercises(text, date, date, int)',
        'api.option_history(text, date, date)',
        'api.panel(text[], text[], date, date, text, text, numeric, int, text)',
        'api.portfolio_credit_returns(text[], date, int[], text[])',
        'api.portfolio_debenture_returns(text[], date, numeric)',
        'api.portfolio_equivalents(text[], date)',
        'api.portfolio_fee_peers(text[], date)',
        'api.portfolio_fees(text[], date)',
        'api.portfolio_fund_terms(text[])',
        'api.portfolio_instruments(text[])',
        'api.portfolio_lookthrough(text[], date, int)',
        'api.portfolio_movement(text[], date)',
        'api.portfolio_resolve(text[], text[], numeric[], date[])',
        'api.ptax(text, date, date)',
        'api.quote_history(text, date, date, text, text, text[])',
        'api.quote_latest(text, text)',
        'api.rate_hit(text)',
        'api.research_universe()',
        'api.risk_decompose(text, date, date, text)',
        'api.rj_cases(text, date, date, integer)',
        'api.rj_listed_documents(text, date, date, text)',
        'api.screen_captive_vehicles(int, int, numeric)',
        'api.screen_delinquency_drivers(date, int, int, numeric, numeric, text)',
        'api.screen_dormant_funds(int, text, numeric)',
        'api.screen_dormant_trend(int, int)',
        'api.screen_evergreen_aging(int, numeric, numeric)',
        'api.screen_late_filers(int, date, int, int, text)',
        'api.screen_overdue_securit(numeric)',
        'api.screen_restatements(int, date, int, numeric, text)',
        'api.screen_silent_filers(int, int, text)',
        'api.screen_zombie_growth(date, numeric, numeric)',
        'api.search_funds(text, text, int)',
        'api.share_counts(text, date, date)',
        'api.signal_carveout_events(text, integer, integer)',
        'api.signal_forced_sellers(text, numeric, integer)',
        'api.signal_legal_fiscal_pulse(text, integer, integer)',
        'api.signal_mark_dispersion(text, numeric, integer, text)',
        'api.termo_history(text, date, date)',
        'api.trade_consolidated_history(text, date, date, text)',
        'api.treasury_direct(text, date, date, date)'
    ];
    -- END GENERATED grants
BEGIN
    SELECT oid INTO gateway_oid FROM pg_roles WHERE rolname = 'api_gateway';
    IF gateway_oid IS NULL THEN
        CREATE ROLE api_gateway NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOREPLICATION NOBYPASSRLS;
        gateway_oid := 'api_gateway'::regrole;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles
        WHERE oid = gateway_oid AND (
            rolcanlogin OR rolinherit OR rolsuper OR rolcreatedb
            OR rolcreaterole OR rolreplication OR rolbypassrls
        )
    ) OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member = gateway_oid) THEN
        RAISE EXCEPTION 'api_gateway must be a restricted NOLOGIN role without role memberships';
    END IF;

    -- Match the anonymous statement budget. api.rate_hit writes its own
    -- counter through SECURITY DEFINER, so the transaction stays writable.
    ALTER ROLE api_gateway SET statement_timeout = '3s';
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticator') THEN
        GRANT api_gateway TO authenticator;
    END IF;

    REVOKE ALL ON ALL TABLES IN SCHEMA api FROM PUBLIC, anon, authenticated;
    REVOKE ALL ON ALL ROUTINES IN SCHEMA api FROM PUBLIC, anon, authenticated;
    REVOKE ALL ON SCHEMA api FROM PUBLIC, anon, authenticated;
    GRANT USAGE ON SCHEMA api TO api_gateway;
    REVOKE CREATE ON SCHEMA api FROM api_gateway;
    REVOKE GRANT OPTION FOR USAGE ON SCHEMA api FROM api_gateway;
    -- Reset and restore in one transaction. Only existing definitions qualify.
    -- Later files (e.g. 56 on a fresh database) grant in their own transaction.
    REVOKE ALL ON ALL ROUTINES IN SCHEMA api FROM api_gateway;
    REVOKE ALL ON ALL TABLES IN SCHEMA api FROM api_gateway;
    FOR target IN
        SELECT p.oid::regprocedure AS signature
        FROM pg_proc p
        WHERE p.pronamespace = 'api'::regnamespace AND p.prokind = 'f'
          AND p.oid IN (SELECT to_regprocedure(name) FROM unnest(allowed_functions) AS a(name))
    LOOP
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO api_gateway', target.signature);
    END LOOP;
    FOR target IN
        SELECT c.oid::regclass AS relation
        FROM pg_class c
        WHERE c.relnamespace = 'api'::regnamespace AND c.relkind IN ('v', 'm')
          AND c.oid IN (SELECT to_regclass(name) FROM unnest(allowed_views) AS a(name))
    LOOP
        EXECUTE format('GRANT SELECT ON TABLE %s TO api_gateway', target.relation);
    END LOOP;

    IF has_schema_privilege('anon', 'api', 'USAGE') OR has_schema_privilege('authenticated', 'api', 'USAGE') THEN
        RAISE EXCEPTION 'Direct client access to schema api must remain disabled';
    END IF;
END;
$gateway$;

COMMENT ON ROLE api_gateway IS
    'Restricted PostgREST role for all silo-api tiers. Only the gateway supplies verified identities.';

-- PostgREST caches the per-role statement timeout. Deliver after commit.
NOTIFY pgrst, 'reload config';

COMMIT;

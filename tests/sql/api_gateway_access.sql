-- Disposable Postgres test. CI creates the PostgREST authenticator before
-- applying the analytical layer. The fixture and counter stay in this transaction.
-- Simulate a leftover object, a removed overload of a live function and a
-- missing live grant before the standalone reconciliation. Disposable DB only.
CREATE VIEW api.retired_gateway_test AS SELECT 1 AS id;
CREATE FUNCTION api.my_tier(integer) RETURNS int LANGUAGE sql AS 'SELECT $1';
GRANT SELECT ON api.retired_gateway_test TO api_gateway;
GRANT EXECUTE ON FUNCTION api.my_tier(integer) TO api_gateway;
GRANT INSERT, SELECT ON api.quotes TO api_gateway WITH GRANT OPTION;
REVOKE EXECUTE ON FUNCTION api.my_tier() FROM api_gateway;
\ir ../../src/store/analytical/54_api_gateway_access.sql
DO $$
BEGIN
    ASSERT NOT has_table_privilege('api_gateway', 'api.retired_gateway_test', 'SELECT');
    ASSERT NOT has_function_privilege('api_gateway', 'api.my_tier(integer)', 'EXECUTE');
    ASSERT has_function_privilege('api_gateway', 'api.my_tier()', 'EXECUTE');
    ASSERT has_table_privilege('api_gateway', 'api.quotes', 'SELECT');
    ASSERT NOT has_table_privilege('api_gateway', 'api.quotes', 'SELECT WITH GRANT OPTION');
END $$;
DROP VIEW api.retired_gateway_test;
DROP FUNCTION api.my_tier(integer);

BEGIN;

INSERT INTO public.b3_cotahist (
    codneg, trade_date, tpmerc, codbdi, especi, preco_fechamento, fator_cotacao, isin, raw
) VALUES ('GWTC3', '2024-08-01', '010', '02', 'ON', 12.34, 1, 'BRGWTACNOR1', '{}');

INSERT INTO public.api_user_tier (user_id, tier)
VALUES ('00000000-0000-4000-8000-000000000002', 'pro');

DO $$
BEGIN
    ASSERT NOT has_function_privilege('api_gateway', 'api.gateway_user_id()', 'EXECUTE');
    ASSERT has_schema_privilege('api_gateway', 'api', 'USAGE');
    ASSERT NOT has_schema_privilege('api_gateway', 'api', 'CREATE');
    -- API v1 is retired (#1065): anon holds nothing in schema api, directly or
    -- through PUBLIC. Signed-in users also need the gateway.
    ASSERT NOT has_schema_privilege('anon', 'api', 'USAGE');
    ASSERT NOT EXISTS (
        SELECT 1 FROM pg_proc p, LATERAL aclexplode(p.proacl) a
        WHERE p.pronamespace = 'api'::regnamespace AND a.grantee = 'anon'::regrole
    );
    ASSERT NOT EXISTS (
        SELECT 1 FROM pg_class c, LATERAL aclexplode(c.relacl) a
        WHERE c.relnamespace = 'api'::regnamespace AND a.grantee = 'anon'::regrole
    );
    ASSERT NOT has_schema_privilege('authenticated', 'api', 'USAGE');
    ASSERT NOT EXISTS (
        SELECT FROM pg_proc WHERE pronamespace = 'api'::regnamespace
            AND (has_function_privilege('authenticated', oid, 'EXECUTE')
                 OR has_function_privilege('anon', oid, 'EXECUTE'))
    );
    ASSERT NOT EXISTS (
        SELECT FROM pg_class WHERE relnamespace = 'api'::regnamespace AND relkind IN ('v','m','r')
            AND (has_table_privilege('authenticated', oid, 'SELECT')
                 OR has_table_privilege('anon', oid, 'SELECT'))
    );
    ASSERT NOT has_table_privilege('api_gateway', 'api.quotes', 'INSERT,UPDATE,DELETE');
    ASSERT NOT has_table_privilege('api_gateway', 'public.b3_cotahist', 'SELECT');
    ASSERT NOT has_function_privilege(
        'api_gateway', 'api.assert_close_adj(text,text,text,date,date)', 'EXECUTE'
    );
    -- PostgREST must start these non-public reads with their old 8s budget.
    ASSERT NOT EXISTS (
        SELECT name FROM unnest(ARRAY[
            'anbima_classes', 'class_return_distribution',
            'credit_implied_rate', 'credit_market_history',
            'credit_market_session_status', 'get_fidc_subordination_tracker',
            'portfolio_credit_returns', 'portfolio_debenture_returns',
            'portfolio_equivalents', 'portfolio_fee_peers',
            'portfolio_fees', 'portfolio_fund_terms',
            'portfolio_instruments', 'portfolio_lookthrough',
            'portfolio_movement', 'portfolio_resolve',
            'screen_captive_vehicles', 'screen_delinquency_drivers',
            'screen_dormant_funds', 'screen_dormant_trend',
            'screen_evergreen_aging', 'screen_late_filers',
            'screen_overdue_securit', 'screen_restatements',
            'screen_silent_filers', 'screen_zombie_growth',
            'signal_carveout_events', 'signal_forced_sellers',
            'signal_mark_dispersion'
        ]) AS required(name)
        EXCEPT
        SELECT proname::text FROM pg_proc
        WHERE pronamespace = 'api'::regnamespace AND 'statement_timeout=8s' = ANY(proconfig)
          AND has_function_privilege('api_gateway', oid, 'EXECUTE')
    );
    ASSERT EXISTS (
        SELECT 1 FROM pg_db_role_setting
        WHERE setrole = 'api_gateway'::regrole AND setdatabase = 0
          AND 'statement_timeout=3s' = ANY(setconfig)
    );

    PERFORM set_config('request.jwt.claims', '{"role":"api_gateway"}', true);
    PERFORM set_config('request.headers', '{"x-silo-user-id":"00000000-0000-4000-8000-000000000002"}', true);
    ASSERT api.gateway_user_id() IS NULL, 'role must match the gateway claim';
    PERFORM set_config('request.headers', '{}', true);
    ASSERT api.caller_tier() = 'anon', 'the internal gateway role must keep anonymous SQL limits';
END $$;

SET LOCAL SESSION AUTHORIZATION authenticator;
SET LOCAL ROLE api_gateway;

DO $$
BEGIN
    ASSERT session_user = 'authenticator' AND current_user = 'api_gateway';
    ASSERT jsonb_typeof(api.catalog()::jsonb) = 'object';
    ASSERT (SELECT close FROM api.quotes WHERE ticker = 'GWTC3' AND trade_date = '2024-08-01') = 12.34;
    ASSERT api.my_tier() = 'anonymous';
    ASSERT api.rate_hit('ip:192.0.2.42') = 1;
    ASSERT api.rate_hit('ip:192.0.2.42') = 2;
    PERFORM set_config('request.headers', '{"x-silo-user-id":"bad-id"}', true);
    ASSERT api.my_tier() = 'anonymous';
    PERFORM set_config('request.headers', '{"x-silo-user-id":"00000000-0000-4000-8000-000000000001"}', true);
    ASSERT api.my_tier() = 'signed_in';
    ASSERT api.rate_hit() = 1;
    ASSERT api.rate_hit('ip:192.0.2.42') = 2;
    PERFORM set_config('request.headers', '{"x-silo-user-id":"00000000-0000-4000-8000-000000000002"}', true);
    ASSERT api.my_tier() = 'pro';
    ASSERT api.rate_hit() = 1;
    PERFORM set_config('request.jwt.claims', '{"role":"anon"}', true);
    ASSERT api.my_tier() = 'anonymous', 'claimed role must match';
    PERFORM set_config('request.jwt.claims', '{"role":"api_gateway","sub":null}', true);
    ASSERT api.my_tier() = 'anonymous', 'gateway JWT must be subjectless';
END $$;

ROLLBACK;

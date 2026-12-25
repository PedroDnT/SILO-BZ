-- Disposable Postgres test. CI creates the PostgREST authenticator before
-- applying the analytical layer. The fixture and counter stay in this transaction.
BEGIN;

CREATE SCHEMA auth;
CREATE FUNCTION auth.uid() RETURNS uuid
LANGUAGE sql STABLE
AS $$
    SELECT (current_setting('request.jwt.claims', true)::jsonb ->> 'sub')::uuid;
$$;

INSERT INTO public.b3_cotahist (
    codneg, trade_date, tpmerc, codbdi, especi, preco_fechamento, fator_cotacao, isin, raw
) VALUES ('GWTC3', '2024-08-01', '010', '02', 'ON', 12.34, 1, 'BRGWTACNOR1', '{}');

DO $$
BEGIN
    ASSERT has_schema_privilege('api_gateway', 'api', 'USAGE');
    ASSERT NOT has_schema_privilege('api_gateway', 'api', 'CREATE');
    -- API v1 is retired (#1065): anon holds nothing in schema api, directly or
    -- through PUBLIC, and a signed-in caller keeps the schema.
    ASSERT NOT has_schema_privilege('anon', 'api', 'USAGE');
    ASSERT NOT EXISTS (
        SELECT 1 FROM pg_proc p, LATERAL aclexplode(p.proacl) a
        WHERE p.pronamespace = 'api'::regnamespace AND a.grantee = 'anon'::regrole
    );
    ASSERT NOT EXISTS (
        SELECT 1 FROM pg_class c, LATERAL aclexplode(c.relacl) a
        WHERE c.relnamespace = 'api'::regnamespace AND a.grantee = 'anon'::regrole
    );
    ASSERT has_schema_privilege('authenticated', 'api', 'USAGE');
    ASSERT has_function_privilege('authenticated', 'api.my_tier()', 'EXECUTE');
    ASSERT NOT has_table_privilege('api_gateway', 'api.quotes', 'INSERT,UPDATE,DELETE');
    ASSERT NOT has_table_privilege('api_gateway', 'public.b3_cotahist', 'SELECT');
    ASSERT NOT has_function_privilege(
        'api_gateway', 'api.assert_close_adj(text,text,text,date,date)', 'EXECUTE'
    );
    ASSERT EXISTS (
        SELECT 1 FROM pg_db_role_setting
        WHERE setrole = 'api_gateway'::regrole AND setdatabase = 0
          AND 'statement_timeout=3s' = ANY(setconfig)
    );

    PERFORM set_config('request.jwt.claims', '{"role":"api_gateway"}', true);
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
END $$;

ROLLBACK;

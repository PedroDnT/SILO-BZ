-- Verify the gateway role and close any old client access on every rebuild.
-- Each definition grants the gateway exactly its own operations in the same
-- transaction. Do not copy grants from a client role. CI compares the actual
-- gateway privileges with the checked-in internal OpenAPI contract.
BEGIN;
SET LOCAL search_path = pg_catalog;

DO $gateway$
DECLARE
    gateway_oid OID;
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
    REVOKE GRANT OPTION FOR EXECUTE ON ALL ROUTINES IN SCHEMA api FROM api_gateway;
    REVOKE GRANT OPTION FOR SELECT ON ALL TABLES IN SCHEMA api FROM api_gateway;
    REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA api FROM api_gateway;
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

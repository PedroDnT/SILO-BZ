-- Prepare and validate the dedicated role before any API file can grant it
-- access. Keep the role checks aligned with the standalone reconciliation
-- in 54_api_gateway_access.sql.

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
END;
$gateway$;

COMMIT;

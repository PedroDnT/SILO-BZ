-- Dedicated PostgREST role for anonymous v2 gateway calls (#1065).
-- Reconcile after the analytical apply or when repairing a deployed database.
-- Definition files publish gateway grants in their own transactions. This file
-- reconciles them against the direct authenticated grants: anon, the old
-- reference, holds nothing in schema api since API v1 was retired (#1065).
-- Keep the role checks aligned with 00_api_gateway_role.sql.
-- Signed-in requests still use their authenticated JWT and existing grants.

BEGIN;
SET LOCAL search_path = pg_catalog;

DO $gateway$
DECLARE
    gateway_oid OID;
    source_oid OID := 'authenticated'::regrole;
    target RECORD;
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

    -- API v1 is retired: a database that still has the old grants loses them.
    REVOKE ALL ON ALL TABLES IN SCHEMA api FROM anon;
    REVOKE ALL ON ALL ROUTINES IN SCHEMA api FROM anon;
    REVOKE ALL ON SCHEMA api FROM anon;

    GRANT USAGE ON SCHEMA api TO api_gateway;
    REVOKE CREATE ON SCHEMA api FROM api_gateway;
    REVOKE GRANT OPTION FOR USAGE ON SCHEMA api FROM api_gateway;

    FOR target IN
        SELECT p.oid::regprocedure AS signature, acl.*
        FROM pg_proc AS p
        JOIN pg_namespace AS n ON n.oid = p.pronamespace
        CROSS JOIN LATERAL (
            SELECT
                count(*) FILTER (WHERE grantee = source_oid) > 0 AS source_execute,
                count(*) FILTER (WHERE grantee = gateway_oid) > 0 AS gateway_execute,
                count(*) FILTER (WHERE grantee = gateway_oid AND is_grantable) > 0 AS gateway_grantable
            FROM aclexplode(p.proacl)
            WHERE privilege_type = 'EXECUTE'
        ) AS acl
        WHERE n.nspname = 'api' AND (acl.source_execute OR acl.gateway_execute)
          AND p.prokind = 'f'
    LOOP
        IF NOT target.source_execute THEN
            EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM api_gateway', target.signature);
        ELSIF target.gateway_grantable THEN
            EXECUTE format(
                'REVOKE GRANT OPTION FOR EXECUTE ON FUNCTION %s FROM api_gateway', target.signature
            );
        ELSIF NOT target.gateway_execute THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO api_gateway', target.signature);
        END IF;
    END LOOP;

    FOR target IN
        SELECT c.oid::regclass AS relation, acl.gateway_granted, acl.gateway_excess,
               c.relkind IN ('v', 'm') AND acl.source_select AS allow_select
        FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        CROSS JOIN LATERAL (
            SELECT
                count(*) FILTER (WHERE grantee = source_oid AND privilege_type = 'SELECT') > 0 AS source_select,
                count(*) FILTER (WHERE grantee = gateway_oid) > 0 AS gateway_granted,
                count(*) FILTER (
                    WHERE grantee = gateway_oid AND (privilege_type <> 'SELECT' OR is_grantable)
                ) > 0 AS gateway_excess
            FROM aclexplode(c.relacl)
        ) AS acl
        WHERE n.nspname = 'api' AND c.relkind IN ('r', 'p', 'f', 'v', 'm')
          AND (acl.source_select OR acl.gateway_granted)
    LOOP
        IF target.gateway_granted AND (NOT target.allow_select OR target.gateway_excess) THEN
            EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE %s FROM api_gateway', target.relation);
        END IF;
        IF target.allow_select AND (NOT target.gateway_granted OR target.gateway_excess) THEN
            EXECUTE format('GRANT SELECT ON TABLE %s TO api_gateway', target.relation);
        END IF;
    END LOOP;
END;
$gateway$;

COMMENT ON ROLE api_gateway IS
    'Dedicated PostgREST role for anonymous silo-api requests. api grants are synchronized by 54_api_gateway_access.sql.';

-- PostgREST caches the per-role statement timeout. Deliver after commit.
NOTIFY pgrst, 'reload config';

COMMIT;

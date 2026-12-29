-- #1052 and #1065. Apply only after deploying both gateway bundles.
BEGIN;
-- After the gateway verifies Auth sessions, client roles no longer need
-- direct access. Leave the shared public schema and internal readers alone.
DO $retire_direct_api$
BEGIN
    IF to_regnamespace('api') IS NOT NULL
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'api_gateway')
           OR to_regprocedure('api.gateway_user_id()') IS NULL THEN
            RAISE EXCEPTION 'Apply the gateway identity helpers before retiring direct signed access';
        END IF;
        REVOKE ALL ON ALL TABLES IN SCHEMA api FROM PUBLIC, authenticated;
        REVOKE ALL ON ALL ROUTINES IN SCHEMA api FROM PUBLIC, authenticated;
        REVOKE ALL ON SCHEMA api FROM PUBLIC, authenticated;
    END IF;
END
$retire_direct_api$;
NOTIFY pgrst, 'reload schema';
COMMIT;

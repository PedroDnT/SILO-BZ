-- Retire API v1 (#1065, owner decisions 2026-11-03 and 2026-12-25): the public
-- anon role loses schema api, so a caller can no longer skip the v2 gateway.
--
-- authenticated keeps its grants: the gateway forwards a signed-in caller's own
-- JWT to PostgREST. api_gateway (anonymous v2 calls) keeps its direct grants;
-- analytical/54 reconciles them against authenticated. Do not add anon back.
--
-- "100" sorts between 10 and 11. That is safe: on a fresh database schema api
-- does not exist yet and this does nothing; on a live one it revokes at once.
-- Idempotent: every ingest run replays it.
BEGIN;

DO $retire_v1$
BEGIN
    IF to_regnamespace('api') IS NOT NULL
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA api FROM anon;
        REVOKE ALL ON ALL ROUTINES IN SCHEMA api FROM anon;
        REVOKE ALL ON SCHEMA api FROM anon;
    END IF;
END
$retire_v1$;

COMMIT;

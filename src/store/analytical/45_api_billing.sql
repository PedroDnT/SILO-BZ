-- =============================================================================
-- 45_api_billing.sql
-- api.billing_apply(...): a Stripe subscription event, applied to the Pro tier
-- (migration 90; subscriptions for people, owner request 2026-11-26).
--
-- The silo-billing Edge Function verifies the Stripe signature on each
-- customer.subscription.* event, then calls this with the service role.
--
-- ORDER. Stripe does not deliver events in order and retries them. Each row of
-- api_billing_subscription keeps event_at, the Stripe `created` time of the
-- event that set it; an event older than the stored one changes nothing. So a
-- late 'active' event cannot bring back Pro after a cancellation.
--
-- SEVERAL SUBSCRIPTIONS. A user may hold more than one. After the upsert the
-- user's Pro row follows ALL their subscriptions:
--   any subscription active or trialing -> a 'stripe' Pro row in api_user_tier,
--                                          unless the user already has a row
--                                          (a 'manual' row stays as it is);
--   none                                -> deletes the user's 'stripe' row only.
-- A 'manual' row is never deleted here. A per-user advisory lock makes two
-- events for one user apply one after the other.
-- Returns the user's tier after the call: 'pro' or 'signed_in'.
--
-- An event for a subscription already held by another user is refused (22023):
-- one subscription grants one user.
--
-- PRIVILEGES. SECURITY DEFINER, empty search_path, EXECUTE for service_role
-- only: not anon, authenticated or silo_api, so it publishes nothing
-- (serve/endpoint_manifest.py) and no caller can grant itself Pro.
-- =============================================================================

BEGIN;

DO $guard$
BEGIN
    IF to_regclass('public.api_billing_subscription') IS NULL THEN
        RAISE EXCEPTION '45_api_billing.sql needs public.api_billing_subscription (migration 90); apply the schema first';
    END IF;
END
$guard$;

CREATE OR REPLACE FUNCTION api.billing_apply(
    p_user_id         UUID,
    p_customer_id     TEXT,
    p_subscription_id TEXT,
    p_status          TEXT,
    p_event_at        TIMESTAMPTZ,
    p_period_end      TIMESTAMPTZ DEFAULT NULL
)
RETURNS TEXT
LANGUAGE plpgsql
VOLATILE
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE
    v_owner UUID;
BEGIN
    IF p_user_id IS NULL OR p_customer_id IS NULL OR p_subscription_id IS NULL
       OR p_status IS NULL OR p_event_at IS NULL THEN
        RAISE EXCEPTION 'billing_apply: user, customer, subscription, status and event time are required'
            USING ERRCODE = '22023';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('billing:' || p_user_id::text));

    SELECT s.user_id INTO v_owner
      FROM public.api_billing_subscription s
     WHERE s.stripe_subscription_id = p_subscription_id;
    IF v_owner IS NOT NULL AND v_owner <> p_user_id THEN
        RAISE EXCEPTION 'billing_apply: subscription % belongs to another user', p_subscription_id
            USING ERRCODE = '22023';
    END IF;

    INSERT INTO public.api_billing_subscription AS s
           (user_id, stripe_customer_id, stripe_subscription_id, status, current_period_end, event_at, updated_at)
    VALUES (p_user_id, p_customer_id, p_subscription_id, p_status, p_period_end, p_event_at, now())
    ON CONFLICT ON CONSTRAINT uq_api_billing_subscription_sub DO UPDATE
       SET stripe_customer_id = EXCLUDED.stripe_customer_id,
           status             = EXCLUDED.status,
           current_period_end = EXCLUDED.current_period_end,
           event_at           = EXCLUDED.event_at,
           updated_at         = now()
     WHERE s.event_at <= EXCLUDED.event_at;

    IF EXISTS (SELECT 1 FROM public.api_billing_subscription s
                WHERE s.user_id = p_user_id AND s.status IN ('active', 'trialing')) THEN
        INSERT INTO public.api_user_tier (user_id, tier, note, source)
        VALUES (p_user_id, 'pro', 'stripe ' || p_subscription_id, 'stripe')
        ON CONFLICT ON CONSTRAINT uq_api_user_tier DO NOTHING;
    ELSE
        DELETE FROM public.api_user_tier t
         WHERE t.user_id = p_user_id AND t.source = 'stripe';
    END IF;

    IF EXISTS (SELECT 1 FROM public.api_user_tier t WHERE t.user_id = p_user_id AND t.tier = 'pro') THEN
        RETURN 'pro';
    END IF;
    RETURN 'signed_in';
END;
$fn$;

COMMENT ON FUNCTION api.billing_apply(UUID, TEXT, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ) IS
    'Applies one Stripe subscription event to the Pro tier (migration 90): an event older than the stored one changes nothing; a stripe Pro row exists while any of the user''s subscriptions is active or trialing; a manual row is never touched. service_role only (silo-billing webhook).';
REVOKE ALL ON FUNCTION api.billing_apply(UUID, TEXT, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        -- service_role has no USAGE on schema api otherwise (checked 2026-11-30).
        GRANT USAGE ON SCHEMA api TO service_role;
        GRANT EXECUTE ON FUNCTION api.billing_apply(UUID, TEXT, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ) TO service_role;
    END IF;
END
$grants$;

COMMIT;

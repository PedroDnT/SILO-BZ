-- api.billing_apply (45_api_billing.sql, migration 90), executed on synthetic
-- users: out-of-order events, two subscriptions for one user, a manual Pro row
-- that billing never touches, a subscription that belongs to another user, and
-- no client grant. Rolls back all rows.
BEGIN;

DO $test$
DECLARE
    a UUID := 'aaaaaaaa-0000-4000-8000-00000000000a';  -- Stripe user
    m UUID := 'bbbbbbbb-0000-4000-8000-00000000000b';  -- manual Pro user
    t0 TIMESTAMPTZ := '2026-11-30 10:00:00-03';
    r TEXT;
BEGIN
    -- 1. active -> Pro, source stripe.
    r := api.billing_apply(a, 'cus_a', 'sub_a1', 'active', t0);
    ASSERT r = 'pro', 'active must grant pro';
    ASSERT (SELECT source FROM api_user_tier WHERE user_id = a) = 'stripe', 'row must be stripe';

    -- 2. canceled (newer) -> Pro removed.
    r := api.billing_apply(a, 'cus_a', 'sub_a1', 'canceled', t0 + interval '2 min');
    ASSERT r = 'signed_in', 'a newer cancel must remove pro';

    -- 3. A late, OLDER active event arrives after the cancel: nothing changes.
    r := api.billing_apply(a, 'cus_a', 'sub_a1', 'active', t0 + interval '1 min');
    ASSERT r = 'signed_in', 'an older active event must not bring pro back';
    ASSERT (SELECT status FROM api_billing_subscription WHERE stripe_subscription_id = 'sub_a1') = 'canceled',
        'the stored status must stay the newest';

    -- 4. Two subscriptions: one active keeps Pro while the other is canceled.
    r := api.billing_apply(a, 'cus_a', 'sub_a2', 'active', t0 + interval '3 min');
    ASSERT r = 'pro', 'a second active subscription must grant pro';
    r := api.billing_apply(a, 'cus_a', 'sub_a3', 'trialing', t0 + interval '4 min');
    r := api.billing_apply(a, 'cus_a', 'sub_a3', 'canceled', t0 + interval '5 min');
    ASSERT r = 'pro', 'canceling one of two paid subscriptions must keep pro';
    r := api.billing_apply(a, 'cus_a', 'sub_a2', 'past_due', t0 + interval '6 min');
    ASSERT r = 'signed_in', 'no active subscription left must remove pro';

    -- 5. A manual Pro row is never touched.
    INSERT INTO api_user_tier (user_id, tier, note) VALUES (m, 'pro', 'owner');
    r := api.billing_apply(m, 'cus_m', 'sub_m1', 'active', t0);
    r := api.billing_apply(m, 'cus_m', 'sub_m1', 'canceled', t0 + interval '1 min');
    ASSERT r = 'pro', 'a manual pro row must survive a cancel';
    ASSERT (SELECT source FROM api_user_tier WHERE user_id = m) = 'manual', 'the manual row must stay manual';

    -- 6. A subscription that belongs to another user is refused.
    BEGIN
        PERFORM api.billing_apply(m, 'cus_m', 'sub_a1', 'active', t0 + interval '9 min');
        RAISE EXCEPTION 'another user''s subscription was accepted';
    EXCEPTION WHEN sqlstate '22023' THEN NULL;
    END;

    -- 7. Missing event time is refused.
    BEGIN
        PERFORM api.billing_apply(a, 'cus_a', 'sub_a1', 'active', NULL);
        RAISE EXCEPTION 'a NULL event time was accepted';
    EXCEPTION WHEN sqlstate '22023' THEN NULL;
    END;

    -- 8. No client role may call it or read the table.
    IF EXISTS (SELECT 1 FROM unnest(ARRAY['anon', 'authenticated']) AS x(role_name)
                WHERE has_function_privilege(x.role_name,
                        'api.billing_apply(uuid, text, text, text, timestamptz, timestamptz)', 'EXECUTE')
                   OR has_table_privilege(x.role_name, 'public.api_billing_subscription', 'SELECT')) THEN
        RAISE EXCEPTION 'billing exposed to a client role';
    END IF;

    RAISE NOTICE 'billing_apply OK';
END
$test$;

ROLLBACK;

-- 90_api_billing.sql
-- Subscriptions for people (owner request 2026-11-26; test mode first).
-- A Stripe subscription grants the Pro tier through api.billing_apply()
-- (analytical/45_api_billing.sql), which the silo-billing Edge Function calls
-- with the service role from its webhook. Nothing else writes here.
--
-- api_user_tier.source: 'manual' for the rows the owner inserts by hand (every
-- existing row), 'stripe' for rows a subscription made. A cancelled or unpaid
-- subscription deletes only its own 'stripe' row, never a 'manual' one.
-- api_billing_subscription: one row per Stripe subscription (a user may hold
-- several), its Stripe ids, last status and the Stripe time of the event that
-- set it (event_at). Stripe does not deliver events in order, so an older
-- event never overwrites a newer one. Private like api_user_tier: RLS on, no
-- policy, no client grant.
-- Idempotent: IF NOT EXISTS throughout.

BEGIN;

ALTER TABLE api_user_tier
    ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'manual'
        CHECK (source IN ('manual', 'stripe'));

CREATE TABLE IF NOT EXISTS api_billing_subscription (
    user_id                UUID        NOT NULL,
    stripe_customer_id     TEXT        NOT NULL CHECK (stripe_customer_id ~ '^cus_'),
    stripe_subscription_id TEXT        NOT NULL CHECK (stripe_subscription_id ~ '^sub_'),
    status                 TEXT        NOT NULL,
    current_period_end     TIMESTAMPTZ,
    event_at               TIMESTAMPTZ NOT NULL,
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_api_billing_subscription_sub UNIQUE (stripe_subscription_id)
);
CREATE INDEX IF NOT EXISTS ix_api_billing_subscription_user
    ON api_billing_subscription (user_id);
COMMENT ON TABLE api_billing_subscription IS
    'Stripe subscriptions (migration 90): one row per Stripe subscription (a user may hold several), written only by api.billing_apply() from the silo-billing webhook. Private: no client grant.';

DO $fk$
BEGIN
    IF to_regclass('auth.users') IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conname = 'fk_api_billing_subscription_user'
                          AND conrelid = 'public.api_billing_subscription'::regclass) THEN
        ALTER TABLE api_billing_subscription
            ADD CONSTRAINT fk_api_billing_subscription_user
            FOREIGN KEY (user_id) REFERENCES auth.users (id) ON DELETE CASCADE;
    END IF;
END
$fk$;

ALTER TABLE api_billing_subscription ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON api_billing_subscription FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON api_billing_subscription FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;

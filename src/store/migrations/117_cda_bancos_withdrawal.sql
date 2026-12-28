-- #1527. One separately approved withdrawal per release. Keep the original
-- receipt, observation time and positions available at earlier cutoffs.
CREATE TABLE IF NOT EXISTS public.cvm_fi_cda_bancos_withdrawal (
    release_id BIGINT NOT NULL,
    period DATE NOT NULL,
    withdrawn_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    reason TEXT NOT NULL CHECK (reason ~ '[^[:space:]]'),
    approval_id UUID NOT NULL,
    CONSTRAINT fk_bancos_withdrawal_release FOREIGN KEY (release_id, period)
        REFERENCES public.cvm_fi_cda_bancos_release (id, period),
    CONSTRAINT uq_bancos_withdrawal UNIQUE (release_id),
    CONSTRAINT uq_bancos_withdrawal_approval UNIQUE (approval_id)
);
ALTER TABLE public.cvm_fi_cda_bancos_withdrawal ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.cvm_fi_cda_bancos_withdrawal FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.cvm_fi_cda_bancos_withdrawal FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

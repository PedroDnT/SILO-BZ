-- apply_analytical.sh runs this only after every numbered reader file succeeds.
-- On later runs, the catalog probe avoids requesting a table lock.
DO $enable$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint
        WHERE conrelid = 'public.bacen_sgs'::regclass
          AND conname = 'uq_bacen_sgs'
    ) THEN
        PERFORM pg_catalog.set_config('lock_timeout', '5s', TRUE);
        ALTER TABLE public.bacen_sgs DROP CONSTRAINT IF EXISTS uq_bacen_sgs;
    END IF;
END
$enable$;

-- Preserve existing capture vintages and record absence only on newly verified captures.
BEGIN;

ALTER TABLE public.b3_credit_capture
    ADD COLUMN IF NOT EXISTS debenture_gap_dates JSONB
    CONSTRAINT ck_credit_capture_debenture_gap_dates CHECK (
        debenture_gap_dates IS NULL OR (
            status = 'complete' AND jsonb_typeof(debenture_gap_dates) = 'array'
            AND delivered_dates @> debenture_gap_dates
        )
    );

COMMENT ON COLUMN public.b3_credit_capture.debenture_gap_dates IS
    'Delivered ISO dates with no DEB rows in the source publication. An empty array confirms no gap in this capture. NULL means the classification was not recorded or the capture is incomplete.';

COMMIT;

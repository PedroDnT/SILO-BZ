-- Historical receipts default to false; the ingest marks a parsed compact price table explicitly.
-- The canonical runner applies schema.sql before the lexical migration list, so the capture table exists.
BEGIN;

ALTER TABLE public.anbima_debenture_capture
    ADD COLUMN IF NOT EXISTS compact_prices BOOLEAN NOT NULL DEFAULT false;

COMMIT;

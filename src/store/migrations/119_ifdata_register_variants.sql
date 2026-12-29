-- Preserve all entries for a repeated register key without multiplying facts.
-- Old single-entry snapshots remain valid. No rewrite or new grants.
ALTER TABLE public.bcb_ifdata_institution
    ADD COLUMN IF NOT EXISTS source_variants JSONB;

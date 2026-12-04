-- Migration 95: Performance indexes for api.fund_restatements().
-- Strictly additive, psql-clean, idempotent.
--
-- Why: Unfiltered 30-day calls to api.fund_restatements() scan fnet_document
-- across all versao = 1 rows and execute a per-row LATERAL lookup into
-- fnet_document_filter and fnet_document_pair, hitting PostgREST statement
-- timeout (SQLSTATE 57014). These partial and covering indexes narrow the
-- restated scan to versao > 1 and enable index-only predecessor/pair lookups
-- without altering the function signature or the 1,000-row assert_row_cap gate.

BEGIN;

CREATE INDEX IF NOT EXISTS idx_fnet_document_restated_delivered
    ON public.fnet_document (delivered_at DESC, fnet_id DESC)
    WHERE versao > 1;

CREATE INDEX IF NOT EXISTS idx_fnet_filter_name_value_id
    ON public.fnet_document_filter (filter_name, filter_value, fnet_id);

CREATE INDEX IF NOT EXISTS idx_fnet_document_pair_fnet_prev
    ON public.fnet_document_pair (fnet_id, prev_fnet_id);

COMMIT;

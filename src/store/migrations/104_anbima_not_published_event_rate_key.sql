-- #1411: bond capture status not_published, and the event rate in the natural key.
--
-- 1. anbima_debenture_capture and anbima_cri_cra_capture accept status
--    'not_published': an agenda page that the source does not publish (the
--    asset header renders, the agenda tab says "Página não encontrada"). It
--    carries the payload hash like no_data, and no error.
-- 2. anbima_debenture_event and anbima_cri_cra_event key on
--    (codigo, data_evento, evento, percentual_taxa_pct): TPEN11 publishes two
--    'Pagamento de juros' rows on 2024-03-15 with different rates. The rate is
--    NOT NULL so the key stays idempotent (a NULL would make every row
--    distinct). Measured 2026-12-11: 0 NULL rates in both tables, and the old
--    3-column key was already unique, so no stored row is re-keyed.
--
-- Each change is guarded on the current definition, so a re-run does nothing.
-- The canonical runner applies schema.sql before the lexical migration list,
-- so the four tables exist when this runs.
BEGIN;

DO $mig$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['anbima_debenture_capture', 'anbima_cri_cra_capture'] LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
             WHERE conrelid = format('public.%I', t)::regclass
               AND conname = t || '_status_check'
               AND pg_get_constraintdef(oid) LIKE '%not_published%'
        ) THEN
            EXECUTE format('ALTER TABLE public.%I DROP CONSTRAINT IF EXISTS %I', t, t || '_status_check');
            EXECUTE format(
                'ALTER TABLE public.%I ADD CONSTRAINT %I CHECK (status IN '
                '(''parsed'', ''no_data'', ''not_published'', ''fetch_error'', ''parse_error''))',
                t, t || '_status_check');
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
             WHERE conrelid = format('public.%I', t)::regclass
               AND conname = 'ck_' || t || '_evidence'
               AND pg_get_constraintdef(oid) LIKE '%not_published%'
        ) THEN
            EXECUTE format('ALTER TABLE public.%I DROP CONSTRAINT IF EXISTS %I', t, 'ck_' || t || '_evidence');
            EXECUTE format(
                'ALTER TABLE public.%I ADD CONSTRAINT %I CHECK ('
                '(status IN (''parsed'', ''no_data'', ''not_published'') AND payload_sha256 IS NOT NULL AND error IS NULL)'
                ' OR (status = ''parse_error'' AND raw_text IS NOT NULL AND error IS NOT NULL)'
                ' OR (status = ''fetch_error'' AND error IS NOT NULL))',
                t, 'ck_' || t || '_evidence');
        END IF;
    END LOOP;

    FOREACH t IN ARRAY ARRAY['anbima_debenture_event', 'anbima_cri_cra_event'] LOOP
        -- Fails, and rolls the whole migration back, if any NULL rate exists.
        IF NOT EXISTS (
            SELECT 1 FROM pg_attribute
             WHERE attrelid = format('public.%I', t)::regclass
               AND attname = 'percentual_taxa_pct' AND attnotnull
        ) THEN
            EXECUTE format('ALTER TABLE public.%I ALTER COLUMN percentual_taxa_pct SET NOT NULL', t);
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
             WHERE conrelid = format('public.%I', t)::regclass
               AND conname = 'uq_' || t
               AND pg_get_constraintdef(oid) = 'UNIQUE (codigo, data_evento, evento, percentual_taxa_pct)'
        ) THEN
            EXECUTE format('ALTER TABLE public.%I DROP CONSTRAINT IF EXISTS %I', t, 'uq_' || t);
            EXECUTE format(
                'ALTER TABLE public.%I ADD CONSTRAINT %I UNIQUE (codigo, data_evento, evento, percentual_taxa_pct)',
                t, 'uq_' || t);
        END IF;
    END LOOP;
END
$mig$;

COMMENT ON TABLE public.anbima_debenture_capture IS
    'One ANBIMA public debenture page read per run (capture_id = cvm_ingest_log run_id). raw_text is kept only for parse_error. not_published: the agenda tab of a rendered asset says the page does not exist, so no event row is written (not the same as no_data, a published empty agenda). observed_at is SILO retrieval time.';
COMMENT ON TABLE public.anbima_cri_cra_capture IS
    'One ANBIMA public CRI/CRA page read per run (capture_id = cvm_ingest_log run_id). raw_text is kept only for parse_error. not_published: the agenda tab of a rendered asset says the page does not exist, so no event row is written (not the same as no_data, a published empty agenda). observed_at is SILO retrieval time.';
COMMENT ON TABLE public.anbima_debenture_event IS
    'Event agenda (interest, amortisation, maturity) as published, keyed on (codigo, data_evento, evento, percentual_taxa_pct): two events on one date and name with different rates are two rows. A later capture updates a row with the same key; an event ANBIMA drops, or whose rate it changes, keeps its old row and capture_id, so read the rows of the latest capture per codigo. Private.';
COMMENT ON TABLE public.anbima_cri_cra_event IS
    'CRI/CRA event agenda (interest, amortisation, maturity) as published, keyed on (codigo, data_evento, evento, percentual_taxa_pct): two events on one date and name with different rates are two rows. An event ANBIMA drops, or whose rate it changes, keeps its old row and capture_id, so read the rows of the latest capture per codigo. Private.';

COMMIT;

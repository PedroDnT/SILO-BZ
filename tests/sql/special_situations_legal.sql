-- Run in the same isolated database as the analytical contract tests.
BEGIN;
INSERT INTO public.rj_case (numero_processo, source, tribunal, classe)
VALUES ('10000010120268260001', 'djen', 'TJSP', 'Test RJ class')
ON CONFLICT (numero_processo, source) DO UPDATE SET classe = EXCLUDED.classe;

INSERT INTO public.rj_document
    (numero_processo, source, url, tipo, found_on, data_publicacao)
VALUES ('10000010120268260001', 'djen', 'https://example.invalid/act', 'outros',
        'https://comunicaapi.pje.jus.br/api/v1/comunicacao/testArchive/certidao',
        (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date)
ON CONFLICT (numero_processo, url) DO UPDATE SET data_publicacao = EXCLUDED.data_publicacao;

-- The web case lookup projects public links without granting access to landing rows.
INSERT INTO public.rj_document (numero_processo, source, url, tipo, found_on)
VALUES ('10000010120268260001', 'aj_site:example.invalid', 'https://example.invalid/plan.pdf',
        'plano', 'https://example.invalid/case'),
       ('10000020120268260001', 'aj_site:example.invalid', 'https://example.invalid/another.pdf',
        'plano', 'https://example.invalid/another-case')
ON CONFLICT (numero_processo, url) DO UPDATE SET tipo = EXCLUDED.tipo;

DO $web_documents$
DECLARE plan_cursor bigint;
BEGIN
    SELECT cursor_id::bigint INTO STRICT plan_cursor
    FROM silo_web.rj_case_documents('10000010120268260001', 'plano')
    WHERE document_url = 'https://example.invalid/plan.pdf'
      AND source_url = 'https://example.invalid/case';

    IF (SELECT count(*) FROM silo_web.rj_case_documents('10000010120268260001', 'plano')) <> 1
       OR EXISTS (SELECT 1 FROM silo_web.rj_case_documents('10000010120268260001', 'plano', plan_cursor))
       OR EXISTS (SELECT 1 FROM silo_web.rj_case_documents('1000001')) THEN
        RAISE EXCEPTION 'The web case document lookup must respect the exact case, type and cursor';
    END IF;
    IF has_function_privilege('anon', 'silo_web.rj_case_documents(text,text,bigint)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'silo_web.rj_case_documents(text,text,bigint)', 'EXECUTE')
       OR NOT has_function_privilege('silo_api', 'silo_web.rj_case_documents(text,text,bigint)', 'EXECUTE')
       OR has_table_privilege('silo_api', 'public.rj_document', 'SELECT') THEN
        RAISE EXCEPTION 'The web case lookup must preserve landing-table and client-role restrictions';
    END IF;
END;
$web_documents$;

INSERT INTO public.legal_djen_notice
    (communication_hash, numero_processo, tribunal, data_disponibilizacao,
     class_code, class_name, matched_cnpj, source_url, raw)
VALUES ('testMention', '10000010120268260001', 'TJSP',
        (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')::date,
        12134, 'Tutela Cautelar Antecedente', '12345678000101',
        'https://comunicaapi.pje.jus.br/api/v1/comunicacao/testMention/certidao', '{}')
ON CONFLICT (communication_hash, matched_cnpj) DO UPDATE SET class_name = EXCLUDED.class_name;

DO $test$
BEGIN
    IF (SELECT count(*) FROM api.rj_cases('10000010120268260001')) <> 1 THEN
        RAISE EXCEPTION 'archived certidão did not survive the exact-match read';
    END IF;
    IF (SELECT count(*) FROM api.signal_legal_escalations('12345678')
        WHERE linkage_type = 'cnpj_mention' AND matched_cnpj = '12345678000101'
          AND matched_cnpj_root = '12345678' AND signal_type = 'precautionary_relief_class') <> 1 THEN
        RAISE EXCEPTION 'corporate root matched something other than its explicit mention';
    END IF;
    IF (SELECT count(*) FROM api.signal_legal_escalations('10000010120268260001')
        WHERE linkage_type = 'exact_process_number' AND matched_cnpj IS NULL) <> 2 THEN
        RAISE EXCEPTION 'exact case lookup did not return archived and watchlist evidence';
    END IF;
    IF has_function_privilege('api_gateway', 'api.signal_legal_escalations(text,integer,integer)', 'EXECUTE')
       OR has_table_privilege('silo_api', 'public.legal_process_enriched', 'SELECT') THEN
        RAISE EXCEPTION 'legal source privileges loosened';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM api.signal_legal_fiscal_pulse('10000010120268260001')
        WHERE legal_status = 'observations_available'
          AND fiscal_status = 'verified_defendant_identity_unavailable'
          AND fiscal_signals = '[]'::jsonb
          AND jsonb_array_length(legal_events) = 2
    ) THEN
        RAISE EXCEPTION 'The pulse must preserve the case and abstain from an unverified fiscal join';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM api.signal_legal_fiscal_pulse('12345678')
        WHERE legal_status = 'observations_available'
          AND fiscal_status = 'root_absent_from_retained_scope'
          AND legal_events->0->>'linkage_type' = 'cnpj_mention'
    ) THEN
        RAISE EXCEPTION 'An exact corporate mention must retain its scope and missing coverage';
    END IF;
END;
$test$;

-- A complete zero and a later positive observation initially qualify.
INSERT INTO public.pgfn_archive_editions
    (system, release_year, release_quarter, archive_sha256, source_url, source_rows, captured_at)
VALUES ('fgts', 2026, 2, repeat('a', 64), 'https://example.invalid/fiscal.zip', 1, '2026-07-01T00:00:00Z'),
       ('fgts', 2026, 3, repeat('b', 64), 'https://example.invalid/fiscal.zip', 1, '2026-10-01T00:00:00Z');

INSERT INTO public.pgfn_group_arrears
    (cnpj_root, system, release_year, release_quarter, reference_month, archive_sha256,
     source_url, amount_brl, inscription_count, source_rows, raw, captured_at)
VALUES ('14739378', 'fgts', 2026, 2, '2026-06-01', repeat('a', 64), 'https://example.invalid/fiscal.zip',
        0, 0, 1, '{"inscriptions":[]}', '2026-07-01T00:00:00Z'),
       ('14739378', 'fgts', 2026, 3, '2026-09-01', repeat('b', 64), 'https://example.invalid/fiscal.zip',
        10, 1, 1, '{"inscriptions":[]}', '2026-10-01T00:00:00Z'),
       ('17960852', 'fgts', 2026, 2, '2026-06-01', repeat('a', 64), 'https://example.invalid/fiscal.zip',
        0, 0, 1, '{"inscriptions":[]}', '2026-07-01T00:00:00Z'),
       ('17960852', 'fgts', 2026, 3, '2026-09-01', repeat('b', 64), 'https://example.invalid/fiscal.zip',
        10, 1, 1, '{"inscriptions":[]}', '2026-10-01T00:00:00Z');

DO $fiscal_before_reissue$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM api.signal_pgfn_velocity('14739378')
        WHERE signal = 'fgts_first_observed' AND amount_brl = 10 AND prior_amount_brl = 0
    ) THEN
        RAISE EXCEPTION 'Adjacent complete editions should produce a first observed signal';
    END IF;
END;
$fiscal_before_reissue$;

-- Rescanning the same bytes can invalidate a legacy zero for just one root.
UPDATE public.pgfn_group_arrears
SET is_complete = FALSE
WHERE (system, release_year, release_quarter, archive_sha256, cnpj_root) =
    ('fgts', 2026, 2, repeat('a', 64), '14739378');

DO $fiscal_after_same_edition_rescan$
BEGIN
    IF EXISTS (SELECT 1 FROM api.signal_pgfn_velocity('14739378'))
       OR NOT EXISTS (SELECT 1 FROM api.signal_pgfn_velocity('17960852'))
       OR NOT EXISTS (
           SELECT 1 FROM public.pgfn_group_arrears
           WHERE cnpj_root = '14739378' AND archive_sha256 = repeat('a', 64)
             AND amount_brl = 0 AND NOT is_complete
       ) THEN
        RAISE EXCEPTION 'A same-edition rescan must withhold only the incomplete observation and preserve its evidence';
    END IF;
END;
$fiscal_after_same_edition_rescan$;

-- The later archive was scanned, but neither watched root was complete.
INSERT INTO public.pgfn_archive_editions
    (system, release_year, release_quarter, archive_sha256, source_url, source_rows, captured_at)
VALUES ('fgts', 2026, 3, repeat('c', 64), 'https://example.invalid/fiscal.zip', 1, '2026-10-02T00:00:00Z');

DO $fiscal_after_reissue$
BEGIN
    IF EXISTS (SELECT 1 FROM api.signal_pgfn_velocity('17960852')) THEN
        RAISE EXCEPTION 'An edition without complete roots must supersede earlier retained root rows';
    END IF;
END;
$fiscal_after_reissue$;
ROLLBACK;

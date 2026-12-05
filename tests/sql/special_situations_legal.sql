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
    IF has_function_privilege('anon', 'api.signal_legal_escalations(text,integer,integer)', 'EXECUTE')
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
ROLLBACK;

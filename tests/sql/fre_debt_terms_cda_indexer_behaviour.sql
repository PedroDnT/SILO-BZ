-- Executed checks for vw_fre_debt_terms_cda_indexer (48_vw_fre_debt_terms_cda_indexer.sql,
-- #1289). The Python tests pin the SQL text; this proves the rules on rows.
-- Synthetic issuer 99900000000011 inside a transaction that is rolled back:
--
--   psql "$POSTGRES_URL" -v ON_ERROR_STOP=1 -f tests/sql/fre_debt_terms_cda_indexer_behaviour.sql
--
-- Months are relative to today, as the view's 27-month window is. M is two
-- months back and complete (30 filler rows, like the 12 months before it);
-- the month after it holds 2 rows, so it is partial and not the default.

BEGIN;

-- FRE debenture rows. zqi1 is the newest document; zqi0 is an older
-- one of the same company and must be ignored (else p1 would be ambiguous).
INSERT INTO public.cvm_fre_outro_valor_mobiliario
    (cnpj_cia, data_refer, versao, id_documento, row_hash, identificacao, data_vencimento, valor_mobiliario)
SELECT v.cnpj_cia, v.data_refer::date, v.versao, v.id_documento, v.row_hash, v.identificacao,
       v.data_vencimento::date, COALESCE(v.vm, 'Debêntures')
  FROM (VALUES
    ('99900000000011','2026-01-01',1,'zqi1','r1', 'p1',  '2030-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r2', 'p2',  '2031-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r3', 'p3',  '2032-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r4a','p4a', '2033-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r4b','p4b', '2033-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r5', 'p5',  '2034-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r6', 'p6',  '2035-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r7', 'p7',  '2036-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r8', 'p8',  '2037-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r9', 'p9',  '2038-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r10','p10', '2039-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r11','p11', '2040-01-15', NULL),
    ('99900000000011','2025-01-01',1,'zqi0','r0', 'old', '2030-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','r12','p12', '2041-01-15', NULL),
    -- not read by the extractor: a second debenture at p12's maturity, and a
    -- commercial note at p1's maturity (not a debenture, so no ambiguity)
    ('99900000000011','2026-01-01',1,'zqi1','u12','p12b','2041-01-15', NULL),
    ('99900000000011','2026-01-01',1,'zqi1','u1', 'np',  '2030-01-15', 'Notas Comerciais')
) v(cnpj_cia, data_refer, versao, id_documento, row_hash, identificacao, data_vencimento, vm);

INSERT INTO public.cvm_fre_debt_terms_run
    (cnpj_cia, data_refer, versao, id_documento, row_hash, prompt_version, model_id, proposed, accepted)
SELECT cnpj_cia, data_refer, versao, id_documento, row_hash, '2', 'test', 1, 1
  FROM public.cvm_fre_outro_valor_mobiliario
 WHERE cnpj_cia = '99900000000011' AND row_hash NOT IN ('u12', 'u1');
-- An older prompt version of r2 that read IPCA: the newest version (2) decides.
INSERT INTO public.cvm_fre_debt_terms_run
    (cnpj_cia, data_refer, versao, id_documento, row_hash, prompt_version, model_id, proposed, accepted)
VALUES ('99900000000011','2026-01-01',1,'zqi1','r2','1','test',1,1);

INSERT INTO public.cvm_fre_debt_terms_extracted
    (cnpj_cia, data_refer, versao, id_documento, row_hash, prompt_version, extraction_class,
     char_start, char_end, span_text, serie, indexer, conflict, model_id)
SELECT '99900000000011', v.dr::date, 1, v.doc, v.h, v.pv, v.cls, v.s, v.s + 1, 'x', v.serie, v.idx, v.conflict, 'test'
FROM (VALUES
    ('2026-01-01','zqi1','r1', '2','indexador',0,'1',  'DI',  false),
    ('2026-01-01','zqi1','r2', '2','indexador',0,'1',  'DI',  false),
    ('2026-01-01','zqi1','r2', '1','indexador',0,'1',  'IPCA',false),
    ('2026-01-01','zqi1','r3', '2','taxa',     0,'1',  NULL,  false),  -- a rate, no indexer
    ('2026-01-01','zqi1','r4a','2','indexador',0,'1',  'DI',  false),
    ('2026-01-01','zqi1','r4b','2','indexador',0,'1',  'DI',  false),
    ('2026-01-01','zqi1','r5', '2','indexador',0,'1',  'DI',  false),  -- two series,
    ('2026-01-01','zqi1','r5', '2','indexador',5,'2',  'DI',  false),  -- one maturity
    ('2026-01-01','zqi1','r6', '2','indexador',0,'1',  'DI',  false),
    ('2026-01-01','zqi1','r7', '2','indexador',0,'1',  'DI',  false),
    ('2026-01-01','zqi1','r8', '2','indexador',0,'1',  'DI',  false),
    ('2026-01-01','zqi1','r9', '2','indexador',0,'1',  'IPCA',false),
    ('2026-01-01','zqi1','r10','2','indexador',0,'1',  'IPCA',true),   -- conflict only
    ('2026-01-01','zqi1','r10','2','indexador',5,'1',  'PRE', true),
    ('2026-01-01','zqi1','r11','2','indexador',0,'1',  'DI',  false),
    ('2026-01-01','zqi1','r12','2','indexador',0,'1',  'DI',  false),
    ('2025-01-01','zqi0','r0', '2','indexador',0,'1',  'IPCA',false)
) v(dr, doc, h, pv, cls, s, serie, idx, conflict);

-- CDA block 6. The rate columns are filled with numbers that must never surface.
CREATE TEMP TABLE zq_cda (m int, venc date, fund text, posfx text, code text) ON COMMIT DROP;
INSERT INTO zq_cda VALUES
    (2, '2030-01-15', '99800000000001', 'S', 'DI1'),
    (2, '2030-01-15', '99800000000002', 'S', 'DI1'),
    (2, '2031-01-15', '99800000000001', 'S', 'IAP'),   -- disagrees with the model
    (2, '2032-01-15', '99800000000001', 'S', 'DI1'),   -- fills: the model has none
    (2, '2033-01-15', '99800000000001', 'S', 'DI1'),   -- FRE side ambiguous
    (2, '2034-01-15', '99800000000001', 'S', 'DI1'),   -- FRE side ambiguous
    (2, '2035-01-15', '99800000000001', 'S', 'DI1'),   -- two codes
    (2, '2035-01-15', '99800000000002', 'S', 'IAP'),
    (2, '2036-01-15', '99800000000001', 'N', NULL),    -- non-floating flag only
    (2, '2037-01-15', '99800000000001', 'S', 'DI1'),   -- a code and a row with none
    (2, '2037-01-15', '99800000000002', 'N', NULL),
    (2, '2038-01-15', '99800000000001', 'S', 'IPC'),   -- unmapped code
    (2, '2039-01-15', '99800000000001', 'S', 'IAP'),   -- model: conflict only
    (2, '2039-01-15', '99800000000001', 'S', 'IAP'),   -- same fund, second row
    (1, '2040-01-15', '99800000000001', 'S', 'DI1'),   -- only in the partial month
    (2, '2041-01-15', '99800000000001', 'S', 'DI1'),   -- FRE: an unread second row
    (1, '2045-01-15', '99800000000003', 'S', 'DI1'),
    (40, '2030-01-15', '99800000000001', 'S', 'IAP');  -- older than the 27-month window
-- filler: 30 rows a month for months 2..14 back, for the completeness rule
INSERT INTO zq_cda
SELECT m, '2045-01-15', lpad((99800000000100 + k)::text, 14, '0'), 'S', 'DI1'
  FROM generate_series(2, 14) m, generate_series(1, 30) k;

INSERT INTO public.cvm_fi_cda_debentures
    (cnpj, period, tp_fundo, tp_aplic, pf_pj_emissor, cpf_cnpj_emissor, dt_venc,
     titulo_posfx, cd_indexador_posfx, pr_indexador_posfx, pr_cupom_posfx, pr_taxa_prefx,
     row_hash, raw)
SELECT z.fund,
       (date_trunc('month', current_date) - make_interval(months => z.m))::date,
       'FI', 'Debêntures', 'PJ', '99.900.000/0000-11', z.venc,
       z.posfx, z.code, 100, 1.234567, 9.876543,
       md5(z.fund || z.m || z.venc || coalesce(z.code, '') || row_number() OVER ()), '{}'
  FROM zq_cda z;

DO $$
DECLARE
    m_complete date := (date_trunc('month', current_date) - INTERVAL '2 months')::date;
    m_partial  date := (date_trunc('month', current_date) - INTERVAL '1 month')::date;
    want RECORD;
    got  RECORD;
    n    int;
BEGIN
    SELECT count(*) INTO n FROM vw_fre_debt_terms_cda_indexer WHERE cnpj_cia = '99900000000011';
    IF n <> 12 THEN
        RAISE EXCEPTION 'cda indexer: expected 12 FRE pairs (older document ignored), got %', n;
    END IF;

    FOR want IN SELECT * FROM (VALUES
        -- maturity       fre_amb model    cda_idx  agrees rows funds
        ('2030-01-15'::date, false, 'DI',   'DI',    true,  2, 2),
        ('2031-01-15'::date, false, 'DI',   'IPCA',  false, 1, 1),  -- newest prompt says DI
        ('2032-01-15'::date, false, NULL,   'DI',    NULL,  1, 1),  -- a fill
        ('2033-01-15'::date, true,  'DI',   NULL,    NULL,  1, 1),  -- two source rows
        ('2034-01-15'::date, true,  'DI',   NULL,    NULL,  1, 1),  -- two series
        ('2035-01-15'::date, false, 'DI',   NULL,    NULL,  2, 2),  -- CDA rows disagree
        ('2036-01-15'::date, false, 'DI',   NULL,    NULL,  1, 1),  -- 'N' is not PRE
        ('2037-01-15'::date, false, 'DI',   NULL,    NULL,  2, 2),  -- one row names none
        ('2038-01-15'::date, false, 'IPCA', NULL,    NULL,  1, 1),  -- IPC is not mapped
        ('2039-01-15'::date, false, NULL,   'IPCA',  NULL,  2, 1),  -- conflict spans only
        ('2040-01-15'::date, false, 'DI',   NULL,    NULL,  0, 0),  -- not held in M
        ('2041-01-15'::date, true,  'DI',   NULL,    NULL,  1, 1)   -- unread second debenture
    ) w(venc, amb, model, cda, agrees, nrows, nfunds)
    LOOP
        SELECT * INTO got FROM vw_fre_debt_terms_cda_indexer
         WHERE cnpj_cia = '99900000000011' AND data_vencimento = want.venc;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'cda indexer %: no row', want.venc;
        END IF;
        IF got.cda_month IS DISTINCT FROM m_complete
           OR got.fre_ambiguous IS DISTINCT FROM want.amb
           OR got.model_indexer IS DISTINCT FROM want.model
           OR got.cda_indexer IS DISTINCT FROM want.cda
           OR got.agrees_with_model IS DISTINCT FROM want.agrees
           OR got.cda_rows IS DISTINCT FROM want.nrows::bigint
           OR got.cda_funds IS DISTINCT FROM want.nfunds::bigint THEN
            RAISE EXCEPTION 'cda indexer %: expected month % amb % model % cda % agrees % rows % funds %, got % % % % % % %',
                want.venc, m_complete, want.amb, want.model, want.cda, want.agrees, want.nrows, want.nfunds,
                got.cda_month, got.fre_ambiguous, got.model_indexer, got.cda_indexer,
                got.agrees_with_model, got.cda_rows, got.cda_funds;
        END IF;
    END LOOP;

    SELECT cda_codes INTO got FROM vw_fre_debt_terms_cda_indexer
     WHERE cnpj_cia = '99900000000011' AND data_vencimento = '2037-01-15';
    -- Order follows the database collation, so compare as sets.
    IF cardinality(got.cda_codes) <> 2
       OR NOT (got.cda_codes @> ARRAY['(none)', 'DI1']) THEN
        RAISE EXCEPTION 'cda indexer: cda_codes should show what was filed, got %', got.cda_codes;
    END IF;

    -- A parameterised month: the setting picks the partial month instead.
    PERFORM set_config('silo.fre_cda_indexer_month', m_partial::text, true);
    SELECT * INTO got FROM vw_fre_debt_terms_cda_indexer
     WHERE cnpj_cia = '99900000000011' AND data_vencimento = '2040-01-15';
    IF got.cda_month IS DISTINCT FROM m_partial OR got.cda_indexer IS DISTINCT FROM 'DI'
       OR got.agrees_with_model IS NOT TRUE THEN
        RAISE EXCEPTION 'cda indexer: month setting not applied, got % % %',
            got.cda_month, got.cda_indexer, got.agrees_with_model;
    END IF;
    -- A month set older than the 27-month window is still read.
    PERFORM set_config('silo.fre_cda_indexer_month',
        (date_trunc('month', current_date) - INTERVAL '40 months')::date::text, true);
    SELECT * INTO got FROM vw_fre_debt_terms_cda_indexer
     WHERE cnpj_cia = '99900000000011' AND data_vencimento = '2030-01-15';
    IF got.cda_rows IS DISTINCT FROM 1::bigint OR got.cda_indexer IS DISTINCT FROM 'IPCA'
       OR got.agrees_with_model IS NOT FALSE THEN
        RAISE EXCEPTION 'cda indexer: an old month set was not read, got % % %',
            got.cda_rows, got.cda_indexer, got.agrees_with_model;
    END IF;
    PERFORM set_config('silo.fre_cda_indexer_month', '', true);

    IF has_table_privilege('anon', 'vw_fre_debt_terms_cda_indexer', 'SELECT') THEN
        RAISE EXCEPTION 'cda indexer: anon can read the internal view';
    END IF;
    RAISE NOTICE 'vw_fre_debt_terms_cda_indexer: 12 pairs, month rule and setting pass';
END
$$;

ROLLBACK;

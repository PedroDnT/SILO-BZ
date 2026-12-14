-- Executed checks for vw_fre_debt_terms_ticker (46_vw_fre_debt_terms_ticker.sql,
-- #1212). The Python tests pin the SQL text; this proves the view matches the
-- right rows. Synthetic issuers (ZQ.. letters, CNPJs 9990000000000N) inside a
-- transaction that is rolled back:
--
--   psql "$POSTGRES_URL" -v ON_ERROR_STOP=1 -f tests/sql/fre_debt_terms_ticker_behaviour.sql

BEGIN;

INSERT INTO public.b3_credit_capture
(capture_id,source,requested_from,requested_to,observed_at,source_url,payload_sha256,
 raw_csv,status,expected_dates,delivered_dates,missing_dates,source_rows,debenture_rows,dropped_rows)
VALUES ('dddddddd-0000-4000-8000-000000000001','b3_bdi_consolidated_records','2026-11-02','2026-11-02',
        '2026-11-02 10:00+00','test://fre-ticker',repeat('a',64),'synthetic','complete',
        '["2026-11-02"]','["2026-11-02"]','[]',1,0,0);

INSERT INTO public.fact_credit_market
(capture_id,source,instrument_code,trade_date,settlement_date,trade_classification,
 isin,issuer_name,metric,unit,value,row_sha256)
SELECT 'dddddddd-0000-4000-8000-000000000001','b3_bdi_consolidated_records',v.code,v.d,v.d,
       'EXTRAGRUPO',NULL,v.issuer,'quantity','units',1,repeat('b',64)
FROM (VALUES
    ('ZQAA20', DATE '2026-11-02', 'ZQ ALFA ENERGIA S.A.'),   -- 10th issue, 2nd series
    ('ZQAA10', DATE '2026-11-02', 'ZQ ALFA ENERGIA S.A.'),
    ('ZQBB11', DATE '2026-11-02', 'ZQ BETA S.A.'),           -- printed code, older letters
    ('ZQBC11', DATE '2026-11-02', 'ZQ BETA S.A.'),
    ('ZQCC11', DATE '2026-11-02', 'ZQ GAMA S/A'),            -- no series: two candidates
    ('ZQCC21', DATE '2026-11-02', 'ZQ GAMA S/A'),
    ('ZQDD11', DATE '2021-06-01', 'ZQ DELTA SA'),            -- stopped before the issue
    ('ZQEE11', DATE '2026-11-02', 'ZQ EPSILON S.A.')         -- issue 1 and 11 both filed
) v(code, d, issuer);

-- Captures since migration 103 store facts once in fact_credit_observation
-- (#1388): ZQFF11 traded only there; ZQGG11's last trade is there, its older one
-- in fact_credit_market, so the view must read both tables.
INSERT INTO public.fact_credit_market
(capture_id,source,instrument_code,trade_date,settlement_date,trade_classification,
 isin,issuer_name,metric,unit,value,row_sha256)
VALUES ('dddddddd-0000-4000-8000-000000000001','b3_bdi_consolidated_records','ZQGG11',
        '2021-06-01','2021-06-01','EXTRAGRUPO',NULL,'ZQ ETA SA','quantity','units',1,repeat('c',64));
INSERT INTO public.fact_credit_observation
(source,instrument_code,trade_date,settlement_date,trade_classification,
 isin,issuer_name,metric,unit,value,row_sha256)
VALUES ('b3_bdi_consolidated_records','ZQFF11','2026-11-02','2026-11-02','EXTRAGRUPO',
        NULL,'ZQ ZETA S.A.','quantity','units',1,decode(repeat('d',64),'hex')),
       ('b3_bdi_consolidated_records','ZQGG11','2026-11-02','2026-11-02','EXTRAGRUPO',
        NULL,'ZQ ETA SA','quantity','units',1,decode(repeat('e',64),'hex')),
       -- No capture links this one (a run failed before its links): never a candidate.
       ('b3_bdi_consolidated_records','ZQHH11','2026-11-02','2026-11-02','EXTRAGRUPO',
        NULL,'ZQ TETA SA','quantity','units',1,decode(repeat('f',64),'hex'));
INSERT INTO public.b3_credit_capture_row (capture_id,trade_date,row_sha256)
VALUES ('dddddddd-0000-4000-8000-000000000001','2026-11-02',decode(repeat('d',64),'hex')),
       ('dddddddd-0000-4000-8000-000000000001','2026-11-02',decode(repeat('e',64),'hex'));

INSERT INTO public.cia_ticker (cnpj_cia, data_refer, versao, codneg)
VALUES ('99900000000001', '2026-01-01', 1, 'ZQAA3');

INSERT INTO public.cia_company (cd_cvm, cnpj_cia, denom_cia, raw) VALUES
    ('99801', '99900000000002', 'ZQ Beta S.A.', '{}'),
    ('99802', '99900000000003', 'ZQ Gama S.A.', '{}'),
    ('99803', '99900000000004', 'ZQ Delta S.A.', '{}'),
    ('99804', '99900000000005', 'ZQ Épsilon S.A.', '{}'),
    ('99805', '99900000000007', 'ZQ Zeta S.A.', '{}'),
    ('99806', '99900000000008', 'ZQ Eta S.A.', '{}'),
    ('99807', '99900000000009', 'ZQ Teta S.A.', '{}');

INSERT INTO public.cvm_fre_outro_valor_mobiliario
    (cnpj_cia, data_refer, versao, id_documento, row_hash, identificacao, data_emissao, caracteristicas_divida)
VALUES
    ('99900000000001','2026-01-01',1,'zq1','h1','10ª Emissão - 2ª Série', NULL, NULL),
    ('99900000000002','2026-01-01',1,'zq2','h2','1ª Emissão de Debêntures','2021-01-01','Código ZQBB11'),
    ('99900000000003','2026-01-01',1,'zq3','h3','1ª Emissão', NULL, NULL),
    ('99900000000004','2026-01-01',1,'zq4','h4','1ª Emissão - Série Única','2022-01-01', NULL),
    ('99900000000003','2026-01-01',1,'zq3','h5','Debêntures simples', NULL, NULL),
    ('99900000000006','2026-01-01',1,'zq6','h6','2ª Emissão', NULL, NULL),
    ('99900000000005','2026-01-01',1,'zq5','h7','1ª Emissão - Série Única', NULL, NULL),
    ('99900000000005','2026-01-01',1,'zq5','h8','11ª Emissão - Série Única', NULL, NULL),
    ('99900000000005','2026-01-01',1,'zq5','h9','11ª Emissão - Série Única', NULL, 'Código ZQEE11'),
    ('99900000000007','2026-01-01',1,'zq7','h10','1ª Emissão - Série Única', NULL, NULL),
    ('99900000000008','2026-01-01',1,'zq8','h11','1ª Emissão - Série Única','2022-01-01', NULL),
    ('99900000000009','2026-01-01',1,'zq9','h12','1ª Emissão - Série Única', NULL, NULL);

INSERT INTO public.cvm_fre_debt_terms_extracted
    (cnpj_cia, data_refer, versao, id_documento, row_hash, prompt_version, extraction_class,
     char_start, char_end, span_text, serie, model_id)
SELECT v.cnpj, '2026-01-01', 1, v.doc, v.h, '2', 'taxa', 0, 1, 'x', v.serie, 'test'
FROM (VALUES
    ('99900000000001','zq1','h1','1'),     ('99900000000002','zq2','h2','unica'),
    ('99900000000003','zq3','h3',NULL),    ('99900000000004','zq4','h4','unica'),
    ('99900000000003','zq3','h5','1'),     ('99900000000006','zq6','h6','1'),
    ('99900000000005','zq5','h7','unica'), ('99900000000005','zq5','h8','unica'),
    ('99900000000005','zq5','h9','unica'), ('99900000000007','zq7','h10','unica'),
    ('99900000000008','zq8','h11','unica'), ('99900000000009','zq9','h12','unica')
) v(cnpj, doc, h, serie);

-- Same-day issuer-name tie (#1394): two captures of one trade date print
-- different issuer names; the latest capture (observed_at, then capture_id)
-- names the issuer. Each code has a company named like the latest name
-- (matched) and one named like the stale name (no_issuer), with no stock
-- ticker and no printed code, so only the issuer name links them. The winner
-- is inserted last in one case and first in the next, so row order cannot pass.
INSERT INTO public.b3_credit_capture
(capture_id,source,requested_from,requested_to,observed_at,source_url,payload_sha256,
 raw_csv,status,expected_dates,delivered_dates,missing_dates,source_rows,debenture_rows,dropped_rows)
SELECT v.id::uuid,'b3_bdi_consolidated_records','2026-11-03','2026-11-03',v.t::timestamptz,
       'test://fre-ticker-tie',repeat('a',64),'synthetic','complete',
       '["2026-11-03"]','["2026-11-03"]','[]',1,0,0
FROM (VALUES
    ('dddddddd-0000-4000-8000-000000000002', '2026-11-03 10:00+00'),
    ('dddddddd-0000-4000-8000-000000000003', '2026-11-03 11:00+00'),
    ('dddddddd-0000-4000-8000-000000000004', '2026-11-03 12:00+00'),
    ('dddddddd-0000-4000-8000-000000000005', '2026-11-03 11:30+00'),
    ('dddddddd-0000-4000-8000-000000000006', '2026-11-03 13:00+00'),
    ('dddddddd-0000-4000-8000-000000000007', '2026-11-03 13:00+00')
) v(id, t);

-- A later run that linked its rows and then failed (status captured) never
-- overrides a complete capture of the same date: ZQNN11.
INSERT INTO public.b3_credit_capture
(capture_id,source,requested_from,requested_to,observed_at,source_url,payload_sha256,
 raw_csv,status,expected_dates,delivered_dates,missing_dates,source_rows,debenture_rows,dropped_rows)
VALUES ('dddddddd-0000-4000-8000-000000000008','b3_bdi_consolidated_records','2026-11-03','2026-11-03',
        '2026-11-03 14:00+00','test://fre-ticker-tie',repeat('a',64),'synthetic','captured',
        '["2026-11-03"]','[]','[]',0,0,0);

-- ZQJJ11, legacy table: the later capture (higher id) inserted last.
-- ZQLL11, legacy table: same observed_at, the higher id wins, inserted first.
-- ZQMM11, both tables on one date: the later capture is in the new table.
INSERT INTO public.fact_credit_market
(capture_id,source,instrument_code,trade_date,settlement_date,trade_classification,
 isin,issuer_name,metric,unit,value,row_sha256)
SELECT v.cap::uuid,'b3_bdi_consolidated_records',v.code,'2026-11-03','2026-11-03',
       'EXTRAGRUPO',NULL,v.issuer,'quantity','units',1,repeat('b',64)
FROM (VALUES
    ('dddddddd-0000-4000-8000-000000000002', 'ZQJJ11', 'ZQ IOTA ANTIGA S.A.'),
    ('dddddddd-0000-4000-8000-000000000003', 'ZQJJ11', 'ZQ IOTA NOVA S.A.'),
    ('dddddddd-0000-4000-8000-000000000007', 'ZQLL11', 'ZQ LAMBDA NOVA S.A.'),
    ('dddddddd-0000-4000-8000-000000000006', 'ZQLL11', 'ZQ LAMBDA ANTIGA S.A.'),
    ('dddddddd-0000-4000-8000-000000000003', 'ZQMM11', 'ZQ MI ANTIGA S.A.'),
    ('dddddddd-0000-4000-8000-000000000003', 'ZQNN11', 'ZQ NI NOVA S.A.')
) v(cap, code, issuer);

-- ZQKK11, new table: the later capture has the lower id and is inserted
-- first; the stale row has the higher row_sha256.
INSERT INTO public.fact_credit_observation
(source,instrument_code,trade_date,settlement_date,trade_classification,
 isin,issuer_name,metric,unit,value,row_sha256)
VALUES ('b3_bdi_consolidated_records','ZQKK11','2026-11-03','2026-11-03','EXTRAGRUPO',
        NULL,'ZQ KAPA NOVA S.A.','quantity','units',1,decode(repeat('1',64),'hex')),
       ('b3_bdi_consolidated_records','ZQKK11','2026-11-03','2026-11-03','EXTRAGRUPO',
        NULL,'ZQ KAPA ANTIGA S.A.','quantity','units',1,decode(repeat('9',64),'hex')),
       ('b3_bdi_consolidated_records','ZQMM11','2026-11-03','2026-11-03','EXTRAGRUPO',
        NULL,'ZQ MI NOVA S.A.','quantity','units',1,decode(repeat('2',64),'hex')),
       ('b3_bdi_consolidated_records','ZQNN11','2026-11-03','2026-11-03','EXTRAGRUPO',
        NULL,'ZQ NI FALHA S.A.','quantity','units',1,decode(repeat('3',64),'hex'));
INSERT INTO public.b3_credit_capture_row (capture_id,trade_date,row_sha256)
VALUES ('dddddddd-0000-4000-8000-000000000004','2026-11-03',decode(repeat('1',64),'hex')),
       ('dddddddd-0000-4000-8000-000000000005','2026-11-03',decode(repeat('9',64),'hex')),
       ('dddddddd-0000-4000-8000-000000000004','2026-11-03',decode(repeat('2',64),'hex')),
       ('dddddddd-0000-4000-8000-000000000008','2026-11-03',decode(repeat('3',64),'hex'));

INSERT INTO public.cia_company (cd_cvm, cnpj_cia, denom_cia, raw) VALUES
    ('99810', '99900000000010', 'ZQ Iota Nova S.A.', '{}'),
    ('99811', '99900000000011', 'ZQ Iota Antiga S.A.', '{}'),
    ('99812', '99900000000012', 'ZQ Kapa Nova S.A.', '{}'),
    ('99813', '99900000000013', 'ZQ Kapa Antiga S.A.', '{}'),
    ('99814', '99900000000014', 'ZQ Lambda Nova S.A.', '{}'),
    ('99815', '99900000000015', 'ZQ Lambda Antiga S.A.', '{}'),
    ('99816', '99900000000016', 'ZQ Mi Nova S.A.', '{}'),
    ('99817', '99900000000017', 'ZQ Mi Antiga S.A.', '{}'),
    ('99818', '99900000000018', 'ZQ Ni Nova S.A.', '{}'),
    ('99819', '99900000000019', 'ZQ Ni Falha S.A.', '{}');

INSERT INTO public.cvm_fre_outro_valor_mobiliario
    (cnpj_cia, data_refer, versao, id_documento, row_hash, identificacao, data_emissao, caracteristicas_divida)
SELECT v.cnpj, '2026-01-01', 1, v.doc, v.h, '1ª Emissão - Série Única', NULL, NULL
FROM (VALUES
    ('99900000000010','zq10','h13'), ('99900000000011','zq11','h14'),
    ('99900000000012','zq12','h15'), ('99900000000013','zq13','h16'),
    ('99900000000014','zq14','h17'), ('99900000000015','zq15','h18'),
    ('99900000000016','zq16','h19'), ('99900000000017','zq17','h20'),
    ('99900000000018','zq18','h21'), ('99900000000019','zq19','h22')
) v(cnpj, doc, h);

INSERT INTO public.cvm_fre_debt_terms_extracted
    (cnpj_cia, data_refer, versao, id_documento, row_hash, prompt_version, extraction_class,
     char_start, char_end, span_text, serie, model_id)
SELECT v.cnpj, '2026-01-01', 1, v.doc, v.h, '2', 'taxa', 0, 1, 'x', 'unica', 'test'
FROM (VALUES
    ('99900000000010','zq10','h13'), ('99900000000011','zq11','h14'),
    ('99900000000012','zq12','h15'), ('99900000000013','zq13','h16'),
    ('99900000000014','zq14','h17'), ('99900000000015','zq15','h18'),
    ('99900000000016','zq16','h19'), ('99900000000017','zq17','h20'),
    ('99900000000018','zq18','h21'), ('99900000000019','zq19','h22')
) v(cnpj, doc, h);

DO $$
DECLARE
    want RECORD;
    got  RECORD;
BEGIN
    FOR want IN SELECT * FROM (VALUES
        ('h1', 'matched',         'ZQAA20'),  -- stock ticker letters
        ('h2', 'matched',         'ZQBB11'),  -- printed code wins over the name
        ('h3', 'ambiguous',       NULL),      -- no series: ZQCC11 and ZQCC21
        ('h4', 'no_traded_code',  NULL),      -- last trade before the issue date
        ('h5', 'no_issue_number', NULL),
        ('h6', 'no_issuer',       NULL),
        ('h7', 'ambiguous',       NULL),      -- issue 1, but issue 11 also filed
        ('h8', 'ambiguous',       NULL),      -- issue 11, same clash, no printed code
        ('h9', 'matched',         'ZQEE11'),  -- issue 11 that prints its code
        ('h10', 'matched',        'ZQFF11'),  -- traded only in fact_credit_observation
        ('h11', 'matched',        'ZQGG11'),  -- last trade (after the issue) there too
        ('h12', 'no_issuer',      NULL),      -- its only fact has no capture link
        ('h13', 'matched',        'ZQJJ11'),  -- latest capture's issuer name (legacy)
        ('h14', 'no_issuer',      NULL),      -- the earlier capture's name
        ('h15', 'matched',        'ZQKK11'),  -- latest capture, lower id (new table)
        ('h16', 'no_issuer',      NULL),
        ('h17', 'matched',        'ZQLL11'),  -- same observed_at: higher capture_id
        ('h18', 'no_issuer',      NULL),
        ('h19', 'matched',        'ZQMM11'),  -- the later capture is in the new table
        ('h20', 'no_issuer',      NULL),
        ('h21', 'matched',        'ZQNN11'),  -- complete capture over a later failed run
        ('h22', 'no_issuer',      NULL)
    ) w(h, status, code)
    LOOP
        SELECT match_status, instrument_code INTO got
          FROM vw_fre_debt_terms_ticker WHERE row_hash = want.h;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'fre ticker %: no row', want.h;
        END IF;
        IF got.match_status IS DISTINCT FROM want.status
           OR got.instrument_code IS DISTINCT FROM want.code THEN
            RAISE EXCEPTION 'fre ticker %: expected % %, got % %',
                want.h, want.status, want.code, got.match_status, got.instrument_code;
        END IF;
    END LOOP;

    IF has_table_privilege('anon', 'vw_fre_debt_terms_ticker', 'SELECT') THEN
        RAISE EXCEPTION 'fre ticker: anon can read the internal view';
    END IF;
    RAISE NOTICE 'vw_fre_debt_terms_ticker: 22 cases pass';
END
$$;

ROLLBACK;

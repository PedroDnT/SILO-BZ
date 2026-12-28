-- Synthetic data only; no retained market records, all writes roll back.
-- row_sha256 is distinct per source row, as the real hash of the whole row is:
-- facts stored once per row (migration 103, #1388) are joined by it.
BEGIN;
INSERT INTO public.b3_credit_capture
(capture_id,source,requested_from,requested_to,observed_at,source_url,payload_sha256,
 raw_csv,status,expected_dates,delivered_dates,missing_dates,source_rows,debenture_rows,dropped_rows)
SELECT ('cccccccc-0000-4000-8000-' || lpad(i::text,12,'0'))::uuid,
 'b3_bdi_consolidated_records','2001-01-02','2001-01-02',
 ('2020-01-0' || CASE WHEN i=5 THEN 8 ELSE i END || ' 10:00+00')::timestamptz,'test://credit',repeat('a',64),'synthetic',
 CASE WHEN i=3 THEN 'incomplete' ELSE 'complete' END,
 '["2001-01-02"]'::jsonb,'["2001-01-02"]'::jsonb,
 CASE WHEN i=3 THEN '["2001-01-02"]'::jsonb ELSE '[]'::jsonb END,1,0,0
FROM generate_series(1,5) i;
-- Snapshot 1 has two settlements and two classifications; snapshot 2 REMOVES KEEP01.
INSERT INTO public.fact_credit_market
(capture_id,source,instrument_code,trade_date,settlement_date,trade_classification,
 isin,issuer_name,metric,unit,value,row_sha256)
SELECT ('cccccccc-0000-4000-8000-' || lpad(s.i::text,12,'0'))::uuid,
 'b3_bdi_consolidated_records',s.code,'2001-01-02', '2001-01-02'::date+s.days,
 s.classification,'BRTESTDB0001','Synthetic issuer',m.metric,m.unit,
 CASE WHEN m.metric='reference_price' THEN NULL ELSE s.amount END,
 encode(sha256(convert_to(concat_ws('|',s.code,s.days,s.classification,s.amount),'UTF8')),'hex')
FROM (VALUES (1,'KEEP01',0,'EXTRAGRUPO',10),(1,'KEEP01',1,'EXTRAGRUPO',20),
 (1,'KEEP01',0,'INTRAGRUPO',30),(1,'OTHR01',0,'EXTRAGRUPO',40),
 (2,'OTHR01',0,'EXTRAGRUPO',50),(3,'KEEP01',0,'EXTRAGRUPO',999),
 (4,'KEEP01',0,'EXTRAGRUPO',60)) s(i,code,days,classification,amount)
CROSS JOIN (VALUES ('quantity','units'),('min_price','BRL/unit'),('avg_price','BRL/unit'),
 ('max_price','BRL/unit'),('last_price','BRL/unit'),('reference_price','BRL/unit'),
 ('trade_count','trades'),('volume_brl','BRL'),('oscillation_pct','percent')) m(metric,unit);
-- 1001 distinct groups on a single date prove a date-only cap cannot trim groups.
INSERT INTO public.fact_credit_market
(capture_id,source,instrument_code,trade_date,settlement_date,trade_classification,
 metric,unit,value,row_sha256)
SELECT 'cccccccc-0000-4000-8000-000000000005','b3_bdi_consolidated_records','CAPS01',
 '2001-01-02','2001-01-02'::date+i,'EXTRAGRUPO',m.metric,m.unit,1,
 encode(sha256(convert_to('CAPS01|'||i,'UTF8')),'hex')
FROM generate_series(1,1001) i CROSS JOIN
 (VALUES ('quantity','units'),('min_price','BRL/unit'),('avg_price','BRL/unit'),
 ('max_price','BRL/unit'),('last_price','BRL/unit'),('reference_price','BRL/unit'),
 ('trade_count','trades'),('volume_brl','BRL'),('oscillation_pct','percent')) m(metric,unit);
UPDATE public.b3_credit_capture c SET debenture_rows=(SELECT count(*)/9 FROM public.fact_credit_market f WHERE f.capture_id=c.capture_id)
WHERE c.capture_id::text LIKE 'cccccccc-0000-4000-8000-%';
INSERT INTO public.cvm_ingest_log(run_id,entity,doc_type,status,rows_upserted,started_at,finished_at)
SELECT c.capture_id,'b3','credit_consolidated','ok',c.debenture_rows*9,
 c.observed_at-interval '1 minute',c.observed_at+CASE WHEN c.capture_id::text LIKE '%000004' THEN interval '2 days' ELSE interval '1 minute' END
FROM public.b3_credit_capture c WHERE c.capture_id::text LIKE 'cccccccc-0000-4000-8000-%';
-- Untagged legacy capture, a proven gap, a failed audit and a later correction.
INSERT INTO public.b3_credit_capture
(capture_id,source,requested_from,requested_to,observed_at,source_url,payload_sha256,
 raw_csv,status,expected_dates,delivered_dates,missing_dates,source_rows,debenture_rows,
 dropped_rows,debenture_gap_dates)
SELECT ('bbbbbbbb-0000-4000-8000-' || lpad(i::text,12,'0'))::uuid,
 'b3_bdi_consolidated_records','2001-01-03','2001-01-03',
 ('2020-01-0' || i || ' 10:00+00')::timestamptz,'test://credit',repeat('d',64),'synthetic',
 'complete','["2001-01-03"]','["2001-01-03"]','[]',1,CASE WHEN i>=3 THEN 1 ELSE 0 END,0,
 CASE i WHEN 1 THEN NULL WHEN 2 THEN '["2001-01-03"]'::jsonb ELSE '[]'::jsonb END
FROM generate_series(1,4) i;
INSERT INTO public.fact_credit_market
(capture_id,source,instrument_code,trade_date,settlement_date,trade_classification,
 metric,unit,value,row_sha256)
SELECT ('bbbbbbbb-0000-4000-8000-' || lpad(s.i::text,12,'0'))::uuid,
 f.source,f.instrument_code,'2001-01-03','2001-01-03',f.trade_classification,
 f.metric,f.unit,f.value,encode(sha256(convert_to(f.row_sha256||'|2001-01-03','UTF8')),'hex')
FROM public.fact_credit_market f CROSS JOIN (VALUES (3),(4)) s(i)
WHERE f.capture_id='cccccccc-0000-4000-8000-000000000001' AND f.instrument_code='KEEP01'
  AND f.settlement_date='2001-01-02' AND f.trade_classification='EXTRAGRUPO';
INSERT INTO public.cvm_ingest_log(run_id,entity,doc_type,status,rows_upserted,started_at,finished_at)
SELECT c.capture_id,'b3','credit_consolidated',
 CASE WHEN c.capture_id::text LIKE '%000003' THEN 'error' ELSE 'ok' END,
 c.debenture_rows*9,c.observed_at-interval '1 minute',c.observed_at+interval '1 minute'
FROM public.b3_credit_capture c WHERE c.capture_id::text LIKE 'bbbbbbbb-0000-4000-8000-%';
-- A status page also refuses oversized windows instead of serving a partial list.
WITH dates AS (
 SELECT jsonb_agg(to_char(DATE '2002-01-01'+i,'YYYY-MM-DD') ORDER BY i) AS days
 FROM generate_series(0,1000) i
)
INSERT INTO public.b3_credit_capture
(capture_id,source,requested_from,requested_to,observed_at,source_url,payload_sha256,
 raw_csv,status,expected_dates,delivered_dates,missing_dates,source_rows,debenture_rows,
 dropped_rows,debenture_gap_dates)
SELECT 'bbbbbbbb-0000-4000-8000-000000000005','b3_bdi_consolidated_records',
 '2002-01-01',DATE '2002-01-01'+1000,'2020-01-05 10:00+00','test://credit',
 repeat('e',64),'synthetic','complete',days,days,'[]',1001,0,0,days
FROM dates;
INSERT INTO public.cvm_ingest_log(run_id,entity,doc_type,status,rows_upserted,started_at,finished_at)
VALUES ('bbbbbbbb-0000-4000-8000-000000000005','b3','credit_consolidated','ok',0,
        '2020-01-05 09:59+00','2020-01-05 10:01+00');
DO $test$
DECLARE n INT; amount NUMERIC; role_name TEXT; bad TEXT;
BEGIN
 SELECT count(*),sum(volume_brl) INTO n,amount FROM api.credit_market_history(' keep01 ','2001-01-02','2001-01-02','2020-01-01 11:00+00');
 IF n<>3 OR amount<>60 THEN RAISE EXCEPTION 'full grain lost: %/%',n,amount; END IF;
 IF EXISTS (SELECT 1 FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02','2020-01-01 11:00+00') WHERE reference_price IS NOT NULL OR units->>'volume_brl'<>'BRL') THEN RAISE EXCEPTION 'NULL or units changed'; END IF;
 SELECT count(*) INTO n FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02','2020-01-02 11:00+00');
 IF n<>0 THEN RAISE EXCEPTION 'removed instrument resurrected'; END IF;
 SELECT count(*) INTO n FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02','2020-01-04 11:00+00');
 IF n<>0 THEN RAISE EXCEPTION 'partial or unfinished capture accepted'; END IF;
 -- Late audit is still too late at the prior cutoff; at completion it becomes eligible.
 SELECT count(*),sum(volume_brl) INTO n,amount FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02','2020-01-07 11:00+00');
 -- Snapshot 4 becomes visible only after its audit finishes; snapshot 5 later removes it.
 IF n<>1 OR amount<>60 THEN RAISE EXCEPTION 'late audit availability violated'; END IF;
 SELECT count(*) INTO n FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02','2020-01-08 11:00+00');
 IF n<>0 THEN RAISE EXCEPTION 'global snapshot selection violated'; END IF;
 SELECT count(*) INTO n FROM api.credit_market_history('OTHR01','1999-01-01','1999-02-01','2020-01-02 11:00+00');
 IF n<>0 THEN RAISE EXCEPTION 'empty window fabricated'; END IF;
 BEGIN PERFORM * FROM api.credit_market_history('CAPS01','2001-01-02','2001-01-02','2020-01-05 09:00+00'); RAISE EXCEPTION 'future code recognized'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 BEGIN PERFORM * FROM api.credit_market_history('CAPS01','2001-01-02','2001-01-02','2020-01-08 11:00+00'); RAISE EXCEPTION 'cap silently trimmed'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 BEGIN PERFORM * FROM api.credit_market_history('NOPE01','2001-01-02','2001-01-02'); RAISE EXCEPTION 'unknown accepted'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 BEGIN PERFORM * FROM api.credit_market_history('KEEP01',NULL,'2001-01-02'); RAISE EXCEPTION 'null window accepted'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 BEGIN PERFORM * FROM api.credit_market_history('KEEP01','2001-01-03','2001-01-02'); RAISE EXCEPTION 'reverse window accepted'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 BEGIN PERFORM * FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02',NULL); RAISE EXCEPTION 'null cutoff accepted'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 BEGIN PERFORM * FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02','infinity'); RAISE EXCEPTION 'infinite cutoff accepted'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 SELECT publication_status INTO bad
 FROM api.credit_market_session_status('2001-01-02','2001-01-02','2020-01-01 11:00+00')
 WHERE capture_id='cccccccc-0000-4000-8000-000000000001';
 IF bad IS DISTINCT FROM 'published' THEN
     RAISE EXCEPTION 'stored audited legacy debentures did not prove publication: %',bad;
 END IF;
 IF EXISTS (SELECT 1 FROM api.credit_market_session_status('2001-01-03','2001-01-03','2020-01-01 11:00+00')) THEN
     RAISE EXCEPTION 'untagged legacy capture became publication proof';
 END IF;
 SELECT publication_status INTO bad
 FROM api.credit_market_session_status('2001-01-02','2001-01-03','2020-01-03 11:00+00')
 WHERE trade_date='2001-01-03' AND capture_id='bbbbbbbb-0000-4000-8000-000000000002';
 IF bad IS DISTINCT FROM 'not_published_by_source' THEN
     RAISE EXCEPTION 'gap missing or failed audit superseded it: %',bad;
 END IF;
 IF EXISTS (SELECT 1 FROM api.credit_market_history('KEEP01','2001-01-03','2001-01-03','2020-01-03 11:00+00')) THEN
     RAISE EXCEPTION 'publication gap became a trade observation';
 END IF;
 SELECT publication_status INTO bad
 FROM api.credit_market_session_status('2001-01-03','2001-01-03','2020-01-04 11:00+00')
 WHERE capture_id='bbbbbbbb-0000-4000-8000-000000000004';
 IF bad IS DISTINCT FROM 'published' THEN RAISE EXCEPTION 'audited correction did not clear gap: %',bad; END IF;
 SELECT count(*) INTO n FROM api.credit_market_history('KEEP01','2001-01-03','2001-01-03','2020-01-04 11:00+00');
 IF n<>1 THEN RAISE EXCEPTION 'corrected observation missing: %',n; END IF;
 BEGIN
     PERFORM * FROM api.credit_market_session_status('2002-01-01',DATE '2002-01-01'+1000,'2020-01-05 11:00+00');
     RAISE EXCEPTION 'status cap silently trimmed';
 EXCEPTION WHEN invalid_parameter_value THEN
     IF SQLERRM NOT LIKE 'credit_market_session_status: refused, this request would return more than 1000 rows.%' THEN RAISE; END IF;
 END;
 FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
 IF has_function_privilege(role_name,'api.credit_market_captures(date,date,timestamptz)','EXECUTE') THEN RAISE EXCEPTION 'internal capture selector exposed'; END IF;
 IF has_function_privilege(role_name,'api.credit_market_session_status(date,date,timestamptz)','EXECUTE')
    IS DISTINCT FROM (role_name IN ('silo_api','api_gateway')) THEN
   RAISE EXCEPTION 'unexpected credit_market_session_status access for %', role_name;
 END IF;
 END LOOP;
 FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
 IF has_table_privilege(role_name,'public.b3_credit_capture','SELECT') OR has_table_privilege(role_name,'public.fact_credit_market','SELECT') THEN RAISE EXCEPTION 'landing exposed'; END IF;
 IF has_function_privilege(role_name,'api.credit_market_history(text,date,date,timestamptz)','EXECUTE')
    IS DISTINCT FROM (role_name IN ('silo_api','api_gateway')) THEN
   RAISE EXCEPTION 'unexpected credit_market_history access for %', role_name;
 END IF;
 END LOOP;
END $test$;
-- #1388: the same answers after the fixture moves to facts stored once per
-- source row (fact_credit_observation) plus each capture's links to them
-- (b3_credit_capture_row). Record every answer, convert, read again, compare.
CREATE TEMP TABLE credit_probe ON COMMIT DROP AS
SELECT code, cutoff
FROM unnest(ARRAY['KEEP01','OTHR01']) code
CROSS JOIN unnest(ARRAY['2020-01-01 11:00+00','2020-01-02 11:00+00','2020-01-03 11:00+00',
  '2020-01-04 11:00+00','2020-01-05 11:00+00','2020-01-07 11:00+00',
  '2020-01-08 11:00+00']::timestamptz[]) cutoff;
CREATE TEMP TABLE history_before ON COMMIT DROP AS
SELECT p.code, p.cutoff, h.*
FROM credit_probe p
CROSS JOIN LATERAL api.credit_market_history(p.code,'2001-01-02','2001-01-03',p.cutoff) h;
CREATE TEMP TABLE status_before ON COMMIT DROP AS
SELECT p.cutoff, s.*
FROM (SELECT DISTINCT cutoff FROM credit_probe) p
CROSS JOIN LATERAL api.credit_market_session_status('2001-01-02','2001-01-03',p.cutoff) s;
DO $convert$
DECLARE legacy INT; stored INT; linked INT; clash INT;
BEGIN
 SELECT count(*) INTO legacy FROM public.fact_credit_market
 WHERE capture_id::text ~ '^(bbbbbbbb|cccccccc)-0000-4000-8000-';
 -- One value and unit per (natural key, row_sha256), or the move would merge rows.
 SELECT count(*) INTO clash FROM (
     SELECT 1 FROM public.fact_credit_market
     WHERE capture_id::text ~ '^(bbbbbbbb|cccccccc)-0000-4000-8000-'
     GROUP BY instrument_code,trade_date,settlement_date,trade_classification,metric,row_sha256
     HAVING count(DISTINCT (source,isin,issuer_name,unit,value)) > 1
         OR count(*) FILTER (WHERE value IS NULL) NOT IN (0, count(*))) g;
 IF clash <> 0 THEN RAISE EXCEPTION 'fixture rows clash on their row hash: %',clash; END IF;
 INSERT INTO public.fact_credit_observation
 (source,instrument_code,trade_date,settlement_date,trade_classification,isin,issuer_name,
  metric,unit,value,row_sha256)
 SELECT DISTINCT source,instrument_code,trade_date,settlement_date,trade_classification,
        isin,issuer_name,metric,unit,value,decode(row_sha256,'hex')
 FROM public.fact_credit_market
 WHERE capture_id::text ~ '^(bbbbbbbb|cccccccc)-0000-4000-8000-';
 INSERT INTO public.b3_credit_capture_row (capture_id,trade_date,row_sha256)
 SELECT DISTINCT capture_id,trade_date,decode(row_sha256,'hex') FROM public.fact_credit_market
 WHERE capture_id::text ~ '^(bbbbbbbb|cccccccc)-0000-4000-8000-';
 DELETE FROM public.fact_credit_market
 WHERE capture_id::text ~ '^(bbbbbbbb|cccccccc)-0000-4000-8000-';
 SELECT count(*) INTO stored FROM public.fact_credit_observation
 WHERE instrument_code IN ('KEEP01','OTHR01','CAPS01');
 SELECT count(*) INTO linked FROM public.fact_credit_market_full
 WHERE capture_id::text ~ '^(bbbbbbbb|cccccccc)-0000-4000-8000-';
 -- Captures 3 and 4 of 2001-01-03 held the same row: it is stored once now.
 IF stored <> legacy - 9 OR linked <> legacy THEN
     RAISE EXCEPTION 'facts not stored once per row: legacy %, stored %, linked %',legacy,stored,linked;
 END IF;
END $convert$;
DO $same$
DECLARE n INT; total INT;
BEGIN
 SELECT count(*) INTO total FROM history_before;
 IF total = 0 THEN RAISE EXCEPTION 'history probe read nothing'; END IF;
 SELECT count(*) INTO n FROM (
     (SELECT * FROM history_before
      EXCEPT ALL
      SELECT p.code, p.cutoff, h.* FROM credit_probe p
      CROSS JOIN LATERAL api.credit_market_history(p.code,'2001-01-02','2001-01-03',p.cutoff) h)
     UNION ALL
     (SELECT p.code, p.cutoff, h.* FROM credit_probe p
      CROSS JOIN LATERAL api.credit_market_history(p.code,'2001-01-02','2001-01-03',p.cutoff) h
      EXCEPT ALL
      SELECT * FROM history_before)) d;
 IF n <> 0 THEN RAISE EXCEPTION 'credit_market_history changed after the move: % rows of %',n,total; END IF;
 SELECT count(*) INTO total FROM status_before;
 IF total = 0 THEN RAISE EXCEPTION 'status probe read nothing'; END IF;
 SELECT count(*) INTO n FROM (
     (SELECT * FROM status_before
      EXCEPT ALL
      SELECT p.cutoff, s.* FROM (SELECT DISTINCT cutoff FROM credit_probe) p
      CROSS JOIN LATERAL api.credit_market_session_status('2001-01-02','2001-01-03',p.cutoff) s)
     UNION ALL
     (SELECT p.cutoff, s.* FROM (SELECT DISTINCT cutoff FROM credit_probe) p
      CROSS JOIN LATERAL api.credit_market_session_status('2001-01-02','2001-01-03',p.cutoff) s
      EXCEPT ALL
      SELECT * FROM status_before)) d;
 IF n <> 0 THEN RAISE EXCEPTION 'credit_market_session_status changed after the move: % rows of %',n,total; END IF;
 -- The removal still holds, and the refusals still refuse.
 SELECT count(*) INTO n FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02','2020-01-02 11:00+00');
 IF n<>0 THEN RAISE EXCEPTION 'removed instrument resurrected after the move'; END IF;
 BEGIN PERFORM * FROM api.credit_market_history('CAPS01','2001-01-02','2001-01-02','2020-01-05 09:00+00'); RAISE EXCEPTION 'future code recognized after the move'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 BEGIN PERFORM * FROM api.credit_market_history('CAPS01','2001-01-02','2001-01-02','2020-01-08 11:00+00'); RAISE EXCEPTION 'cap silently trimmed after the move'; EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
 IF EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname IN ('anon','authenticated','silo_api')
     AND (has_table_privilege(r.rolname,'public.fact_credit_observation','SELECT')
          OR has_table_privilege(r.rolname,'public.b3_credit_capture_row','SELECT')
          OR has_table_privilege(r.rolname,'public.fact_credit_market_full','SELECT'))) THEN
     RAISE EXCEPTION 'new credit landing tables exposed';
 END IF;
END $same$;
SET LOCAL ROLE api_gateway;
SELECT * FROM api.credit_market_history('KEEP01','2001-01-02','2001-01-02','2020-01-01 11:00+00');
SELECT * FROM api.credit_market_session_status('2001-01-03','2001-01-03','2020-01-03 11:00+00');
RESET ROLE;
ROLLBACK;

-- =============================================================================
-- 46_vw_fre_debt_terms_ticker.sql
-- vw_fre_debt_terms_ticker: the B3 debenture code of each series that the FRE
-- debt-terms extractor read (#1212, cvm_fre_debt_terms_extracted, migration 88).
-- INTERNAL: no client grant, like the table it reads.
--
-- WHY A RULE AND NOT A COLUMN. CVM's FRE row has no ticker or ISIN. A B3
-- debenture code is the issuer's 4 letters, the series, then the last digit
-- of the issue number: CEPE20 is the 10th issue, 2nd series. Checked on the 121
-- FRE rows that print their own code (2026-12-01): issue digit 85 of 85, series
-- 51 of 53. The view's own result on those rows (2026-12-01): every matched
-- code equals the printed code, a typo of it (LTMP16 filed for LMTP16), or the
-- issuer's older letters (VERO11 filed, B3 trades it as ANET11, both VERO S.A.).
-- Overall: 342 of 1,389 series rows matched, 58 ambiguous, 330 codes
-- (38 of the ambiguous rows share an issue digit with another issue).
--
-- HOW A ROW IS MATCHED
-- 1. Issuer letters: a traded code printed in the FRE row, the company's stock
--    ticker prefix (cia_ticker), or the company name equal to the B3 issuer
--    name (accents, punctuation and a final "S A" dropped). `prefix_sources`
--    says which. A printed code, when there is one, overrides the other two.
-- 2. Issue number and series: from the FRE `identificacao` field (a filed
--    field, not model output); the series falls back to the extractor's
--    `serie` label.
-- 3. A candidate is a code that traded on B3 (fact_credit_market and, from
--    migration 103, fact_credit_observation; since
--    2025-04-14) with those digits, and that last traded on or after the
--    issue date. One candidate: `instrument_code` is set. Two or more (issue 1
--    and issue 11 share a digit; a row with no series): `ambiguous`, no code.
--    When the company filed another issue with the same last digit
--    (`issue_digit_clash`), one candidate is `ambiguous` too, unless the row
--    prints that code.
--    Null stays null: nothing is guessed.
-- 4. The B3 issuer name is the one of the code's last trade date. When two
--    captures of that date print different names, the latest complete
--    capture wins, then the latest other one (observed_at, then capture_id),
--    in either fact table (#1394). A run that failed after linking its rows
--    never overrides a complete capture of the same date.
--
-- GRAIN. One row per (id_documento, row_hash, prompt_version, serie) present in
-- cvm_fre_debt_terms_extracted. Join on those four (serie IS NOT DISTINCT FROM).
--
-- SPEED. The distinct B3 codes come from a skip scan over
-- idx_credit_market_instrument_date (about 0.4 s for 2,500 codes), not a
-- scan of the 4.4 M rows, and one over uq_fact_credit_observation.
-- =============================================================================

BEGIN;
SET statement_timeout = '60s';

DROP VIEW IF EXISTS vw_fre_debt_terms_ticker;

CREATE VIEW vw_fre_debt_terms_ticker AS
WITH RECURSIVE codes AS (
    (SELECT f.instrument_code FROM public.fact_credit_market f ORDER BY f.instrument_code LIMIT 1)
    UNION ALL
    SELECT (SELECT f.instrument_code FROM public.fact_credit_market f
             WHERE f.instrument_code > c.instrument_code ORDER BY f.instrument_code LIMIT 1)
      FROM codes c WHERE c.instrument_code IS NOT NULL
),
-- Captures since migration 103 store facts once in fact_credit_observation
-- (#1388); the same skip scan over its unique index, then both code lists.
-- A fact counts only once a capture links it, as a legacy fact has a capture:
-- a run that failed between its facts and its links adds no code.
observed_codes AS (
    (SELECT o.instrument_code FROM public.fact_credit_observation o
      WHERE EXISTS (SELECT 1 FROM public.b3_credit_capture_row r
                     WHERE r.row_sha256 = o.row_sha256 AND r.trade_date = o.trade_date)
      ORDER BY o.instrument_code LIMIT 1)
    UNION ALL
    SELECT (SELECT o.instrument_code FROM public.fact_credit_observation o
             WHERE o.instrument_code > n.instrument_code
               AND EXISTS (SELECT 1 FROM public.b3_credit_capture_row r
                            WHERE r.row_sha256 = o.row_sha256 AND r.trade_date = o.trade_date)
             ORDER BY o.instrument_code LIMIT 1)
      FROM observed_codes n WHERE n.instrument_code IS NOT NULL
),
all_codes AS (
    SELECT instrument_code FROM codes
    UNION
    SELECT instrument_code FROM observed_codes
),
b3 AS (
    SELECT c.instrument_code,
           left(c.instrument_code, 4)                 AS pfx,
           substr(c.instrument_code, 5, 1)::int       AS series_digit,
           substr(c.instrument_code, 6, 1)::int       AS issue_digit,
           l.trade_date                               AS last_trade_date,
           regexp_replace(btrim(regexp_replace(upper(translate(l.issuer_name,
               'ÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇáàâãäéèêëíìîïóòôõöúùûüç',
               'AAAAAEEEEIIIIOOOOOUUUUCAAAAAEEEEIIIIOOOOOUUUUC')), '[^A-Z0-9]+', ' ', 'g')),
               ' (S A|SA)$', '')                      AS name_key
      FROM all_codes c
      -- The issuer name of the last trade date; two captures of that date that
      -- disagree on the name resolve to the latest complete capture, then the
      -- latest other one (observed_at, then
      -- capture_id), never to whichever row comes first (#1394). Each arm finds
      -- the date by the index first, then reads only that date's rows. The
      -- legacy arm picks the capture from the index (it holds capture_id) and
      -- reads one heap row of it, not every capture's rows (2.8 s, not 7.8 s,
      -- on production, 2026-12-11).
      CROSS JOIN LATERAL (
          SELECT x.trade_date, x.issuer_name FROM (
              (SELECT w.trade_date,
                      (SELECT f.issuer_name FROM public.fact_credit_market f
                        WHERE f.instrument_code = c.instrument_code AND f.trade_date = w.trade_date
                          AND f.capture_id = w.capture_id LIMIT 1) AS issuer_name,
                      w.complete, w.observed_at, w.capture_id
                 FROM (SELECT f2.trade_date, k.status = 'complete' AS complete,
                              k.observed_at, k.capture_id
                         FROM public.fact_credit_market f2
                         JOIN public.b3_credit_capture k ON k.capture_id = f2.capture_id
                        WHERE f2.instrument_code = c.instrument_code
                          AND f2.trade_date = (SELECT f3.trade_date FROM public.fact_credit_market f3
                                                WHERE f3.instrument_code = c.instrument_code
                                                ORDER BY f3.trade_date DESC LIMIT 1)
                        ORDER BY k.status = 'complete' DESC, k.observed_at DESC,
                                 k.capture_id DESC LIMIT 1) w)
              UNION ALL
              (SELECT o.trade_date, o.issuer_name, k.status = 'complete' AS complete,
                      k.observed_at, k.capture_id
                 FROM public.fact_credit_observation o
                 JOIN public.b3_credit_capture_row r
                   ON r.row_sha256 = o.row_sha256 AND r.trade_date = o.trade_date
                 JOIN public.b3_credit_capture k ON k.capture_id = r.capture_id
                WHERE o.instrument_code = c.instrument_code
                  AND o.trade_date = (SELECT o2.trade_date FROM public.fact_credit_observation o2
                                       WHERE o2.instrument_code = c.instrument_code
                                         AND EXISTS (SELECT 1 FROM public.b3_credit_capture_row r2
                                                      WHERE r2.row_sha256 = o2.row_sha256
                                                        AND r2.trade_date = o2.trade_date)
                                       ORDER BY o2.trade_date DESC LIMIT 1)
                ORDER BY k.status = 'complete' DESC, k.observed_at DESC,
                         k.capture_id DESC LIMIT 1)
          ) x
           ORDER BY x.trade_date DESC, x.complete DESC, x.observed_at DESC,
                    x.capture_id DESC LIMIT 1) l
     WHERE c.instrument_code ~ '^[A-Z]{4}[0-9]{2}$'
),
src AS (
    SELECT DISTINCT e.cnpj_cia, e.id_documento, e.row_hash, e.prompt_version, e.serie,
           o.identificacao, o.data_emissao, o.caracteristicas_divida
      FROM public.cvm_fre_debt_terms_extracted e
      JOIN public.cvm_fre_outro_valor_mobiliario o
        ON o.id_documento = e.id_documento AND o.row_hash = e.row_hash
),
parsed AS (
    SELECT s.*,
           (regexp_match(s.identificacao, '(\d+)\s*[ªº°oa]?\s*(\([^)]*\)\s*)?emiss', 'i'))[1]::int AS issue_number,
           -- A row that names one series in its title is that series, whatever the
           -- model's series label says ("5ª Emissão - 2ª Série: CEBD25"). A title
           -- that lists several series leaves the label to decide.
           COALESCE(
               CASE WHEN s.identificacao ~* 's[ée]rie\s+[úu]nica|[úu]nica\s+s[ée]rie' THEN 1 END,
               CASE WHEN (SELECT count(*) FROM regexp_matches(s.identificacao, '\d+\s*[ªº°oa]?\s*s[ée]rie', 'gi')) = 1
                    THEN (regexp_match(s.identificacao, '(\d+)\s*[ªº°oa]?\s*s[ée]rie', 'i'))[1]::int END,
               CASE WHEN s.serie ~ '^[0-9]+$' THEN s.serie::int WHEN s.serie = 'unica' THEN 1 END
           ) AS series_number
      FROM src s
),
company AS (
    SELECT DISTINCT ON (cc.cnpj_cia) cc.cnpj_cia,
           regexp_replace(btrim(regexp_replace(upper(translate(cc.denom_cia,
               'ÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇáàâãäéèêëíìîïóòôõöúùûüç',
               'AAAAAEEEEIIIIOOOOOUUUUCAAAAAEEEEIIIIOOOOOUUUUC')), '[^A-Z0-9]+', ' ', 'g')),
               ' (S A|SA)$', '') AS name_key
      FROM public.cia_company cc
     WHERE cc.cnpj_cia IN (SELECT cnpj_cia FROM src)
     ORDER BY cc.cnpj_cia
),
printed AS (
    -- traded codes printed in the FRE row itself
    SELECT DISTINCT s.id_documento, s.row_hash, b.instrument_code, b.pfx
      FROM src s
     CROSS JOIN LATERAL regexp_matches(coalesce(s.identificacao, '') || ' ' || coalesce(s.caracteristicas_divida, ''),
                                       '\m([A-Z]{4}[0-9]{2})\M', 'g') m
      JOIN b3 b ON b.instrument_code = m[1]
),
prefixes AS (
    SELECT DISTINCT pr.id_documento, pr.row_hash, pr.pfx, 'printed'::text AS source
      FROM printed pr
    UNION
    -- the company's stock ticker prefix, when B3 lists debentures under it
    SELECT DISTINCT s.id_documento, s.row_hash, left(t.codneg, 4), 'stock_ticker'
      FROM src s
      JOIN public.cia_ticker t ON t.cnpj_cia = s.cnpj_cia
     WHERE left(t.codneg, 4) IN (SELECT pfx FROM b3)
    UNION
    -- the company name equals the B3 issuer name
    SELECT DISTINCT s.id_documento, s.row_hash, b.pfx, 'issuer_name'
      FROM src s
      JOIN company co ON co.cnpj_cia = s.cnpj_cia
      JOIN b3 b ON b.name_key = co.name_key AND co.name_key <> ''
),
cand AS (
    SELECT p.id_documento, p.row_hash, p.prompt_version, p.serie, b.instrument_code, b.last_trade_date
      FROM parsed p
      -- A code printed in the row decides the issuer letters on its own: the
      -- company name or stock ticker can point at a sister issuer ("VERO11"
      -- filed by a company whose name matches ANET).
      JOIN (SELECT DISTINCT id_documento, row_hash, pfx FROM prefixes x1
             WHERE x1.source = 'printed'
                OR NOT EXISTS (SELECT 1 FROM prefixes x2
                                WHERE x2.id_documento = x1.id_documento AND x2.row_hash = x1.row_hash
                                  AND x2.source = 'printed')) x
        ON x.id_documento = p.id_documento AND x.row_hash = p.row_hash
      JOIN b3 b
        ON b.pfx = x.pfx
       AND b.issue_digit = p.issue_number % 10
       AND (p.series_number IS NULL OR b.series_digit = p.series_number % 10)
       AND (p.data_emissao IS NULL OR b.last_trade_date >= p.data_emissao)
)
SELECT p.cnpj_cia, p.id_documento, p.row_hash, p.prompt_version, p.serie,
       p.issue_number, p.series_number,
       (SELECT array_agg(DISTINCT x.pfx ORDER BY x.pfx) FROM prefixes x
         WHERE x.id_documento = p.id_documento AND x.row_hash = p.row_hash)     AS issuer_prefixes,
       (SELECT array_agg(DISTINCT x.source ORDER BY x.source) FROM prefixes x
         WHERE x.id_documento = p.id_documento AND x.row_hash = p.row_hash)     AS prefix_sources,
       k.codes                                                                  AS candidate_codes,
       p.issue_digit_clash,
       CASE WHEN k.decided THEN k.codes[1] END                                  AS instrument_code,
       CASE WHEN k.decided THEN k.last_trade END                                AS last_trade_date,
       CASE
           WHEN NOT EXISTS (SELECT 1 FROM prefixes x
                             WHERE x.id_documento = p.id_documento AND x.row_hash = p.row_hash) THEN 'no_issuer'
           WHEN p.issue_number IS NULL THEN 'no_issue_number'
           WHEN coalesce(cardinality(k.codes), 0) = 0 THEN 'no_traded_code'
           WHEN k.decided THEN 'matched'
           ELSE 'ambiguous'
       END                                                                      AS match_status
  FROM (
      -- Issues 1 and 11 (or 2 and 12) end in the same digit, so a code cannot
      -- tell them apart. When the same company filed another issue with the
      -- same last digit, one candidate is not proof: only a code printed in
      -- the row itself sets it.
      SELECT p0.*,
             EXISTS (SELECT 1 FROM parsed q
                      WHERE q.cnpj_cia = p0.cnpj_cia
                        AND q.issue_number <> p0.issue_number
                        AND q.issue_number % 10 = p0.issue_number % 10) AS issue_digit_clash
        FROM parsed p0
  ) p
  LEFT JOIN LATERAL (
      SELECT array_agg(DISTINCT c.instrument_code ORDER BY c.instrument_code) AS codes,
             max(c.last_trade_date) AS last_trade,
             count(DISTINCT c.instrument_code) = 1
             AND (NOT p.issue_digit_clash
                  OR bool_and(EXISTS (SELECT 1 FROM printed pr
                                       WHERE pr.id_documento = p.id_documento AND pr.row_hash = p.row_hash
                                         AND pr.instrument_code = c.instrument_code))) AS decided
        FROM cand c
       WHERE c.id_documento = p.id_documento AND c.row_hash = p.row_hash
         AND c.prompt_version = p.prompt_version AND c.serie IS NOT DISTINCT FROM p.serie
  ) k ON true;

COMMENT ON VIEW vw_fre_debt_terms_ticker IS
    'B3 debenture code of each FRE debt-terms series, by issuer letters + series + issue digit; internal (#1212).';

REVOKE ALL ON vw_fre_debt_terms_ticker FROM PUBLIC, anon, authenticated;

COMMIT;

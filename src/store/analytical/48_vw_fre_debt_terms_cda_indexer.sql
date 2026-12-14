-- =============================================================================
-- 48_vw_fre_debt_terms_cda_indexer.sql
-- vw_fre_debt_terms_cda_indexer: the debenture indexer that fund holdings
-- (CDA block 6, cvm_fi_cda_debentures) file for each FRE (issuer, maturity)
-- pair, beside the indexer the FRE debt-terms extractor read (#1212, table
-- cvm_fre_debt_terms_extracted, migration 88). A check and a fill for the
-- model's INDEXER only, with its own provenance (#1289, report on #1281).
-- INTERNAL: no client grant, like the tables it reads. It writes nothing.
--
-- INDEXER ONLY, NEVER THE RATE. The CDA rate fields hold each fund's own
-- purchase or mark rate, not the issue coupon (#1281: rows of one fund for
-- one debenture differ in rate in 207 of 207 pairs), so this view never reads
-- them. A row with titulo_posfx = 'N' names no indexer (its code is read as
-- NULL) and is NOT read as fixed-rate: #1281 found funds that put a floating
-- spread in the fixed-rate field.
--
-- THE CDA MONTH. One month, never every month:
--   * the setting silo.fre_cda_indexer_month (any day of the month), when set:
--       SET silo.fre_cda_indexer_month = '2026-08-01';
--   * else the newest complete month: the newest month whose count of CDA
--     rows for the FRE issuers reaches 90% of the median of the 12 months
--     before it (the /holdings rule, counted on rows of this slice). The
--     newest months fill in late: on 2026-12-02, 2026-09 and 2026-10 held
--     589 and 472 rows against 4,190 for 2026-08.
--   Only the month set, or else the last 27 months, of the FRE issuers' rows
--   is read, through idx_fi_cda_deb_emissor (CDA files the issuer CNPJ with
--   punctuation).
--
-- FRE SIDE. The rows the extractor read (cvm_fre_debt_terms_run): per source
-- row its newest prompt_version, and per company its newest FRE document read.
-- A pair is (cnpj_cia, data_vencimento). model_indexer is the one indexer of
-- the pair's non-conflict 'indexador' spans; two indexers, or conflict spans
-- only, leave it NULL.
--
-- RULES (null stays null, nothing is guessed):
--   * fre_ambiguous: more than one debenture source row of the document
--     (read by the extractor or not), or more than one series label, at the
--     same maturity. Then cda_indexer is NULL.
--   * cda_indexer: set only when EVERY CDA row of the pair in the month files
--     the same code and that code maps to the model's vocabulary
--     (DI1 -> DI, IAP -> IPCA, PRE -> PRE, IGM -> IGP-M; each checked against
--     the filed ds_indexador_posfx text on 2026-12-03). A row with no code, an
--     unmapped code (IPC is IPC/FIPE, OUT is "outros", any other) or a second
--     code makes it NULL; cda_codes shows what was filed (NULL as '(none)').
--   * agrees_with_model: NULL when either indexer is NULL.
--   * A second series that differs only in its coupon cannot be seen on the
--     CDA side: CDA has no series or instrument code.
--
-- GRAIN. One row per FRE pair, also when no fund held it that month
-- (cda_rows = 0).
-- =============================================================================

BEGIN;
SET statement_timeout = '60s';

DROP VIEW IF EXISTS vw_fre_debt_terms_cda_indexer;

CREATE VIEW vw_fre_debt_terms_cda_indexer AS
WITH fre_read AS (
    -- one reading per FRE source row: its newest prompt version
    SELECT DISTINCT ON (r.id_documento, r.row_hash)
           r.cnpj_cia, r.data_refer, r.versao, r.id_documento, r.row_hash, r.prompt_version
      FROM public.cvm_fre_debt_terms_run r
     ORDER BY r.id_documento, r.row_hash,
              CASE WHEN r.prompt_version ~ '^[0-9]+$' THEN r.prompt_version::int END DESC NULLS LAST,
              r.extracted_at DESC
),
fre_doc AS (
    -- the newest FRE document read, per company
    SELECT DISTINCT ON (f.cnpj_cia) f.cnpj_cia, f.data_refer, f.versao
      FROM fre_read f
     ORDER BY f.cnpj_cia, f.data_refer DESC, f.versao DESC
),
fre_rows AS (
    SELECT f.cnpj_cia, f.id_documento, f.row_hash, f.prompt_version, o.data_vencimento
      FROM fre_read f
      JOIN fre_doc d
        ON d.cnpj_cia = f.cnpj_cia AND d.data_refer = f.data_refer AND d.versao = f.versao
      JOIN public.cvm_fre_outro_valor_mobiliario o
        ON o.id_documento = f.id_documento AND o.row_hash = f.row_hash
     WHERE o.data_vencimento IS NOT NULL
),
fre_pair AS (
    SELECT fr.cnpj_cia, fr.data_vencimento,
           -- every debenture row of the document at this maturity, read or not:
           -- a row the extractor skipped (short text) is still a second series
           (SELECT count(*)
              FROM public.cvm_fre_outro_valor_mobiliario o
              JOIN fre_doc d
                ON d.cnpj_cia = o.cnpj_cia AND d.data_refer = o.data_refer AND d.versao = o.versao
             WHERE o.cnpj_cia = fr.cnpj_cia
               AND o.data_vencimento = fr.data_vencimento
               AND o.valor_mobiliario ILIKE 'deb%')        AS fre_source_rows,
           (SELECT count(DISTINCT e.serie)
              FROM public.cvm_fre_debt_terms_extracted e
              JOIN fre_rows x
                ON x.id_documento = e.id_documento AND x.row_hash = e.row_hash
               AND x.prompt_version = e.prompt_version
             WHERE x.cnpj_cia = fr.cnpj_cia AND x.data_vencimento = fr.data_vencimento) AS fre_series,
           (SELECT array_agg(DISTINCT e.indexer ORDER BY e.indexer)
              FROM public.cvm_fre_debt_terms_extracted e
              JOIN fre_rows x
                ON x.id_documento = e.id_documento AND x.row_hash = e.row_hash
               AND x.prompt_version = e.prompt_version
             WHERE x.cnpj_cia = fr.cnpj_cia AND x.data_vencimento = fr.data_vencimento
               AND e.extraction_class = 'indexador' AND NOT e.conflict
               AND e.indexer IS NOT NULL)                  AS model_indexers
      FROM fre_rows fr
     GROUP BY fr.cnpj_cia, fr.data_vencimento
),
issuers AS (
    SELECT DISTINCT p.cnpj_cia,
           substr(p.cnpj_cia, 1, 2) || '.' || substr(p.cnpj_cia, 3, 3) || '.' ||
           substr(p.cnpj_cia, 6, 3) || '/' || substr(p.cnpj_cia, 9, 4) || '-' ||
           substr(p.cnpj_cia, 13, 2)                       AS cnpj_fmt
      FROM fre_pair p
),
month_setting AS (
    SELECT date_trunc('month', NULLIF(current_setting('silo.fre_cda_indexer_month', true), '')::date)::date AS period
),
cda_recent AS MATERIALIZED (
    -- the FRE issuers' holdings, by index: the month set, else the last 27 months
    SELECT i.cnpj_cia, d.period, d.cnpj, d.dt_venc,
           -- a row flagged non-floating names no indexer, even if a code is filed
           CASE WHEN d.titulo_posfx = 'N' THEN NULL ELSE d.cd_indexador_posfx END AS cd_indexador_posfx
      FROM issuers i
      CROSS JOIN month_setting s
      JOIN public.cvm_fi_cda_debentures d
        ON d.cpf_cnpj_emissor IN (i.cnpj_fmt, i.cnpj_cia)
       AND d.period >= COALESCE(s.period, (date_trunc('month', current_date) - INTERVAL '27 months')::date)
       AND d.period <= COALESCE(s.period, 'infinity'::date)
),
month_rows AS (
    SELECT c.period, count(*) AS n_rows FROM cda_recent c GROUP BY c.period
),
cda_month AS (
    SELECT COALESCE(
               (SELECT s.period FROM month_setting s),
               (SELECT max(m.period)
                  FROM month_rows m
                 -- only a month whose whole 12-month baseline lies inside the
                 -- 27-month read window (#1294 review)
                 WHERE m.period >= (date_trunc('month', current_date) - INTERVAL '15 months')::date
                   AND m.n_rows >= 0.9 * (
                       SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY p.n_rows)
                         FROM month_rows p
                        WHERE p.period < m.period
                          AND p.period >= m.period - INTERVAL '12 months'))
           ) AS period
),
cda_pair AS (
    SELECT c.cnpj_cia, c.dt_venc,
           count(*)                                                        AS cda_rows,
           count(DISTINCT c.cnpj)                                          AS cda_funds,
           array_agg(DISTINCT COALESCE(c.cd_indexador_posfx, '(none)')
                     ORDER BY COALESCE(c.cd_indexador_posfx, '(none)'))   AS cda_codes
      FROM cda_recent c
      JOIN cda_month m ON c.period = m.period
     WHERE c.dt_venc IS NOT NULL
     GROUP BY c.cnpj_cia, c.dt_venc
),
joined AS (
    SELECT p.cnpj_cia, p.data_vencimento, p.fre_source_rows, p.fre_series,
           (p.fre_source_rows > 1 OR p.fre_series > 1)                     AS fre_ambiguous,
           CASE WHEN cardinality(p.model_indexers) = 1 THEN p.model_indexers[1] END AS model_indexer,
           m.period                                                        AS cda_month,
           COALESCE(c.cda_rows, 0)                                         AS cda_rows,
           COALESCE(c.cda_funds, 0)                                        AS cda_funds,
           c.cda_codes,
           CASE WHEN cardinality(c.cda_codes) = 1 THEN
               CASE c.cda_codes[1]
                   WHEN 'DI1' THEN 'DI'
                   WHEN 'IAP' THEN 'IPCA'
                   WHEN 'PRE' THEN 'PRE'
                   WHEN 'IGM' THEN 'IGP-M'
               END
           END                                                             AS cda_unanimous_indexer
      FROM fre_pair p
      CROSS JOIN cda_month m
      LEFT JOIN cda_pair c
        ON c.cnpj_cia = p.cnpj_cia AND c.dt_venc = p.data_vencimento
)
SELECT j.cnpj_cia, j.data_vencimento,
       j.fre_source_rows, j.fre_series, j.fre_ambiguous,
       j.model_indexer,
       j.cda_month, j.cda_rows, j.cda_funds, j.cda_codes,
       CASE WHEN NOT j.fre_ambiguous THEN j.cda_unanimous_indexer END      AS cda_indexer,
       CASE WHEN j.fre_ambiguous OR j.cda_unanimous_indexer IS NULL OR j.model_indexer IS NULL
            THEN NULL
            ELSE j.cda_unanimous_indexer = j.model_indexer END             AS agrees_with_model
  FROM joined j;

COMMENT ON VIEW vw_fre_debt_terms_cda_indexer IS
    'Debenture indexer filed by fund holdings (CDA block 6) per FRE (issuer, maturity), one month, beside the extractor''s indexer; indexer only, never the rate; internal (#1289).';

REVOKE ALL ON vw_fre_debt_terms_cda_indexer FROM PUBLIC, anon, authenticated;

COMMIT;

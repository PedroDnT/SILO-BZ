-- PL 6.155/2026 repricing: CRI/CRA (treatment) against incentivized debentures
-- (control). Read only: every table read is filtered to three sessions, and the
-- result carries a LIMIT. No value is filled in: a bond without a rate on a
-- session it needs is left out of that measure and counted in n_excl.
--
-- Parameters (psycopg2 pyformat): pre, base, post (dates), pi (assumed annual
-- IPCA, e.g. 0.045), tax (rate the PL puts on new bonds, e.g. 0.05), lim (int).
-- pre  = first session of the pre-period
-- base = last session before the event
-- post = event session
--
-- Units: rates and changes are in the published unit of taxa_indicativa_pct
-- (IPCA: real yield; DI+: spread over DI; percent-of-DI: percent of DI) and are reported
-- in basis points (pp * 100). Price effect = -duration / (1 + y) * dy, in percent of
-- price, from the published duration (business days / 252); it is not computed
-- for percent-of-DI bonds, whose rate is not a yield.
--
-- Indexer of a CRI/CRA: the published characteristics when SILO has them;
-- otherwise IPCA when the quote names an NTN-B reference; otherwise percent-of-DI when
-- the rate is >= 50; otherwise "DI+ or PRE" (the two cannot be told apart from
-- the quote alone). Type: the characteristics, else the code (CRA... = CRA,
-- YY + month letter + 7 digits = CRI), which agrees with every bond that has
-- characteristics.
--
-- Rows with arm = 'did' reuse the columns: n = treatment bonds, n_excl = control
-- bonds, sd_bp = standard error of the DiD, sd_pre_bp = standard error of the
-- pre-period DiD, bound_px_pct = DiD as a share of the no-pass-through bound
-- (0 = full pass-through, 1 = no pass-through).
WITH q AS (
    SELECT 'treatment' AS arm, i.codigo, i.data_referencia, i.taxa_indicativa_pct,
           i.duration_du, i.referencia_ntnb
    FROM anbima_cri_cra_indicative i
    WHERE i.data_referencia IN (%(pre)s, %(base)s, %(post)s)
    UNION ALL
    SELECT 'control', i.codigo, i.data_referencia, i.taxa_indicativa_pct,
           i.duration_du, i.referencia_ntnb
    FROM anbima_debenture_indicative i
    JOIN anbima_debenture d ON d.codigo = i.codigo AND d.lei_12431
    WHERE i.data_referencia IN (%(pre)s, %(base)s, %(post)s)
),
p AS (
    SELECT arm, codigo,
           max(taxa_indicativa_pct) FILTER (WHERE data_referencia = %(pre)s)  AS y_pre,
           max(taxa_indicativa_pct) FILTER (WHERE data_referencia = %(base)s) AS y_base,
           max(taxa_indicativa_pct) FILTER (WHERE data_referencia = %(post)s) AS y_post,
           max(duration_du)         FILTER (WHERE data_referencia = %(base)s) AS dur_du,
           bool_or(referencia_ntnb IS NOT NULL)                               AS has_ntnb_ref
    FROM q GROUP BY arm, codigo
),
b AS (
    SELECT p.*,
           CASE WHEN p.arm = 'control' THEN 'DEB'
                WHEN c.tipo IS NOT NULL THEN c.tipo
                WHEN left(p.codigo, 3) = 'CRA' THEN 'CRA'
                WHEN p.codigo ~ '^[0-9]{2}[A-L][0-9]{7}$' THEN 'CRI'
                ELSE 'unknown' END AS tipo,
           CASE WHEN p.arm = 'control' THEN
                    CASE WHEN d.indexador = 'IPCA' THEN 'IPCA'
                         WHEN d.indexador = 'PRE' THEN 'PRE'
                         WHEN d.forma_remuneracao = 'percentual' THEN 'DI_pct'
                         ELSE 'DI_spread' END
                WHEN c.indexador = 'IPCA' THEN 'IPCA'
                WHEN c.indexador = 'PRE' THEN 'PRE'
                WHEN c.indexador = 'DI' AND c.forma_remuneracao = 'percentual' THEN 'DI_pct'
                WHEN c.indexador = 'DI' THEN 'DI_spread'
                WHEN p.has_ntnb_ref THEN 'IPCA'
                WHEN p.y_base >= 50 THEN 'DI_pct'
                WHEN p.y_base IS NOT NULL THEN 'DI_spread_or_PRE'
                ELSE 'unclassified' END AS idx,
           CASE WHEN p.dur_du IS NULL THEN 'none'
                WHEN p.dur_du / 252 < 2 THEN 'a <2y'
                WHEN p.dur_du / 252 < 4 THEN 'b 2-4y'
                WHEN p.dur_du / 252 < 6 THEN 'c 4-6y'
                ELSE 'd 6y+' END AS bucket,
           (p.y_post - p.y_base) * 100 AS d_bp,
           (p.y_base - p.y_pre) * 100 AS pre_bp,
           p.dur_du / 252 / (1 + p.y_base / 100) AS dmod
    FROM p
    LEFT JOIN anbima_cri_cra c ON p.arm = 'treatment' AND c.codigo = p.codigo
    LEFT JOIN anbima_debenture d ON p.arm = 'control' AND d.codigo = p.codigo
),
m AS (
    SELECT b.*,
           CASE WHEN idx <> 'DI_pct' THEN -dmod * d_bp / 100 END AS px_pct,
           -- No pass-through bound: an exempt bond's yield falls by tax x its
           -- nominal yield. Only for IPCA, where nominal = (1 + real)(1 + pi) - 1.
           CASE WHEN idx = 'IPCA' THEN
                -%(tax)s * ((1 + y_base / 100) * (1 + %(pi)s) - 1) * 10000 END AS bound_bp
    FROM b
),
g AS (
    SELECT arm, idx, coalesce(bucket, 'all') AS bucket, NULL::text AS tipo,
           count(*) FILTER (WHERE d_bp IS NOT NULL AND dmod IS NOT NULL)        AS n,
           count(*) FILTER (WHERE d_bp IS NULL OR dmod IS NULL)                 AS n_excl,
           avg(d_bp) FILTER (WHERE dmod IS NOT NULL)                            AS mean_bp,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY d_bp) FILTER (WHERE dmod IS NOT NULL) AS med_bp,
           stddev_samp(d_bp) FILTER (WHERE dmod IS NOT NULL)                    AS sd_bp,
           avg(px_pct)                                                          AS mean_px_pct,
           count(*) FILTER (WHERE pre_bp IS NOT NULL AND dmod IS NOT NULL)      AS n_pre,
           avg(pre_bp) FILTER (WHERE dmod IS NOT NULL)                          AS mean_pre_bp,
           stddev_samp(pre_bp) FILTER (WHERE dmod IS NOT NULL)                  AS sd_pre_bp,
           avg(bound_bp) FILTER (WHERE d_bp IS NOT NULL)                        AS bound_bp,
           avg(-dmod * bound_bp / 100) FILTER (WHERE d_bp IS NOT NULL)          AS bound_px_pct
    FROM m
    GROUP BY GROUPING SETS ((arm, idx, bucket), (arm, idx))
),
t AS (
    SELECT arm, idx, 'all' AS bucket, tipo,
           count(*) FILTER (WHERE d_bp IS NOT NULL AND dmod IS NOT NULL),
           count(*) FILTER (WHERE d_bp IS NULL OR dmod IS NULL),
           avg(d_bp) FILTER (WHERE dmod IS NOT NULL),
           percentile_cont(0.5) WITHIN GROUP (ORDER BY d_bp) FILTER (WHERE dmod IS NOT NULL),
           stddev_samp(d_bp) FILTER (WHERE dmod IS NOT NULL),
           avg(px_pct),
           count(*) FILTER (WHERE pre_bp IS NOT NULL AND dmod IS NOT NULL),
           avg(pre_bp) FILTER (WHERE dmod IS NOT NULL),
           stddev_samp(pre_bp) FILTER (WHERE dmod IS NOT NULL),
           avg(bound_bp) FILTER (WHERE d_bp IS NOT NULL),
           avg(-dmod * bound_bp / 100) FILTER (WHERE d_bp IS NOT NULL)
    FROM m WHERE arm = 'treatment'
    GROUP BY arm, idx, tipo
),
did AS (
    -- Difference in differences, IPCA only (the only indexer with incentivized
    -- control bonds on both sides): treatment mean change minus control mean
    -- change, per duration bucket, with a Welch standard error.
    SELECT 'did' AS arm, 'IPCA' AS idx, tr.bucket, NULL::text AS tipo,
           tr.n, co.n AS n_excl,
           tr.mean_bp - co.mean_bp AS mean_bp,
           NULL::numeric AS med_bp,
           sqrt(coalesce(tr.sd_bp ^ 2 / nullif(tr.n, 0), 0)
                + coalesce(co.sd_bp ^ 2 / nullif(co.n, 0), 0)) AS sd_bp,
           tr.mean_px_pct - co.mean_px_pct AS mean_px_pct,
           tr.n_pre, tr.mean_pre_bp - co.mean_pre_bp AS mean_pre_bp,
           sqrt(coalesce(tr.sd_pre_bp ^ 2 / nullif(tr.n_pre, 0), 0)
                + coalesce(co.sd_pre_bp ^ 2 / nullif(co.n_pre, 0), 0)) AS sd_pre_bp,
           tr.bound_bp,
           (tr.mean_bp - co.mean_bp) / nullif(tr.bound_bp, 0) AS bound_px_pct
    FROM g tr JOIN g co ON co.arm = 'control' AND co.idx = 'IPCA' AND co.bucket = tr.bucket
    WHERE tr.arm = 'treatment' AND tr.idx = 'IPCA'
)
SELECT arm, idx, bucket, tipo, n, n_excl,
       round(mean_bp::numeric, 2) AS mean_bp, round(med_bp::numeric, 2) AS med_bp,
       round(sd_bp::numeric, 2) AS sd_bp, round(mean_px_pct::numeric, 4) AS mean_px_pct,
       n_pre, round(mean_pre_bp::numeric, 2) AS mean_pre_bp, round(sd_pre_bp::numeric, 2) AS sd_pre_bp,
       round(bound_bp::numeric, 2) AS bound_bp, round(bound_px_pct::numeric, 4) AS bound_px_pct
FROM (SELECT * FROM g UNION ALL SELECT * FROM t UNION ALL SELECT * FROM did) r
ORDER BY arm, idx, tipo NULLS FIRST, bucket
LIMIT %(lim)s

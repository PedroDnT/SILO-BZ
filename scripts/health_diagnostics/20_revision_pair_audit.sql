-- Revision chronology and identity in the 25,000 highest stored pair IDs
-- Count stored comparisons, including unchanged pairs. This sample is by ID,
-- not delivery time. Identity flags can overlap timing flags. This checks
-- current register links, not their availability at a historical cutoff.
WITH sample AS (
    SELECT fnet_id, prev_fnet_id, cnpj, status
    FROM fnet_document_pair
    ORDER BY id DESC
    LIMIT 25000
)
SELECT (SELECT count(*) FROM sample) AS sampled_pairs,
       count(*) AS compared_pairs,
       count(*) FILTER (WHERE d.fnet_id IS NULL OR prev.fnet_id IS NULL) AS missing_document,
       count(*) FILTER (WHERE prev.delivered_at > d.delivered_at) AS later_predecessor,
       count(*) FILTER (WHERE prev.delivered_at = d.delivered_at) AS tied_delivery,
       count(*) FILTER (WHERE links.matches < 2) AS missing_or_wrong_fund,
       count(*) FILTER (WHERE links.ambiguous) AS multiple_fund_links,
       count(*) FILTER (WHERE d.fnet_id IS NOT NULL AND prev.fnet_id IS NOT NULL AND (
           prev.versao >= d.versao OR d.reference_raw IS NULL
           OR prev.reference_raw IS DISTINCT FROM d.reference_raw
           OR prev.categoria IS DISTINCT FROM d.categoria
           OR prev.tipo_documento IS DISTINCT FROM d.tipo_documento
           OR prev.especie IS DISTINCT FROM d.especie
       )) AS invalid_revision_group
FROM sample p
LEFT JOIN fnet_document d ON d.fnet_id = p.fnet_id
LEFT JOIN fnet_document prev ON prev.fnet_id = p.prev_fnet_id
-- One count per pair even when a filing has multiple fund links.
CROSS JOIN LATERAL (
    SELECT count(DISTINCT f.fnet_id) FILTER (WHERE f.filter_value = p.cnpj) AS matches,
           count(*) > count(DISTINCT f.fnet_id) AS ambiguous
    FROM fnet_document_filter f
    WHERE f.filter_name = 'cnpjFundo' AND f.fnet_id IN (p.fnet_id, p.prev_fnet_id)
) links
WHERE p.status = 'compared';

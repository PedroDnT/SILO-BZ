-- Migration 100: covering indexes for api.short_interest (#positioning-timeouts).
-- The same DDL is in schema.sql. Append-only: a change is a new migration.
--
-- WHY. /v2/positioning?kind=short_interest (with or without sector=) answered
-- 504 / 57014 at the anon tier's 3 s statement_timeout whenever the cache was
-- cold. The plan itself is sound — the sector predicate is pushed into the
-- per-ticker index-portfolio lookup, and the window reaches the position scan
-- through idx_b3_lending_open_position_total — but every base read went to the
-- heap, and these three heaps are mostly the `raw` jsonb column the view never
-- reads (measured 2026-12-01: b3_lending_rate 144 MB for 320k rows,
-- b3_lending_open_position 111 MB for 209k, b3_instrument_registry ~400 MB):
--
--   rate CTE         Seq Scan on b3_lending_rate, every row, every request
--                    (a range on p.trade_date cannot reach the nullable side
--                    of the LEFT JOIN, so no window ever narrows it)
--   position CTE     Index Scan on idx_..._total, then a heap fetch per row
--                    for saldo_* / isin / empresa / tipo_emprestimo
--   ticker_float     ~1.4k LIMIT 1 lookups into b3_instrument_registry, each a
--                    random heap page
--
-- Each index below carries exactly the columns its CTE reads, so the three
-- reads become Index Only Scans (checked with hypopg against production,
-- work_mem 4MB as the anon role runs). The rate aggregate also turns from a
-- spilling HashAggregate (4 partitions) into a GroupAggregate over the index
-- order. No view changes; results are byte-identical.

BEGIN;

-- 20_short_interest.sql `position` CTE: WHERE is_total, GROUP BY trade_date,
-- codneg, isin, empresa; sum(saldo_*), string_agg(tipo_emprestimo).
CREATE INDEX IF NOT EXISTS idx_b3_lending_open_position_total_cover
    ON b3_lending_open_position (trade_date DESC, codneg, isin, empresa)
    INCLUDE (tipo_emprestimo, saldo_quantidade, saldo_brl)
    WHERE is_total;

-- 20_short_interest.sql `rate` CTE: GROUP BY trade_date, codneg over the rows
-- with quantidade > 0. Not partial: a partial index on `quantidade > 0` would be
-- smaller, but it could not be verified against the live planner beforehand,
-- and the full one already replaces a 144 MB heap scan with a narrow index.
CREATE INDEX IF NOT EXISTS idx_b3_lending_rate_cover
    ON b3_lending_rate (trade_date, codneg)
    INCLUDE (quantidade, num_contratos, valor_brl,
             taxa_doador_media, taxa_tomador_media, taxa_tomador_max);

-- 20_short_interest.sql `ticker_float` LATERAL: newest registry row per ticker.
CREATE INDEX IF NOT EXISTS idx_b3_instrument_registry_instrumento_cover
    ON b3_instrument_registry (instrumento, reference_date DESC)
    INCLUDE (capital_social, categoria, nome_instituicao);

COMMIT;

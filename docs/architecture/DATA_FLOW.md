# Data flow

```
source file or API
   │  fetcher            HTTP only, retries; 404 → "not published"
   ▼
parser / field map       typed rows; a bad row is dropped, never guessed
   ▼
pipeline slice           audit start → upsert ON CONFLICT (natural key) → audit finish
   ▼
landing table            source tables, including legal_*, pgfn_* and credit_entity_graph
   ▼
normalizing views        pick the filing version, market, instrument type, identity
   ▼
dim_ / fact_ matviews    star schema at (entity, period), rebuilt by the analytical apply
   ▼
schema api               1,000-row cap that refuses (22023), NULL never 0, labels, catalog() / coverage()
```

## Filing evidence pilot

The local [filing source graph](../planning/FILING_SOURCE_GRAPH.md) captures original documents and registry snapshots into hashed files. A replay builds page-level observations and cited corporate roles. Decision proposals have a separate review file. The pilot reads public sources or the existing register and writes local artifacts.

## Ingest

- A **slice** is (source, doc_type, period): `ok`, `skipped` (unpublished, file
  unchanged, CVM probe down: `daily_scope`), or `error`.
- The daily run sends the ETag / Last-Modified an ok slice stored
  (`cvm_source_validator`, 7 days) for CDA, FII, FIP, SECURIT, CIA IPE/FCA/FRE; a
  304 is `skipped`, `unchanged:`, fresh to `check_staleness.py`.
- Daily windows heal late publication: CVM 4 months (gap-aware), the four CDA
  blocks every month through M+5 (~90 days late), last
  year's FII/FIP/SECURIT files in Jan-Mar, COTAHIST and B3's consolidated trade file
  7 days, BACEN, Tesouro Direto 30 days, fiscal SGS 150 (a failed held research SGS series ends the row `error`). Current-year ITR/DFP: full on
  Monday (CVM regenerates them Sunday), new documents and lineless headers
  otherwise. Deep history: `backfill.yml`, `market_backfill.yml`,
  `daily_ingest` modes `b3-backfill`, `b3-trade-consolidated` (kept from
  2025-06-10), `b3-credit`, `b3-corporate-events-full`.
- A re-read CDA month replaces each fund's rows in the file, so a dropped
  or re-filed position goes (`cvm_ingest_log.rows_deleted`); absent funds keep theirs.
- B3 BDI (lending, investor flow): a ratchet, no backfill ([SYSTEM](SYSTEM.md)).
- OTC DEB (74): raw CSV + knowledge time; missing sessions fail it.
- ANBIMA debentures, CRI/CRA (80, 82): terms, agenda, 5-session rates. CVM
  offerings (81): backfill. B3 DEB implied rates (83): calculated, private. FRE
  and escritura (IPE) rate/indexer (88, 91): model-read, gated, private.
- Fund performance (95): monthly, calculated, `fund_perf_*`; a run counts once `complete`.

## Analytical

- Views change as rows land.
- Matviews (`dim_fund`, `fact_fund_monthly`, `mv_period_completeness`, …) change
  only when `scripts/apply_analytical.sh` recreates them.
- `mv_b3_isin_subtype` and `mv_b3_monthly_activity` are in `schema.sql`. The same apply refreshes them
  (`22_b3_tape_matviews.sql`) and `mv_b3_cash_event` (migration 56; it reads
  `cia_ticker`): the cash events behind `close_total_return`.
- `mv_fund_holdings_monthly` (`30_fund_holdings.sql`) is the one daily pass over
  the CDA holdings tables (no period index); `/holdings` reads it.
- `mv_fund_name_history` (`31_api_portfolio.sql`): every filed name, trigram-indexed
  for `api.portfolio_resolve`. `portfolio_lookthrough` reads the CDA tables
  only by CNPJ and one month; `portfolio_instruments` filters `cd_ativo` by
  month; debenture returns use exact tickers and median PU from 3+ funds.
- `api.portfolio_fee_peers` (`31_api_portfolio.sql`) groups the latest FI Extrato
  fees of active funds by class, FUNDO_COTAS and scope (30-peer minimum), plus
  ETFs via `portfolio_class_index` (reviewed YAML) and `etf_market_snapshot`. `class_return_distribution` reads `fact_fund_monthly`;
  `portfolio_equivalents` reads the same view (approved pairs), `cvm_etf_registry`
  and `etf_market_snapshot`.

## Serving

`credit_market_history`: date vintages audited before the code filter.

| Path | Reads | Fresh as of |
| --- | --- | --- |
| PostgREST, SDK, `silo-mcp`, `silo-api` (counts calls, 84) | `api.*` | live database |
| `serve/` (local only) | `api.*` | live database |
| dashboard | `public`, at build | last successful build |
| research job | landing tables | when dispatched |

[API](../reference/API.md), [inventory](../reference/DATA_INVENTORY.md).

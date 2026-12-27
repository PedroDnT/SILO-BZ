# Data flow

```
source file or API
   │  fetcher            HTTP only, retries; 404 → "not published"
   ▼
parser / field map       map by header, drop invalid rows
   ▼
pipeline slice           audit start → upsert ON CONFLICT (natural key) → audit finish
   ▼
landing table            source rows (legal_*, pgfn_*, cia_parecer, credit_entity_graph)
   ▼
normalizing views        filing version, market, instrument type, identity
   ▼
dim_ / fact_ matviews    star at (entity, period), rebuilt on analytical apply
   ▼
schema api               1,000-row cap (22023), NULL preserved, labels, catalog() / coverage()
```

## Ingest

[Local filing evidence graph](../planning/FILING_SOURCE_GRAPH.md)

- **Slice** (source, doc_type, period) is `ok`, `error` or `skipped` (unpublished, unchanged, CVM probe down via `daily_scope`, RJ outage ≤7d after success).
  Guarded sites fail on total link loss.
- Daily sends the last successful ETag / Last-Modified (`cvm_source_validator`, 7 days) for CDA, FII, FIP, SECURIT, CIA IPE/FCA/FRE; a
  304 is `skipped`, `unchanged:`, fresh to `check_staleness.py`.
- Daily windows: CVM 4 months (gap-aware), the four CDA
  blocks monthly through M+5 (~90 days late), last year's FII/FIP/SECURIT files in Jan-Mar, COTAHIST and B3 consolidated trade file
  7 days, BACEN, Tesouro Direto 30 days, IF.data 2 quarters, fiscal SGS 150 (failed held research SGS series: `error`). Current-year ITR/DFP: full on
  Monday (regenerated Sunday), new documents and lineless headers
  otherwise. Deep history: `backfill.yml`, `market_backfill.yml`,
  `daily_ingest` modes `b3-backfill`, `b3-trade-consolidated` (kept from
  2025-06-10), `b3-credit`, `b3-corporate-events-full`.
- Bank credit (116) runs only for one pinned monthly ZIP in a local test database.
  Each changed member appends a complete release. Portfolio look-through chooses
  one observed release, excludes embargoed rows and preserves missing weights.
- A re-read scheduled CDA month replaces each filed fund's rows (`rows_deleted`), an all-valid
  FRE doc (110-114) its own; absent ones stay.
- B3 BDI (lending, flow): ratchet, no backfill ([SYSTEM](SYSTEM.md)).
- OTC DEB (74, 102-3): raw, facts once by hash, knowledge time; gaps fail it.
- ANBIMA debentures, CRI/CRA (80, 82): terms, agenda, 5-session rates; gap
  (105): rounded PU only. CVM
  offerings (81): backfill. B3 DEB implied rates (83): calculated, private. FRE
  and escritura (IPE) rate/indexer (88, 91): model-read, gated, private.
- Fund performance (95): monthly, calculated, `fund_perf_*`; a run counts once `complete`.
- FNET notices (107): raw, all versions.

## Analytical

- Views follow new rows; `apply_analytical.sh` recreates matviews. API rebuilds commit definitions and gateway grants together; ADTV builds before swap.
- `mv_b3_isin_subtype`, `mv_b3_monthly_activity` are in `schema.sql`; the same apply refreshes them
  (`22_b3_tape_matviews.sql`) and `mv_b3_cash_event` (56; reads
  `cia_ticker`): the cash events behind `close_total_return`.
- `mv_fund_holdings_monthly` (`30_fund_holdings.sql`): one daily pass over
  the CDA holdings tables (no period index); `/holdings` reads it.
- `mv_fund_name_history` (`31_api_portfolio.sql`): every filed name, trigram-indexed
  for `api.portfolio_resolve`. `portfolio_lookthrough` reads the CDA tables
  only by CNPJ and one month; `portfolio_instruments` filters `cd_ativo` by
  month; debenture returns use exact tickers and median PU from 3+ funds.
- `api.portfolio_fee_peers` (same file) groups the latest FI Extrato
  fees of active funds by class, FUNDO_COTAS and scope (30-peer minimum), plus
  ETFs via `portfolio_class_index` (reviewed YAML) and `etf_market_snapshot`. `class_return_distribution` reads `fact_fund_monthly`;
  `portfolio_equivalents` also reads it (approved pairs), `cvm_etf_registry`,
  `etf_market_snapshot`.

## Serving

Credit history and status use audited captures.
`api.panel` checks ticker/ISIN once.

| Path | Reads | Fresh as of |
| --- | --- | --- |
| `silo-api` (counts calls, 84), `silo-mcp-v2`, SDK | `api.*` | live database |
| `serve/` (local only) | `api.*` | live database |
| dashboard | `public`, at build | last successful build |
| research job | landing tables | when dispatched |

[API](../reference/API.md), [inventory](../reference/DATA_INVENTORY.md).

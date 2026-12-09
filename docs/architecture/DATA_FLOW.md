# Data flow

```
source file or API
   │  fetcher            HTTP only, retries; 404 → "not published"
   ▼
parser / field map       typed rows with invalid rows dropped
   ▼
pipeline slice           audit start → upsert ON CONFLICT (natural key) → audit finish
   ▼
landing table            source rows (legal_*, pgfn_*, credit_entity_graph)
   ▼
normalizing views        filing version, market, instrument type, identity
   ▼
dim_ / fact_ matviews    star at (entity, period), rebuilt on analytical apply
   ▼
schema api               1,000-row cap (22023), NULL preserved, labels, catalog() / coverage()
```

## Ingest

[Local filing evidence graph](../planning/FILING_SOURCE_GRAPH.md)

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

- Views follow new rows. `scripts/apply_analytical.sh` recreates matviews.
- API rebuilds commit definitions and gateway grants together. ADTV builds before its swap.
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

`credit_market_history`: audit vintages, then filter.
`api.panel`: check ticker/ISIN once.

| Path | Reads | Fresh as of |
| --- | --- | --- |
| PostgREST, SDK, `silo-mcp`, `silo-api` (counts calls, 84) | `api.*` | live database |
| `serve/` (local only) | `api.*` | live database |
| dashboard | `public`, at build | last successful build |
| SILO web Judicial Recovery | `silo_web.rj_case_documents` via the server database role | live database, cached by SILO web |
| research job | landing tables | when dispatched |

[API](../reference/API.md), [inventory](../reference/DATA_INVENTORY.md).

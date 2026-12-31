# Data flow

```
HTTP fetch (retry, 404 unpublished)
→ Header map and validation
→ Audit start → natural-key upsert → audit finish
→ Landing rows (legal_*, pgfn_*, cia_parecer, cvm_fre_*, credit_entity_graph)
→ Views by filing version, market, instrument and identity
→ dim_ / fact_ matviews by entity and period on analytical apply
→ api (1,000-row cap, 22023, NULL preserved, labels, catalog / coverage)
```

## Ingest

[Local filing evidence graph](../planning/FILING_SOURCE_GRAPH.md)

- **Slice** (source, doc_type, period) is `ok`, `error` or `skipped` (unpublished, unchanged, CVM probe down via `daily_scope`, RJ hold or outage ≤7d since ok).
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
- Bank registers (119) join once per code and quarter. `source_variants`
  keeps repeats. Dual groups share only common fields.
- CDA replaces filed fund-months (`rows_deleted`), FRE (110-114) valid
  documents. Absent rows stay. Verified XML sections land separately (121).
  BLC_5 releases (116) stay visible until withdrawal (117).
- [FI daily](../reference/research/fi-daily-revisions.md) saves changes, prior rows
  and a receipt atomically (125).
- B3 BDI (lending, flow): ratchet, no backfill ([SYSTEM](SYSTEM.md)).
- OTC DEB (74, 102-3): raw, facts once by hash, knowledge time; gaps fail it.
- ANBIMA debentures, CRI/CRA (80, 82): terms, agenda, 5-session rates; gap
  (105): rounded PU only. CVM
  offerings (81): backfill. B3 DEB implied rates (83): calculated, private. FRE
  and escritura (IPE) rate/indexer (88, 91): model-read, gated, private.
- Fund performance (95): monthly, calculated, `fund_perf_*`; a run counts once `complete`.
- FNET keeps all versions (42), strictly earlier pairs (24, 46) and raw notices (107).

## Analytical

- `apply_analytical.sh` rebuilds matviews. API definitions and grants commit together. ADTV builds before swap.
- `22_b3_tape_matviews.sql` refreshes `mv_b3_isin_subtype`, `mv_b3_monthly_activity`,
  `mv_b3_cash_event` (56) and `mv_b3_cash_review` (18) for `close_total_return`.
- `mv_fund_holdings_monthly` (30) scans CDA daily for `/holdings`.
- `mv_fund_name_history` (`31_api_portfolio.sql`): every filed name, trigram-indexed
  for `api.portfolio_resolve`. `portfolio_lookthrough` reads one CDA month by
  CNPJ and one disclosed bank version. `portfolio_instruments` filters `cd_ativo`
  by month. Debenture returns use exact tickers and median PU from 3+ funds.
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

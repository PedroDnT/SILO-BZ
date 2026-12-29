# Operations

Times in UTC-3 (UTC).

```
03:00 (06:00)  daily_ingest ─┬─ probe CVM             unreachable → skip CVM, run red
                             ├─ apply schema + migrations
                             ├─ run_daily: CVM → BACEN → IBGE → ANBIMA → B3 → BDI
                             │       failure → exit 1, statistics and analytics still run
                             ├─ ANALYZE               skipped only if schema apply failed
                             ├─ apply_analytical.sh   refresh matviews/api; smoke guards
                             └─ Monday deploy hook    successful refresh → build (17–45 min)
               after ingest: B3 events · rates · ETF · FNET → diff → notices · private indicative prices
after daily    health         read-only: errors, stuck, freshness, B3 sessions, disk, anon
after daily    watchdog       Full recovery includes run_daily, B3 events, market and ETF
                              Banks, FNET, diff, notices, RJ and price scans by flag. Fallbacks 07:30/07:40
05:00 (08:00)  publish_check  promote stale URL, ERRORed → red
after a run    publish_check  hook ran or daily green → wait ≤45 min, promote (item 8)
10:15 / 17:15  maintenance    reconcile reports, list repairs
on failed heal Builder        one evidenced repair draft, opt-in. Wed 10:00 backlog
Sun 12:17      snapshot       research Parquet + manifest, read-only; opt-in
```

`rj_collect` 08:07 (11:07). `anbima_capture` Sat 09:00 (12:00). `fre_debt_terms`, `credit_legacy_convert`, `indicative_gap` (one-off): dispatch only.

## A red day

- A failed `run_daily` preserves completed imports.
  Check `landed_at` and `api.coverage()` for lag.
- Schema/apply failure blocks publishing until green or
  `mode=analytics-only` with `rebuild_dashboard=true`.
- Quotes and short interest update at once except matview columns. `days_to_cover` joins `mv_b3_adtv_21`;
  `fund_type` in `api.fund_quotas` falls back to `mv_b3_isin_subtype`.
- Red ingest or DB Health opens/updates its failure issue.
- If only bank imports fail or stall, the watchdog retries both closed quarters.
  It reruns each flagged asset’s daily price scan. No deploy.
  [Limits, report cleanup and Monday audit](../agents/agents-manual.md#recovery-and-verification).
- If a CRI/CRA detail page explicitly denies a listed price, the scan checks
  [ANBIMA’s dated rates](https://www.anbima.com.br/pt_br/informar/precos-e-indices/precos/taxas-de-cri-e-cra/).
  Require one price for the exact code in each of the five sessions and an exact
  match to the card’s latest price. The latest session must be within seven days,
  all five within 15. The capture records the publication URL and hash. An
  unresolved conflict keeps the detail evidence and fails the run.
- Routine restatement diffs [defer unavailable downloads](../planning/DOCUMENTS.md#44-audit).

## Changes

- PR → `test.yml` (pytest, SQL compile if SQL, Deno) → auto-merge;
  `gate_files.yml`: red if on for a gate file.
  Hook and PR CI share a DB-password guard.
  `src/portfolio/`, `deploy/cloudflare/engine/` →
  `engine_image.yml` (build, smoke, no publish).
- DB migrations run on schema apply. Analytics run daily or via
  `analytics-only`. Deploy both v2 bundles with `deploy_mcp.yml`. `deploy_cloudflare.yml` runs a paid report.
- Dashboard hook on Mondays or `rebuild_dashboard=true`. No build on merge (`vercel.json`).
- One writer at a time. `supabase-ingest` replaces pending runs.
  Watchdog skips cancelled dailies.
- Trace keys pending. Storage validates artifacts, writes the trace last,
  logs fixed codes, keeps reports on failure.
- Schema replay skips matching indexes, absent constraints.
- `fund_performance`: monthly, day 10, 09:00 (12:00).
- DEB: daily/watchdog B3 step refreshes 7 days (slice recovery).
  `mode=b3-credit`: one approved slice, ≤7 days
  (item 18). `credit_implied` (ANBIMA) 06:00 (09:00) only if `B3_CREDIT_ENABLED=1`.
  [Contract](../reference/research/debenture-secondary-market-capture.md).

## Manual checks and agents

- `backfill.yml` rehearses BLC_5 locally. August load and withdrawal need separate approval.
- `verify_pipeline.py`: manual, ✗ exits 1.
- B3 events, all issuers once: `b3-corporate-events-full`.
- DB Health checks `fact_fund_monthly` lag. Other views share apply.
- [Builder and review](../planning/AGENTS.md).

[Maintenance](../reference/DATABASE_MAINTENANCE.md) · [Supabase](../reference/supabase_operations.md) · [V2 keys](../reference/SILO_V2_INTEGRATION.md)

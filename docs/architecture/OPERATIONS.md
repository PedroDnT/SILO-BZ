# Operations

Times UTC-3; UTC in ( ).

```
03:00 (06:00)  daily_ingest ─┬─ probe CVM             unreachable → skip CVM, run red
                             ├─ apply schema + migrations
                             ├─ run_daily: CVM → BACEN → IBGE → ANBIMA → B3 → BDI
                             │       source failed → exit 1/red; next three still run
                             ├─ ANALYZE               skipped only if schema apply failed
                             ├─ apply_analytical.sh   refresh matviews/api; smoke guards
                             └─ Vercel deploy hook    dashboard build 17-45 min; needs apply green
               after ingest: B3 events · rates · ETF · FNET → diff → notices · private indicative prices
after daily    health         read-only: errors, stuck, freshness, B3 sessions, disk, anon
after daily    watchdog       stale/unhealed? rerun run_daily, B3 events, market, ETF;
                              FNET, diff, notices, RJ and indicative prices by flag. Fallbacks 07:30/07:40
05:00 (08:00)  publish_check  promote stale URL, ERRORed → red
after a run    publish_check  hook ran or daily green → wait ≤45 min, promote (item 8)
10:15 / 17:15  maintenance    reconcile reports, list repairs
on failed heal Builder        one evidenced repair draft, opt-in. Wed 10:00 backlog
Sun 12:17      snapshot       research Parquet + manifest, read-only; opt-in
```

`rj_collect` 08:07 (11:07). `anbima_capture` Sat 09:00 (12:00). `fre_debt_terms`, `credit_legacy_convert`, `indicative_gap` (one-off): dispatch only.

## A red day

- Red `run_daily` keeps landed rows. ANALYZE, apply and deploy still run.
  Check `landed_at` and `api.coverage()` for lag.
- Schema/apply failure blocks publishing until green or
  `mode=analytics-only` with `rebuild_dashboard=true`.
- Quotes and short interest update at once except matview columns. `days_to_cover` joins `mv_b3_adtv_21`;
  `fund_type` in `api.fund_quotas` falls back to `mv_b3_isin_subtype`.
- Red ingest or DB Health opens/updates its failure issue.
- If only bank imports fail or stall, the watchdog retries both closed quarters
  without replaying healthy market imports. A full or forced recovery already
  includes banks. Each flagged asset still gets its own daily price scan. No deploy.
  [Limits, report cleanup and Monday audit](../agents/agents-manual.md#recovery-and-verification).
- Routine restatement diffs [defer unavailable downloads](../planning/DOCUMENTS.md#44-audit).

## Changes

- PR → `test.yml` (pytest, SQL compile if SQL, Deno) → auto-merge;
  `gate_files.yml`: red if on for a gate file.
  Hook and PR CI share a DB-password guard.
  `src/portfolio/`, `deploy/cloudflare/engine/` →
  `engine_image.yml` (build, smoke, no publish).
- DB migrations run on schema apply. Analytics run daily or via
  `analytics-only`. Deploy both v2 bundles with `deploy_mcp.yml`. `deploy_cloudflare.yml` runs a paid report.
- Dashboard publish via hook after scheduled weekday apply or
  `rebuild_dashboard=true`. No publish on merge (`vercel.json`).
- Dispatch one writer at a time. `supabase-ingest` replaces pending runs.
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

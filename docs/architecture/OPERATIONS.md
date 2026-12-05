# Operations

Times UTC-3; UTC in ( ).

```
03:00 (06:00)  daily_ingest ─┬─ probe CVM             unreachable → skip CVM, run red
                             ├─ apply schema + migrations
                             ├─ run_daily: CVM → BACEN → IBGE → ANBIMA → B3 → BDI
                             │       source failed → exit 1/red; next three still run
                             ├─ ANALYZE               skipped only if the schema apply failed
                             ├─ apply_analytical.sh   refresh matviews/api; smoke guards
                             └─ Vercel deploy hook    dashboard build, 17-45 min; needs the apply green
               parallel jobs after ingest, even if red: B3 events · rates (B3 ≤15m) · ETF · FNET → fnet-diff
                              private indicative price capture · one job per asset family, sequential
after daily    health         read-only: errors, stuck, freshness, B3 sessions, disk, anon
after daily    watchdog       stale/unhealed? re-run run_daily, B3 events, market, ETF;
                              FNET, fnet-diff on own flags; fallback crons 07:30/07:40 (10:30/10:40)
05:00 (08:00)  publish_check  public URL stale? promote; ERRORed → red
after a run    publish_check  green daily run, or red with hook done: wait ≤45 min, promote (no-op, item 8)
Sat 09:00 (12:00) anbima_capture all pages; schedule configured, workflow disabled manually
Sun 12:17      snapshot       research Parquet + manifest, read-only; opt-in
```

`rj_collect` (#877), `fre_debt_terms` (`OPENAI_API_KEY`): dispatch-only.

## A red day

- Landed rows stay. After a failed `run_daily`, ANALYZE, the apply and deploy
  hook still run. Matviews, `api.panel`, the dashboard may be partly stale; run is red.
  `landed_at`, `api.coverage()` show freshness by source.
- Schema/apply failures hold publication until a successful run or
  `mode=analytics-only` with `rebuild_dashboard=true`.
- Plain views (quotes, short interest) show new data at once, not their
  matview-fed columns: `days_to_cover` joins `mv_b3_adtv_21`;
  `fund_type` in `api.fund_quotas` falls back to `mv_b3_isin_subtype`.
- A "Daily ingest is failing" / "DB Health is failing" issue opens or updates.
- Watchdog heals data only: no analytical apply, no deploy hook. It and health
  count errors only in slices the daily run re-reads (`src/pipeline/daily_window.py`).

## Changes

- PR → `test.yml` (pytest, SQL compile if SQL, Deno) → auto-merge;
  `gate_files.yml`: red if on for a gate file.
  Hook and PR CI share a DB-password guard.
  PRs on `src/portfolio/`, `deploy/cloudflare/engine/` run
  `engine_image.yml` (build, smoke, no publish).
- A merge deploys nothing to the DB. Migrations apply on the next
  workflow run, analytical SQL on the next scheduled run or `analytics-only`.
  MCP and v2 need `deploy_mcp.yml`; the Cloudflare demo
  `deploy_cloudflare.yml`, with a paid e2e report.
- Dashboard merges do not publish (`vercel.json`); the deploy hook does, after a weekday scheduled apply or
  `rebuild_dashboard=true`.
- Writers share the `supabase-ingest` group, one pending run: dispatch one at
  a time, a waiting one is replaced. Watchdog skips cancelled dailies.
- Trace keys pending. Storage validates artifacts, writes the trace last,
  logs fixed codes, keeps reports on failure.
- Schema replay skips matching indexes, absent constraints.
- `fund_performance`: monthly, day 10, 09:00 (12:00).
- DEB: daily/watchdog B3 step always refreshes 7 days (slice recovery).
  `mode=b3-credit`: one approved slice, ≤7 days
  (item 18). `credit_implied` (ANBIMA) 06:00 (09:00) only if `B3_CREDIT_ENABLED=1`.
  [Contract](../reference/research/debenture-secondary-market-capture.md).

## Manual checks and agents

- `verify_pipeline.py`: manual, ✗ exits 1.
- B3 events of all issuers once: `b3-corporate-events-full`.
- DB Health checks lag on `fact_fund_monthly`; other views share its apply.
- Codex: `codex.yml` (Builder gated), `codex_review.yml` (PRs). [Registry](../planning/AGENTS.md).

[Maintenance](../reference/DATABASE_MAINTENANCE.md) · [Supabase](../reference/supabase_operations.md) · [V2 keys](../reference/SILO_V2_INTEGRATION.md)

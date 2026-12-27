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
                              FNET, fnet-diff, RJ (own job) on own flags; fallback crons 07:30/07:40 (10:30/10:40)
05:00 (08:00)  publish_check  public URL stale? promote; ERRORed → red
after a run    publish_check  green daily run, or red with hook done: wait ≤45 min, promote (no-op, item 8)
Sun 12:17      snapshot       research Parquet + manifest, read-only; opt-in
```

`rj_collect` runs at 08:07 (11:07). `anbima_capture` is disabled. `fre_debt_terms`, `credit_legacy_convert`, `indicative_gap` (one-off): dispatch only.

## A red day

- If `run_daily` fails, landed rows stay and ANALYZE, apply and deploy still run.
  Matviews, `api.panel`, dashboard may lag. Source freshness is in `landed_at`
  and `api.coverage()`.
- Schema/apply failures hold publication until a successful run or
  `mode=analytics-only` with `rebuild_dashboard=true`.
- Plain views (quotes, short interest) show new rows at once, not their
  matview-fed columns: `days_to_cover` joins `mv_b3_adtv_21`;
  `fund_type` in `api.fund_quotas` falls back to `mv_b3_isin_subtype`.
- Red ingest or DB Health opens/updates its failure issue.
- Watchdog heals data without apply or deploy. It and DB Health count errors
  in `src/pipeline/daily_window.py` slices.
- Routine restatement diffs [defer unavailable downloads](../planning/DOCUMENTS.md#44-audit).

## Changes

- PR → `test.yml` (pytest, SQL compile if SQL, Deno) → auto-merge;
  `gate_files.yml`: red if on for a gate file.
  Hook and PR CI share a DB-password guard.
  PRs on `src/portfolio/`, `deploy/cloudflare/engine/` run
  `engine_image.yml` (build, smoke, no publish).
- A merge deploys nothing to the DB. Migrations apply on the next
  workflow run, analytical SQL on the next scheduled run or `analytics-only`.
  v2 needs `deploy_mcp.yml`; the Cloudflare demo
  `deploy_cloudflare.yml`, with a paid e2e report.
- Dashboard merges do not publish (`vercel.json`); the deploy hook does, after a weekday scheduled apply or
  `rebuild_dashboard=true`.
- Writers share the `supabase-ingest` group, one pending run: dispatch one at
  a time, a waiting one is replaced. Watchdog skips cancelled dailies.
- Trace keys pending. Storage validates artifacts, writes the trace last,
  logs fixed codes, keeps reports on failure.
- Schema replay skips matching indexes, absent constraints.
- `fund_performance`: monthly, day 10, 09:00 (12:00).
- DEB: daily/watchdog B3 step refreshes 7 days (slice recovery).
  `mode=b3-credit`: one approved slice, ≤7 days
  (item 18). `credit_implied` (ANBIMA) 06:00 (09:00) only if `B3_CREDIT_ENABLED=1`.
  [Contract](../reference/research/debenture-secondary-market-capture.md).

## Manual checks and agents

- The `cda_bancos` selector in `backfill.yml` runs a single [pinned bank
  disclosure](../reference/research/blc5-acceptance.md) on disposable PostgreSQL.
  It skips shared schema, ingestion and analytics jobs.
- `verify_pipeline.py`: manual, ✗ exits 1.
- B3 events of all issuers once: `b3-corporate-events-full`.
- DB Health checks lag on `fact_fund_monthly`; other views share its apply.
- Codex: `codex.yml` (Builder gated), `codex_review.yml` (PRs). [Registry](../planning/AGENTS.md).

[Maintenance](../reference/DATABASE_MAINTENANCE.md) · [Supabase](../reference/supabase_operations.md) · [V2 keys](../reference/SILO_V2_INTEGRATION.md)

# scripts/

Operator and developer tooling. Nothing here is part of the ingest critical path
except `apply_schema.py` and `apply_analytical.sh`, which CI calls on every run.

Grouped by when you would reach for them.

## Run on every ingest (CI calls these)

| Script                | What it does                                                                                                                                                                                                                                                           |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `apply_schema.py`     | Applies `src/store/schema.sql`, then every `src/store/migrations/*.sql` in order. Idempotent. **CI uses `psql` via `.github/actions/apply-schema` instead** — it parses SQL comments correctly and fails on the first real error; this script is the local equivalent. Runs with `lock_timeout=15s` like CI; exits 1 when nothing was applied (no `POSTGRES_URL`, no driver, failed connection). |
| `apply_analytical.sh` | Applies the analytical layer (`src/store/analytical/01…19`) — dims, fact matviews, fraud screens, ranking functions, and schema `api`. Run **after** data exists.                                                                                                      |

## Health and diagnostics (read-only, safe against production)

| Script                        | What it does                                                                                                                                |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| `smoke_api_v2.py` | Check 92 standard v2 operations by default. Use `--scope session` for the seven user-only POSTs or `--scope all` for both sets. Without a token, test the access gates. With a private user `SILO_TOKEN`, pass `--expect-tier signed_in` or `--expect-tier pro` to verify the results. Add `--list` to preview the calls offline. |
| `verify_pipeline.py`          | The quality gate. Runs verification queries against live Supabase. **If a change makes this fail, the change is wrong — not the verifier.** |
| `check_staleness.py`          | Ingest-staleness check behind `watchdog.yml`; re-runs ingest when a dataset falls behind.                                                   |
| `backfill_coverage_snapshot.py` | `backfill.yml`'s inspect-coverage job: marks audit rows still `running` after 24 h as `error` (its one write), then prints the ingest log and `data_coverage`. |
| `backfill_fi_year_gate.py`    | `backfill.yml`'s FI skip-if-complete gate for one matrix year; reads the dispatch inputs from env and writes `skip=true` to `$GITHUB_OUTPUT`. Read-only. |
| `audit_coverage.py`           | Reports what data actually exists per table, so a dashboard figure can be judged against its own coverage.                                  |
| `audit_matview_dependents.py` | What a `CASCADE` drop of each matview would destroy. Read before touching `fact_*`.                                                         |
| `db_parity.py`                | Lists user tables/views with row-count estimates — used to compare two databases.                                                           |
| `list_tables.py`              | Every schema / table / row-count / column. Broader than `db_parity.py`, handy for a first look at an unfamiliar database.                   |
| `_check_conn.py`              | Bare connection check, then an estimated row count per table from `pg_class.reltuples` (never `COUNT(*)`). Rewrites `:6543`→`:5432` defensively; see `docs/reference/supabase_operations.md`. |
| `trace_view.py`               | Reads the diagnosis run traces in R2 (ADR 0003): `list` the keys, `show` one as a timeline (spans, sections, agents, Revisor removals) or several as one row each; `exposure TICKER <trace key or engine.json>` says where one asset's exposure comes from (direct and through each fund, with the CDA month). Times in UTC-3. |

## Offline development (no Supabase credentials needed)

| Script                  | What it does                                                                                                             |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `seed_local_db.py`      | Seeds a local DuckDB with real CVM data fetched live from dados.cvm.gov.br.                                              |
| `run_analysis_local.py` | Runs the analytical queries against that local DuckDB. Pairs with the seeder for a ~2-minute offline verification.       |
| `explore_cvm_output.py` | Hits real CVM URLs and prints raw field names and sample rows. The first thing to run when a `FIELD_MAP` stops matching. |

## Build and setup

| Script                   | What it does                                                                                                                                                              |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `promote_dashboard.sh` | Promotes the newest READY production deployment and then **proves** the public host serves it, by comparing `/data/manifest.json` against the branch alias. Run daily at 08:00 UTC by `publish_check.yml`. Exit 1 = the dashboard is serving a stale build. Needs `VERCEL_TOKEN` to promote; without it, still checks and fails loudly. |
| `vercel_should_build.sh` | Vercel `ignoreCommand`. Builds only when `dashboard/`, `vercel.json` or itself changed; a preview that merges `main` is judged by what the pull request changes. **Exit codes are inverted per Vercel's contract: 0 SKIPS, 1 BUILDS.** Fails open. |
| `gen_contracts.py` | Check or regenerate the SQL catalog, gateway grants, SDK contract, public API descriptions and reference pages. Use `--check` in CI and `--write` after editing definitions. |
| `gen_gateway_grants.py` | Generate file 54's reconciliation list from the exact grants beside each analytical definition. Included in `gen_contracts.py`. |
| `gen_openapi.py`         | Regenerates `openapi.json` from a Postgres with the analytical layer applied; CI fails when it is stale.                                                                  |
| `install_hooks.sh`       | Points git at `.githooks/` (pre-commit secret + syntax checks).                                                                                                           |
| `setup_agents_wizard.sh` | The owner's steps for the agent loop (OPEN_ITEMS item 13), run by hand on the owner's machine: creates the three `agent:*` labels, creates or re-passwords the read-only role `silo_sentinel` from `docs/reference/security/sentinel_readonly_role.sql` (after a confirmation), tests its login on the session pooler, and walks the cloud environment that holds `SENTINEL_DATABASE_URL`. Values go to `.env` only; nothing secret is printed. Re-run to rotate the password. |
| `rotate_db_password.sh` | Rotating the database owner's password, run by hand on the owner's machine after the reset in the Supabase dashboard. Tests the new password on the session pooler **before** writing anything, then updates `SUPABASE_POOLER_URL` and `POSTGRES_URL` in `.env` and the GitHub secret `POSTGRES_URL`, and walks the one Vercel edit (`EVIDENCE_SOURCE__supabase__password`, production and preview together). The password is never printed. GitHub secrets and Vercel sensitive variables cannot be read back, so the flow only goes outward. |
| `build_etf_seed.py`      | Regenerates the curated B3 ETF seed at `src/store/seeds/etf_registry_seed.csv`.                                                                                           |

## One-off repairs (they write; the owner runs them)

| Script                       | What it does |
| ---------------------------- | ------------ |
| `null_fidc_unfiled_pl.py`    | Sets `cvm_fidc_mensal.vl_patrim_liq` to NULL where no valid PL was filed (#1266, owner's option 1): 2013-2024 rows whose key has no tab IV row passing the ingest's validation (absent, or a negative filed PL), and 2025+ rows with a negative PL. Every row and its other columns stay. Reads tab IV through the ingest's fetcher and derives keys as the ingest does (the year's 12 members together); never selects by `fetched_at`, which the upsert does not refresh. Month by month through `pg_client`, one transaction per month, counts before and after, 5 sample rows per month. Refuses (and exits 1) a year whose tab IV is not read in full, a month with no valid tab IV key in it, or one whose targets exceed `--max-share` (5%). Reports only unless `--apply` is given. Safe to run twice. |
| `drop_perfil_day1_twins.py`  | Deletes the `cvm_fi_perfil` rows dated on day 1 that have a twin on another day of the same month (#1121; an early file version left 9,204 of them). Month by month through `pg_client`, one transaction per month, row counts before and after. Reports only unless `--apply` is given (`--dry-run` is the default). Lists the day-1 rows with no twin and counts the fund-months with rows on 2 or more other dates; it changes neither. Safe to run twice. Run it after the re-ingest of 2026-08 and 2026-09: `--start 2026-08 --end 2026-09 --dry-run`, then the same with `--apply`. |
| `convert_credit_legacy.py`  | Moves the legacy `fact_credit_market` rows to the once-per-row layout of #1388 (`fact_credit_observation` plus `b3_credit_capture_row`), following the plan of PR #1393 (#1395). Batches of 20 captures, oldest first, one transaction each: hash-clash check (within the batch and against stored observations), insert observations and links (`ON CONFLICT DO NOTHING`), count and content checks before the delete, delete, counts after. A failed check rolls the batch back and exits 1. `--dry-run` runs 1 batch and rolls it back, printing the counts and the estimated size gain; `--full` runs every batch and stops at `--max-minutes` (330), exit 0 with what is left, rerun to continue; `--vacuum` runs `VACUUM FULL fact_credit_market` and refuses while any legacy row remains. Dispatched by `credit_legacy_convert.yml`. Safe to run twice. |
| `fix_cia_eps_scale.py`      | Divides the stored per-share lines of `cia_account` (`cd_conta` `3.99` and under, scale MIL or MILHAO, non-zero) by the scale the ingest used to apply (#1115: MIL stored a basic EPS of 3.24 as 3240.00). Exact numeric arithmetic, every published decimal kept (needs migration 89; it refuses before); the float noise the old ingest left after migration 89 is rounded away at 6 decimals and counted. Year by year of `dt_refer` through `pg_client`, one transaction per year, counts before and after, 5 sample rows. Reports only unless `--apply` is given (`--dry-run` is the default). **Runs once**: each year's transaction writes a row in the marker table `cia_account_eps_scale_fix` (created by `--apply`), and `--apply` with a marker row present exits 2 and changes nothing (`--apply --resume` finishes a run that stopped half way). It also refuses once `cvm_ingest_log` shows an ITR/DFP slice that stored rows with `parser_version` 4 or later, so run it right after the merge and before the next ingest. |

## One-off, historical

Kept for provenance. The Supabase cutover is long finished; these are not part of
any current workflow and should not be needed again.

| Script                | What it does                                                             |
| --------------------- | ------------------------------------------------------------------------ |
| `supabase_cutover.py` | Verified the original cutover: connect, confirm the rebuilt schema.      |
| `finish_cutover.sh`   | Driver for that cutover. Referenced only by a comment in `.env.example`. |

## queries/

Thirteen numbered read-only SQL files (`01_market_overview.sql` …
`13_instrument_lifecycle.sql`) used by the verification scripts and for ad-hoc
inspection. They are plain `psql`-runnable SQL, not templates.

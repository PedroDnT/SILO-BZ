[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/PedroDnT/SILO-BZ)

# SILO-BZ: Brazilian Public Financial Data Warehouse & Bounded AI Serving Layer

`SILO-BZ` is a production headless data platform and read-only serving contract for Brazilian public markets. GitHub Actions crons ingest daily filings from **CVM**, **BACEN**, **IBGE**, **ANBIMA**, **B3** (including Fundos.NET), and **Tesouro Nacional**, validate every record through `DataValidator`, upsert idempotently into **Supabase PostgreSQL** (`public.*` landing tables -> analytical views & schema `api.*`), and serve verified, source-traced answers to researchers, dashboards, and AI agents.

It is built for financial accountability and reproducible analysis — never advice, ratings, or allegations. A failed fetch raises, missing fields remain `NULL` (zero imputation), oversized queries are refused with SQLSTATE `22023` (never silently truncated), and every forensic or credit flag is emitted strictly as a **review lead**.

## Start Here

| Surface | Link |
| --- | --- |
| **Commercial Wedge A Spec (FIDC Monitor)** | [`docs/WEDGE_SPEC.md`](docs/WEDGE_SPEC.md) · [`wedges/fidc_monitor/SAMPLE_OUTPUT.md`](wedges/fidc_monitor/SAMPLE_OUTPUT.md) |
| **Data Readiness & Governance Audit** | [`docs/audit/DATA_READINESS_AUDIT.md`](docs/audit/DATA_READINESS_AUDIT.md) (Score: **86/100**) |
| **Runnable Examples** | [`examples/mcp_credit_agent_demo.py`](examples/mcp_credit_agent_demo.py) · [`examples/quant_pit_benchmark.py`](examples/quant_pit_benchmark.py) · [`examples/pit_credit_analytics.sql`](examples/pit_credit_analytics.sql) |
| **Live Dashboard** | [silo-bz-deloslabs.vercel.app](https://silo-bz-deloslabs.vercel.app/) (Evidence.dev static snapshot, rebuilt Mondays via deploy hook) |
| **Read API (PostgREST)** | `https://zcjbtpxuhdekpwcxmepn.supabase.co/rest/v1/` (schema `api`, public publishable key, open read) |
| **Remote MCP (`silo-mcp`)** | `https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-mcp` (**100 live tools**, read-only Streamable HTTP) |
| **Caller Docs & Agent Entry** | [Mintlify](https://octo-98895abd.mintlify.site/) (`api-docs/`) · [`skill.md`](skill.md) · [`llms.txt`](llms.txt) |

---

## 5-Stage Data Lineage

```mermaid
flowchart LR
    S1["1. Public Regulatory Sources<br/>CVM · BACEN · IBGE · B3/FNET · ANBIMA"]
    S2["2. Python 3.12 ETL & DataValidator<br/>src/fetchers · src/parsers · src/pipeline<br/>CNPJ/date checks · ID_SUBCLASSE guard"]
    S3["3. Supabase PostgreSQL Warehouse<br/>psycopg2 ON CONFLICT DO UPDATE<br/>public.* landing -> schema api.* (v97)"]
    S4["4. Bounded Read Serving<br/>PostgREST api.* · serve/ (Flask)<br/>silo-mcp (100 tools) · 1,000-row 22023 cap"]
    S5["5. Consumers & Commercial Wedges<br/>Wedge A FIDC Monitor · Evidence Dashboard<br/>Cloudflare Portfolio Engine · SDK & Agents"]

    S1 --> S2 --> S3 --> S4 --> S5
```

---

## The Five Non-Negotiable Data-Integrity Rules

Enforced across `AGENTS.md`, `.githooks/pre-commit`, `.claude/hooks/`, and the offline `pytest` suite:

1. **Never fabricate.** No fallback dicts, no forward-fills, no guessed closes, no name-based entity joins; `NULL` stays `NULL`.
2. **Never swallow a failure.** Network/DB errors raise or write an audit row to `cvm_ingest_log`.
3. **Preserve provenance.** Every row carries natural keys directly from source (e.g., 14-digit `cnpj`, `period`/`dt_comptc`, `fnet_id`) and its raw filing payload.
4. **Validate before upsert.** Every record passes `DataValidator` (`src/parsers/validation.py`); invalid rows are dropped and counted, never coerced.
5. **Idempotent by construction.** Named `UNIQUE` constraints + `ON CONFLICT ... DO UPDATE` through `src/store/pg_client.py` only.

---

## Verified Live Dataset & RPC Readiness

Verified via live read-only PostgREST and `silo-mcp` dry-runs on **2026-12-10 23:28–23:43 UTC-3** (`2026-12-11T02:28–02:43Z`; full table in [`docs/audit/DATA_READINESS_AUDIT.md`](docs/audit/DATA_READINESS_AUDIT.md)):

| Family / Surface | Coverage / Verified Endpoint | Live Status (`api.catalog()` **v97**, **36 datasets**) |
| --- | --- | --- |
| **CVM FIDC (7 datasets)** | `funds_fidc`, `fidc_aging`, `fidc_cedentes`, `fidc_sacados`, `fidc_scr`, `fidc_sectors`, `fidc_tranches` | **FRESH** (`as_of: 2026-11-30`, `complete_through: 2026-10-31`; landed `2026-12-10 03:17 UTC-3` / `06:17Z`) |
| **B3 Fundos.NET (FNET)** | `fnet_documents`, `api.fund_restatements`, `api.fund_restatement_diff` | **FRESH** (`as_of: 2026-12-10`); narrow 3-day window returns **HTTP 200 (122 rows)**; unfiltered 30d hits `57014` timeout (use `p_cnpj` or `<= 7d`) |
| **CVM FI / FII / FIAGRO / FIP** | `funds` (`2026-12-09`), `fund_nav`, `funds_fii`, `api.fii_property_history` | **FRESH** (`api.fii_property_history` `11728688000147` 2024 -> **HTTP 200, 105 rows**) |
| **CVM Listed Companies** | `financials` (`2026-09-30`), `company_events` (`2026-12-05`), `api.financial_statement_history` | **FRESH** (`PETR4` `DRE` 2024 -> **HTTP 200, 258 rows**) |
| **BACEN & IBGE Macro** | `macro_series` (`2026-12-10`), `ptax`, `focus_expectations`, `inflation`, `inflation_items` | **FRESH** (`api.focus_expectations` IPCA 2025 -> **HTTP 200, 10 rows**) |
| **B3 Cash / Deriv / Rates / BDI** | `quotes`, `derivatives`, `index_history`, `di_futures`, `reference_curves`, `short_interest`, `lending_trades` | **FRESH** (`2026-12-09`, BDI ratchet intact; `investor_flow` T+2 `2026-12-07`) |
| **Forensic & Credit Screens** | `api.screen_evergreen_aging`, `api.screen_delinquency_drivers` | **HTTP 200** bounded (`consistent_worsening`); **HTTP 400 (`22023`)** unfiltered — proving the 1,000-row hard cap live |
| **Remote MCP (`silo-mcp`)** | `POST /functions/v1/silo-mcp` (`tools/list`) | **HTTP 200, 100 tools live** |
| **ANBIMA / Credit Implied** | `anbima_classes` (`2026-11-01`) | **PARTIAL** — class aggregates fresh; `anbima_capture.yml` failed (`2026-12-10 18:56 UTC-3` / `21:56Z`) and `credit_implied.yml` skipped |

Full table-by-table inventory: [`api-docs/data-inventory.mdx`](api-docs/data-inventory.mdx) and [`docs/reference/DATA_INVENTORY.md`](docs/reference/DATA_INVENTORY.md).

---

## Tested Quickstart

Requires **Python 3.12** (tested locally with Python `3.12.13`).

```bash
# 1. Provision virtual environment and dev dependencies
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
bash scripts/install_hooks.sh      # pre-commit: secrets, syntax, bash -n

# 2. Run targeted offline test suite (zero network, zero DB required)
.venv/bin/pytest tests/test_wedge_fidc_monitor.py tests/test_fidc_drift_and_pit.py tests/test_research_agent_eval.py -v

# 3. Run the bounded silo-mcp & api.* credit agent demo (live read-only, or --offline)
.venv/bin/python examples/mcp_credit_agent_demo.py --max-funds 3 --restatement-days 3
.venv/bin/python examples/mcp_credit_agent_demo.py --offline

# 4. Run Wedge A: FIDC Delinquency, Subordination & Restatement Monitor (live read-only, or --offline)
.venv/bin/python -m wedges.fidc_monitor.run_demo --max-funds 5 --restatement-days 3
.venv/bin/python -m wedges.fidc_monitor.run_demo --offline
```

Full offline test suite (`pytest tests/ -q`): 5,580+ offline unit and contract tests (on macOS, 2 GNU-`date` tests in `test_vercel_build_gate.py` are Linux-CI-only; see `.claude/skills/run-silo-bz/SKILL.md`).

---

## Architecture & Reading Surfaces

Four short architecture pages in `docs/architecture/` (full doc map: [`docs/README.md`](docs/README.md)):

| Page | Answers |
| --- | --- |
| [SYSTEM](docs/architecture/SYSTEM.md) | What the parts are, who reads what, which boundaries matter |
| [DATA_FLOW](docs/architecture/DATA_FLOW.md) | How a source file becomes a row, a matview, and an `api` answer |
| [OPERATIONS](docs/architecture/OPERATIONS.md) | The daily timeline, and what a failed run leaves behind |
| [DECISIONS](docs/architecture/DECISIONS.md) | The rules already decided, each with its source |

| Surface | What it is | Link |
| --- | --- | --- |
| **Read API (v1)** | Schema `api` over PostgREST (`rpc/catalog`, `rpc/coverage`, typed RPCs, `api.panel`). Requests >1,000 rows are refused with `22023`, never truncated | [`api-docs/quickstart.mdx`](api-docs/quickstart.mdx) |
| **`serve/`** | Local read-only Flask adapter over schema `api` (`python -m serve.app`, `127.0.0.1:8080`); not an ingest trigger | [`docs/reference/API.md`](docs/reference/API.md) |
| **MCP server (`silo-mcp`)** | Read-only remote MCP (Deno Edge Function), 100 live tools, one PostgREST request per call | [`api-docs/mcp.mdx`](api-docs/mcp.mdx), [`supabase/functions/silo-mcp/`](supabase/functions/silo-mcp/) |
| **API v2 & SDK** | `silo-api` gateway (14 resources), `silo-mcp-v2` (14 tools), Python `sdk/` (`SiloClient.rpc()` + `silo.v2` with bounded pagination) | [`api-docs/v2/quickstart.mdx`](api-docs/v2/quickstart.mdx), [`docs/planning/API_V2.md`](docs/planning/API_V2.md) |
| **Dashboard** | `dashboard/`, Evidence.dev static snapshot (22 pages, including `/dormant`, `/filings`, `/options`, `/recent`), rebuilt Mondays via deploy hook | [live site](https://silo-bz-deloslabs.vercel.app/), [`dashboard/README.md`](dashboard/README.md) |
| **Portfolio Diagnosis Engine** | Cloudflare Worker (`silo-demo-health`) + isolated Container (`src/portfolio/`) computing deterministic metrics before LLM synthesis, with private R2 OTLP traces | [`deploy/cloudflare/README.md`](deploy/cloudflare/README.md) |
| **Webapp & Notebooks** | `webapp/` (Evidence.dev over CIA Aberta, not hosted on Vercel) and runnable research notebooks | [`webapp/README.md`](webapp/README.md), [`notebooks/`](notebooks/) |

---

## Operating It

Everything runs in GitHub Actions against Supabase; there is no ingest server to keep up. All times are shown in **UTC-3 (Brasília)**, with UTC in parentheses where matching a UTC schedule.

| Workflow | When | What |
| --- | --- | --- |
| `test.yml` | every PR and push | offline pytest suite; on dispatch, a read-only `api.*` smoke against production |
| `daily_ingest.yml` | 03:00 UTC-3 (06:00 UTC), and on dispatch | `daily` is the scheduled run, ANALYZE and analytical refresh included; `analytics-only` is just those two; `b3-backfill` loads yearly COTAHIST zips; `b3-cash-dividends` loads B3's cash-distribution history; `b3-trade-consolidated` loads fixed income ETF prints; `b3-credit` loads one owner-approved slice of B3 OTC debentures (`<= 7d`); `b3-corporate-events-full` sweeps corporate events; `balancete-summary`, `cda-fund-name`, `cda-vacuum-full` handle FI maintenance. `rebuild_dashboard=true` also fires the Vercel deploy hook |
| `watchdog.yml` | after daily run; 07:40 UTC-3 (10:40 UTC) | self-healing re-run of stale slices, FNET, FNET diffs, and RJ |
| `health.yml` | after daily run; 07:30 UTC-3 (10:30 UTC) | DB health gates comparing audit logs against landed tables |
| `backfill.yml` | on dispatch | historical fills, one entity at a time; `fi_doc_type` repairs one FI source; `fnet_start` / `fnet_end` / `fnet_sweep` make an FNET-only dispatch |
| `anbima_capture.yml` | Saturdays 09:00 UTC-3 (12:00 UTC) + dispatch | weekly ANBIMA debenture and CRI/CRA terms, agenda, and indicative rates |
| `credit_implied.yml` | 06:00 UTC-3 (09:00 UTC) when `B3_CREDIT_ENABLED=1` + dispatch | calculated implied yield for B3 DEB trade PUs (`api.credit_implied_rate`) |
| `research_snapshot.yml` | Sundays 12:17 UTC-3 (15:17 UTC) when `SNAPSHOT_ENABLED=1` + dispatch | read-only Parquet snapshot + `manifest.json` export |

Additional CI, deployment, and agent workflows: `market_backfill.yml`, `research_build.yml` (DUSTIN-BR walk-forward matrix & model), `deploy_mcp.yml`, `deploy_cloudflare.yml`, `engine_image.yml`, `portfolio_effort_ab.yml`, `cnpj_length_check.yml`, `codex.yml`, `conventions.yml`, `dependabot_automerge.yml`, and `gate_files.yml`.

```bash
# Local pipeline commands (require POSTGRES_URL in .env)
python scripts/apply_schema.py                         # schema + migrations (idempotent)
bash scripts/apply_analytical.sh                       # analytical layer, after data exists
python -m src.pipeline.run_daily                       # incremental daily run
python -m src.pipeline.run_backfill --start-year 2019  # historical backfill
python scripts/verify_pipeline.py                      # live quality gate against Supabase
```

Day-to-day maintenance: [`docs/reference/DATABASE_MAINTENANCE.md`](docs/reference/DATABASE_MAINTENANCE.md) · Operator scripts: [`scripts/README.md`](scripts/README.md) · Agent rules & changelog fragments: [`AGENTS.md`](AGENTS.md) & [`docs/planning/changelog.d/`](docs/planning/changelog.d/).

---

## What Is Intentionally Not Here

- **No ingest HTTP API.** Pipeline writes happen only via GitHub Actions and CLI (`src/pipeline/`); callers read schema `api`.
- **No fabricated quotes or imputed missing values.** Quotes come strictly from B3 public COTAHIST zips; unknown tickers return empty results, never guessed closes.
- **No local Postgres as source of truth, no Alembic.** Supabase PostgreSQL is the single warehouse (ephemeral local Postgres is used only by `.claude/skills/run-silo-bz/smoke.sh` for testing).
- **No investment advice or fraud allegations.** Every screen and Wedge A signal is strictly a `review_lead` for human verification.

---

## What's Next

- Open work & operator register: [`docs/planning/OPEN_ITEMS.md`](docs/planning/OPEN_ITEMS.md) (index: [`docs/planning/README.md`](docs/planning/README.md))
- Build-out history: [`docs/planning/CHANGELOG.md`](docs/planning/CHANGELOG.md)
- Serving roadmap: [`docs/planning/SERVING.md`](docs/planning/SERVING.md)

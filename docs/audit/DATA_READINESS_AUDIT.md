# SILO-BZ Data Readiness & Governance Audit

**Audit Date:** 2026-12-10 23:30 UTC-3 (`2026-12-11T02:30:00Z`)  
**Auditor:** `@data-audit` (Phase 1, read-only)  
**Repository:** `PedroDnT/SILO-BZ` (`/Users/pedrotodescan/Dev/SILO-BZ/SILO-BZ`)  
**Git State (recorded read-only via `git status -sb` / `git log`):**
- Branch: `main...origin/main [ahead 1, behind 52]`
- Local `HEAD`: `527963f3` (`Add research note comparing public data coverage and ingestion patterns`), local catalog **v91** (`openapi.json`: 94 paths; `sdk/silo_client/contract.json`: 78 RPCs).
- `origin/main` tip: `b4e388a5` (`Add streaming ZIP member parser with strict cp1252 C1 decoding (#1305)`), catalog **v95+**.
- Live Production Supabase (`zcjbtpxuhdekpwcxmepn`): `api.catalog()` is **v97**; `silo-mcp` serves **100 tools**.
- Local Python environment note: `.venv/` is not present in this checkout and system `python3` (`/opt/homebrew/opt/python@3.15/bin/python3.15`) has no `pytest` installed; Phase 2 workers creating/using `.venv` must use Python 3.12 + `pip install -r requirements-dev.txt`.

**MCP Availability Status:**
- `supabase` MCP: **UNAVAILABLE** (`SKIPPED_NO_MCP` for direct SQL `pg_class.reltuples` / `query_logs` / `cvm_ingest_log` inspection; mitigated via live read-only PostgREST `api.catalog()` / `api.coverage()` / `api.*` RPC dry-runs using the public publishable key documented in `api-docs/quickstart.mdx`).
- `silo-mcp` MCP client: **UNAVAILABLE** (`SKIPPED_NO_MCP` for native MCP client tool calls; mitigated via live read-only JSON-RPC `POST /functions/v1/silo-mcp` `tools/list` dry-run).
- `github` MCP: **UNAVAILABLE** (`SKIPPED_NO_MCP` for MCP tool; mitigated via `gh api` REST calls outside sandbox).
- `context7` MCP: **UNAVAILABLE** (`SKIPPED_NO_MCP`).

---

## 1. Repo Rules & Hook Contract

### (a) Hard Data, Code, & Style Invariants (`AGENTS.md`, `CLAUDE.md`, `.claude/skills/silo/SKILL.md`, `.githooks/pre-commit`)
1. **Source of Truth:** `AGENTS.md` is the authoritative rule file for all agents (must stay `< 32 KiB`). `CLAUDE.md` only imports `AGENTS.md` and adds Claude Code hook mechanics. Never add rules to `CLAUDE.md` directly.
2. **`.agents/skills` Symlink Status:** `.agents/` does **not** exist in the repo root (`ls: .agents: No such file or directory`). Per `CLAUDE.md` L48–50 and `#681`, root `skills-lock.json` pins vendored local skills installed into gitignored `.agents/`; **no symlink to `.claude/skills` is tracked or allowed**. Project skills live exclusively in `.claude/skills/`.
3. **Data Integrity (Non-Negotiable):**
   - **Never fabricate data:** A failed fetch must `raise` — never return fallback dicts, guessed prices, or forward-filled values (`NULL` stays `NULL`). Mocks live in `tests/` only.
   - **No silent `except: pass`** around network/DB calls; failures must `raise` or write to `cvm_ingest_log`.
   - **Preserve provenance:** Natural keys directly from source; one `cvm_ingest_log` row per slice.
   - **Validate before upsert (`DataValidator`):** Drop invalid rows and count them; never coerce guesses. Only `mapping.coerce("cnpj")` zero-padding to 14 digits is permitted; CPF-capable columns stay `TEXT`.
   - **Idempotent upserts only:** Named `UNIQUE` constraints + `ON CONFLICT ... DO UPDATE` (never plain `INSERT`). Always route DB access through `src/store/pg_client.py`.
   - **No Neon references:** `.githooks/pre-commit` blocks any staged addition containing `neon` (case-insensitive); project is Supabase-only.
   - **No secrets in repo:** `.githooks/pre-commit` runs `scripts/check_secrets.py --staged`; blocks private `.env` files and embedded Postgres credentials.
4. **Row-Cap & Serving Contract (`api.*`):**
   - Every capped `api.*` function **refuses** above 1,000 rows via `api.assert_row_cap(...)` raising SQLSTATE `22023` (never trims silently).
   - Never `GRANT anon` on `public` landing tables (`cvm_*`, `b3_*`, `cvm_ingest_log`).
   - Adding/changing an `api.*` endpoint requires: (1) SQL + `assert_row_cap`, (2) `CATALOG_VERSION` bump + `scripts/gen_catalog_sql.py`, (3) `scripts/gen_openapi.py`, (4) `scripts/gen_mcp_contract.py` + `t()` entry in `supabase/functions/silo-mcp/tools.ts`, (5) `scripts/gen_sdk_contract.py`. `tests/test_mcp_contract.py` and `tests/test_sdk_rpc.py` enforce full agreement.
   - **Merging to `main` deploys nothing** to Supabase (`daily_ingest` `mode=analytics-only`), `silo-mcp` (`deploy_mcp.yml`), or Vercel (`dashboard/` only via deploy hook).
5. **Docs, Changelog, & PR Discipline:**
   - **Changelog fragments:** Never edit `docs/planning/CHANGELOG.md` directly. Add one file per branch: `docs/planning/changelog.d/<YYYY-MM-DD>_<branch-with-slashes-as-dashes>.md` containing one markdown table row (or commit trailer `No-changelog: <reason>`). Never drop/reword existing rows from `origin/main` (enforced in CI + pre-push hook).
   - **Architecture pages:** Touching owned paths requires updating `docs/architecture/{SYSTEM,DATA_FLOW,OPERATIONS,DECISIONS}.md` in place (caps: 4 KiB; `DECISIONS.md`: 5 KiB) or adding a `No-architecture-change: <reason>` trailer.
   - **Ready-for-review PRs:** Always open PRs ready for review (never draft, except scheduled `agent:*` routines). Never push to a branch whose PR is already merged.
   - **Multi-agent locking:** Claim issues with `Claimed by: <agent> · branch <branch>` and check open PR file overlap via REST (`gh api`, never GraphQL).
6. **Public-Facing Output & Timestamps:**
   - **Vendor naming:** Do not name upstream data sources or vendors in public-facing output (docs, landing pages, commit messages) unless explicitly approved by the owner.
   - **UTC-3 rule:** Quote all times in UTC-3 (Brasília, `America/Sao_Paulo`), adding UTC in parentheses when matching a UTC source. Never alter cron schedules, `TZ`, SQL `AT TIME ZONE`, or stored `timestamptz`.
   - **Discovery is not prioritization:** Report newly discovered issues; do not widen task scope without owner approval.
   - **Environment:** Never run `npm install` from `$HOME` or repo root (`cd dashboard/` or `cd webapp/` first). On macOS, `date` is BSD `date` (use `gdate` or portable tests).

### (b) Commands Enforced by `.claude/hooks/` & `.githooks/`
| Hook File | Trigger | Exact Enforced Check / Command | Failure Behavior |
|---|---|---|---|
| `.claude/hooks/post-edit.sh` | `PostToolUse` (`Write\|Edit`) | `.venv/bin/python -m py_compile <file>` on any `.py`; `.venv/bin/pytest tests/ -q --tb=line` when editing `src/*`, `serve/*`, `tests/*`, or `scripts/*` (300s timeout) | `exit 2` + hook JSON |
| `.claude/hooks/pre-push-docs.sh` | `PreToolUse` (`Bash(git push *)`) | Checks `docs/planning/changelog.d/*.md` fragment (or `No-changelog:`), zero dropped rows vs `origin/main` merge bases, `docs/architecture/*.md` updates + 4/5 KiB caps (or `No-architecture-change:`), and once-per-branch `README.md`/`OPEN_ITEMS.md` staleness check | `permissionDecision: "deny"` |
| `.claude/hooks/no-push-merged-branch.sh` | `PreToolUse` (`Bash(git push *)`) | REST `gh api repos/{owner}/{repo}/pulls?state=closed&head={owner}:<branch>` — blocks pushing to an already-merged branch | `exit 2` |
| `.claude/hooks/npm-cwd-guard.sh` | `PreToolUse` (`Bash`) | Blocks `npm i\|install\|ci` (non-global) in `$HOME` or any dir without `package.json` | `exit 2` |
| `.claude/hooks/session-start.sh` | `SessionStart` | `git fetch -q origin main`, last 5 commits, open PRs via REST `gh api` | Non-blocking |
| `.githooks/pre-commit` | `git commit` | `scripts/check_secrets.py --staged`, blocks `neon` in staged diff, `bash -n` on `*.sh`, `py_compile` on `*.py` | `exit 1` |

### (c) `.claude/skills/` Applicability Matrix for Downstream Workers
| Downstream Worker | Mandatory `.claude/skills/` to Load | Why |
|---|---|---|
| `@pipeline-fix` | `silo`, `ship-api-change` (if touching `api.*`), `run-silo-bz`, `ship` | Enforces ingest/field-map/migration integrity, `DataValidator`, `assert_row_cap`, local ephemeral Postgres smoke, and PR/docs rules |
| `@wedge-builder` | `silo`, `ship-api-change`, `run-silo-bz`, `ship` | Required for any new/updated `api.*` screen/RPC, catalog bump, OpenAPI/MCP/SDK contract regeneration, and local smoke |
| `@pack-ai-fde` | `silo`, `run-silo-bz` (plus `ship` if opening a PR) | Needs read-only `api.*` / `silo-mcp` refusal semantics (`22023`, `57014`, `NULL` != 0) and public-facing vendor-naming rules |
| `@pack-quant` | `silo`, `run-silo-bz` (plus `ship` if opening a PR) | Needs `close_total_return` vs `close_adj`, BDI ratchet/is_total, FIDC `as-filed` unbounded numeric conventions, and `api.panel` contract |
| `@verifier` | `silo`, `run-silo-bz`, `branch-audit` | Verifies offline pytest suite, contract alignment (`test_mcp_contract.py`, `test_sdk_rpc.py`, `test_research_agent_eval.py`), ephemeral Postgres `smoke.sh`, and branch/hook compliance |
| *(Coordinator / Register)* | `orchestrate`, `fix-register`, `tech-debt` | Issue triage, queue selection, register maintenance, and tech-debt audits |

---

## 2. Live Coverage Audit

### Execution Method & Provenance
- **Live PostgREST Read-Only Dry-Run** (`python3` HTTP `POST` to `https://zcjbtpxuhdekpwcxmepn.supabase.co/rest/v1/rpc/coverage` and `/rpc/catalog` using the public publishable key from `api-docs/quickstart.mdx`): **HTTP 200**, `catalog` **v97**, `coverage` **36 datasets**.
- **GitHub Actions Status** (`gh api repos/PedroDnT/SILO-BZ/actions/workflows/.../runs`): verified live workflow runs as of 2026-12-10.
- **Direct Postgres Row Counts (`pg_class.reltuples`) & `query_logs` Errors:** `SKIPPED_NO_MCP` (`supabase` MCP unavailable in this environment). Static table inventory cross-checked against `docs/reference/DATA_INVENTORY.md` and `src/store/schema.sql`.

### Live `api.coverage()` Summary (36 Datasets, Verified 2026-12-10 23:28 UTC-3)
| Source Family | Dataset (`api.coverage()`) | `as_of` / `newest_period` | `complete_through` | Last `landed_at` (UTC-3 / UTC) | Freshness / Status |
|---|---|---|---|---|---|
| **CVM FIDC** | `funds_fidc`, `fidc_aging`, `fidc_cedentes`, `fidc_sacados`, `fidc_scr`, `fidc_sectors`, `fidc_tranches` (7) | `2026-11-30` | `2026-10-31` | `2026-12-10 03:17` (`06:17Z`) | **FRESH** (M-1 complete, M-0 partial) |
| **CVM FI / Funds** | `funds` (`2026-12-09`), `fund_nav`, `funds_fi` (`2026-12-01`) | `2026-12-01..09` | `2026-11-01` | `2026-12-10 03:17` (`06:17Z`) | **FRESH** |
| **CVM FIAGRO / FII / FIP** | `funds_fiagro` (`2026-11-01`), `funds_fii` (`2026-11-01`), `fii_property_history` (`2026-09-30`), `funds_fip` (`2025-12-31`) | `2025-12-31..2026-11-01` | `2026-10-01` (FII/FIAGRO) | `2026-12-07..10 03:19` (`06:19Z`) | **FRESH** (FIP annual/quadrimestral) |
| **CVM Listed Co.** | `financials` (`2026-09-30`), `company_events` (`2026-12-05`) | `2026-09-30` / `2026-12-05` | `None` (event/quarterly) | `2026-12-10 03:19` (`06:19Z`) / `2026-12-07` | **FRESH** (Q3-2026 ITR landed) |
| **FNET (B3 Docs)** | `fnet_documents` | `2026-12-10` | `2026-12-09` | `2026-12-10 03:47` (`06:47Z`) | **FRESH** (T-0/T-1) |
| **BACEN** | `macro_series` (`2026-12-10`), `ptax` (`2026-12-09`), `focus_expectations` (`2026-12-04`), `inflation` (`2026-10-01`) | `2026-10-01..12-10` | Matches `as_of` | `2026-12-10 03:19` (`06:19Z`) | **FRESH** |
| **IBGE** | `inflation_items` | `2026-10-01` | `2026-10-01` | `2026-12-10 03:19` (`06:19Z`) | **FRESH** |
| **B3 Cash / Deriv / Rates** | `quotes`, `derivatives`, `index_history`, `di_futures`, `dollar_futures`, `reference_curves`, `trade_consolidated_history`, `credit_market_history` | `2026-12-09` | `2026-12-09` | `2026-12-10 03:46–03:59` (`06:46–06:59Z`) | **FRESH** (T-1) |
| **B3 BDI Ratchet** | `short_interest`, `short_interest_by_sector`, `lending_trades`, `lending_participants` (`2026-12-09`), `investor_flow` (`2026-12-07`, T+2) | `2026-12-07..09` | Matches `as_of` | `2026-12-10 03:20–03:22` (`06:20–06:22Z`) | **FRESH** (ratchet intact) |
| **ANBIMA** | `anbima_classes` | `2026-11-01` | `2026-11-01` | `2026-12-10 03:20` (`06:20Z`) | **PARTIAL** — class aggregates fresh, but `anbima_capture.yml` (debenture/CRI/CRA terms & rates) **FAILED** |

### Workflow, Watchdog, & Sentinel Status (Verified via `gh api`)
- **`daily_ingest.yml`:** **GREEN** — `success` on `2026-12-10 03:02 UTC-3` (`06:02Z`, run `48484094811`) and `2026-12-09 03:02 UTC-3` (`06:02Z`, run `48240630823`).
- **`watchdog.yml` (Ingest Watchdog):** **GREEN** — `success` on `2026-12-10 07:44 UTC-3` (`10:44Z`, run `48528164475`) and `2026-12-10 04:19 UTC-3` (`07:19Z`, run `48494643477`).
- **`health.yml` (DB Health):** **RECOVERED** — failed on `2026-12-10 04:19 UTC-3` (`07:19Z`) and `07:36 UTC-3` (`10:36Z`), then **succeeded** on manual dispatch `2026-12-10 15:52 UTC-3` (`18:52Z`, run `48621475688`).
- **`anbima_capture.yml`:** **RED (P1 for Wedge B)** — failed on `2026-12-10 18:56 UTC-3` (`21:56Z`, run `48656850623`) and `2026-10-30 18:49 UTC-3` (`21:49Z`, run `41133808400`).
- **`credit_implied.yml`:** **SKIPPED** on schedule 3 consecutive days (`2026-12-08..10 06:06–06:08 UTC-3` / `09:06–09:08Z`).
- **`Sentinel` (B7 Scheduled Agent):** Per `docs/planning/OPEN_ITEMS.md` §13, Sentinel is scheduled while Builder/Scout remain paused, and Sentinel's provider-side execution still requires runtime verification (no dedicated GitHub Actions workflow; `codex.yml` runs on `issue_comment` / manual dispatch).
- **Supabase `query_logs` errors & `pg_class.reltuples`:** `SKIPPED_NO_MCP` (requires `supabase` MCP). Last recorded DB size in `OPEN_ITEMS.md` §10 was `87.18 GB / 135 GB` (65%, measured `2026-10-05 UTC-3`).

---

## 3. CVM 2026 FIDC Compatibility Audit

Inspected `src/fetchers/cvm_config.py` (L297–456), `src/pipeline/cvm_pipeline.py`, `src/pipeline/ingest_fidc.py`, and `src/parsers/field_maps/fidc_*.py`:

1. **2019–2024 ZIPs under `/HIST/`:** **COMPATIBLE.**
   - `cvm_config.py` configures 11 `hist_mensal_tab_*` datasets (`tab_IV`, `tab_II`, `tab_I`, `tab_VIII`, `tab_X`, `tab_X_7`, `tab_VI`, `tab_X_2`, `tab_X_3`, `tab_X_4`, `tab_X_6`) pointing to `{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip` for `year <= 2024` (`_FIDC_HIST_LAST_YEAR`), and switches cleanly to monthly `{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip` for `2025+`.
   - Field maps accept both legacy `CNPJ_FUNDO` (through 2020/2023) and CVM 175 `CNPJ_FUNDO_CLASSE`.
   - `ingest_fidc_mensal` merges `tab_VI` (`vl_inadimpl`) and `tab_II` (`vl_total`) into `cvm_fidc_mensal` on `(cnpj, period)` for both eras (`#1104`, `#1120`).
   - Note: `cvm_fidc_garantia` (`tab_X_7`) ingestion was intentionally stopped on `2026-10-18` (`#877`) because no downstream view reads it; existing rows are kept.
2. **`Tabela VIII` (`cvm_fidc_sacado`):** **COMPATIBLE.**
   - `src/parsers/field_maps/fidc_sacado.py` ingests `inf_mensal_fidc_tab_VIII_{year}{month:02d}.csv` (both HIST 2013–2024 and 2025+ monthly) with `CONFLICT = ("cnpj", "period", "seq")`, mapping `SEQUENCIAL` (1..25) and `VALOR` (anonymized top-25 debtors, stored as filed).
3. **`ID_SUBCLASSE` (RCVM 175 Multi-Subclass Risk — P1 Gap):** **NOT YET SUPPORTED IN `cvm_fidc_*` SCHEMA.**
   - Empirical audits in `fidc_mensal.py` L35, `fidc_aging.py` L9, and `fidc_setor.py` L21 confirm that CVM's 2026-06 / 2026-07 FIDC monthly CSVs shipped **no `ID_SUBCLASSE` column** (unlike `cvm_fi_diario`, `cvm_fi_lamina`, and `cvm_fi_cda_*`).
   - **Risk:** None of the `cvm_fidc_*` tables include `id_subclasse` in their `CONFLICT` keys (`cvm_fidc_mensal` / `cvm_fidc_aging`: `(cnpj, period)`; `cvm_fidc_tranche`: `(cnpj, period, classe_serie)`). If CVM adds `ID_SUBCLASSE` to FIDC tabs or two subclasses share a `(cnpj, period)` or `(cnpj, period, classe_serie)`, `upsert_rows` will silently overwrite the first row. `@pipeline-fix` should add a duplicate-key / `ID_SUBCLASSE` header-drift guard in `ingest_fidc.py` so unexpected `ID_SUBCLASSE` columns fail loudly rather than silently colliding.
4. **Rolling Weekly `reapresentações` (Point-in-Time History vs. Overwrite — P1 Design Fact):** **OVERWRITES IN PLACE ON `cvm_fidc_*`; TRACKED ONLY VIA FNET.**
   - All `cvm_fidc_*` landing tables upsert via `ON CONFLICT (cnpj, period[, ...]) DO UPDATE`. Because CVM's FIDC CSVs carry no `versao` column, re-ingesting a month during the 4-month gap-aware daily window **overwrites** the prior filing in place (unlike `cvm_fii_mensal`, which keys on `versao` via migration 43).
   - Point-in-time restatement detection therefore relies entirely on **B3 Fundos.NET (`fnet_document`, `fnet_document_pair`, `fnet_document_diff`)**, served by `api.fund_restatements` and `api.fund_restatement_diff` (which compare XML bodies of original `AP` vs. voluntary `RE` / CVM-required `RC` filings). This is sufficient for Wedge A's Restatement Monitor, **provided** we clearly document that `cvm_fidc_*` tables reflect latest-as-revised values while `fnet_document_diff` provides the restatement audit trail.

---

## 4. `api.*` RPC & `silo-mcp` Readiness Audit

### Verified Research RPCs (`research_examples/agent_eval.py` & `tests/test_research_agent_eval.py`)
Live read-only HTTP dry-run executed against `https://zcjbtpxuhdekpwcxmepn.supabase.co/rest/v1/rpc/*` on `2026-12-10 23:28–23:30 UTC-3`:

| Endpoint | Local `openapi.json` (v91) | Local `sdk/contract.json` | Live `silo-mcp` (`tools/list`) | Live PostgREST Dry-Run Result |
|---|---|---|---|---|
| `api.financial_statement_history` | Present | Present | Present | **HTTP 200** (`p_id='PETR4'`, `p_statement='DRE'`, 2024 → **258 rows**) |
| `api.fii_property_history` | Present | Present | Present | **HTTP 200** (`p_cnpj='11728688000147'`, 2024 → **105 rows**) |
| `api.focus_expectations` | Present | Present | Present | **HTTP 200** (`ExpectativasMercadoAnuais`, `2025`, `IPCA`, Jan 1–15 2025 → **10 rows**) |
| `api.screen_evergreen_aging` | Present | Present | Present | **HTTP 200** (12m, 70%, 10pp → **7 rows**) |
| `api.screen_delinquency_drivers` | Present | Present | Present | **HTTP 400 (`22023`)** unfiltered (1,000-row cap proven live); **HTTP 200** (`p_driver='consistent_worsening'`, `100M`, `5pp` → **7 rows**) |
| `api.fund_restatements` | Present | Present | Present | **HTTP 500 (`57014`)** on 30-day unfiltered window (timeout); **HTTP 200** on 3-day window (`2026-12-01..03` → **122 rows**) |

### `silo-mcp` & Contract Findings
- **Live `silo-mcp` (`https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-mcp`):** `POST tools/list` returned **HTTP 200**, **100 tools** (`271,578` bytes). All 3 research RPCs, all 5 FIDC structure RPCs (`fidc_cedentes`, `fidc_sacados`, `fidc_portfolio`, `fidc_tranches`, `fidc_aging`), all 10 forensic screens, `fund_restatements`, `fund_restatement_diff`, `debt_issues`, `credit_market_history`, and `credit_implied_rate` are live.
- **1,000-Row Hard Cap (`api.assert_row_cap`):** Verified both statically (`src/store/analytical/19_api_contract.sql` L195–210) and live (`api.screen_delinquency_drivers` returned HTTP 400 with SQLSTATE `22023` explaining why it refused rather than truncated).
- **Defects Identified:**
  1. **P1 (`research_examples/agent_eval.py` L603):** `_published_demo_access()` parses `api-docs/agents.mdx` for `export SILO_URL=` and `export SILO_ANON_KEY=`, which have moved to `api-docs/quickstart.mdx`. Calling `--public-demo` fails with `RuntimeError`.
  2. **P1 (`api.fund_restatements`):** Unfiltered 30-day queries hit PostgREST anonymous statement timeout (`57014`). Downstream consumers (and Wedge A) must pass `p_cnpj` or narrow windows (`<= 7 days`), or add an index/date-window guard.
  3. **P1 (Local Checkout Drift):** Local `main` is 52 commits behind `origin/main` (v91 vs v95+ on `origin/main`, v97 live). Phase 2 workers must branch from up-to-date `origin/main` (never from stale local `main` commit `527963f3`).

---

## 5. Sibling Ecosystem Inspection (Verified via `gh api`)

| Repository | Last Push (UTC-3 / UTC) | Lang | Exact Reusable Modules / Functions | Recommendation: Port vs. Cross-Link |
|---|---|---|---|---|
| **`PedroDnT/fund-screens`** *(renamed from `funds_fraud_alert`)* | `2026-12-09 07:52` (`10:52Z`) | Python / HTML | 16 modular analyzers in `src/analyzers/`: `ValuationSmoothingAnalyzer`, `ConcentrationAnalyzer`, `FraudSchemeDetector`, `BenfordLawAnalyzer`, `QuotaholderAnalyzer`, `CrossFundIssuerAnalyzer`, `CrossFundPriceDivergenceAnalyzer`, `EnhancedPhantomAssetDetector`, `ManagerNetworkAnalyzer`, `WindowDressingDetector`, `PortfolioReconciliationAnalyzer`; plus `src/explain/signal_registry.py` & `src/utils/severity.py` | **PORT** selected FIDC-compatible detectors (`ValuationSmoothingAnalyzer`, `ConcentrationAnalyzer`, `signal_registry` review-lead wording) into Wedge A over `SILO-BZ` `cvm_fidc_*` + `fnet_*` tables; **cross-link** full HTML investigation TUI/dashboard |
| **`PedroDnT/delos-oracle`** | `2026-09-18 17:35` (`20:35Z`) | TypeScript / Python / Rust | `backend/bcb_client.py` (BCB series 433/12/432/1/189/226, 8-decimal Chainlink scaling, 75-day monthly vs 2-day daily heartbeat staleness logic), `backend/services/anomaly_detector.py`, `programs/delos-oracle/src/lib.rs` | **CROSS-LINK** (Solana/Anchor rate oracle; heartbeat staleness heuristic is a useful reference for `watchdog.yml`, not needed for Wedge A) |
| **`PedroDnT/dexter-bz`** | `2026-08-13 13:49` (`16:49Z`) | TypeScript | `src/pipelines/fraud/{anomalies,data,report,resolve,types}.ts`, `.claude/agents/fraud-reviewer.md`, `src/tools/finance/brazil-bonds.ts`, `src/tools/finance/providers/{bcb-sgs,cvm}.ts` | **CROSS-LINK / REFERENCE** (`fraud-reviewer.md` review-lead prompt rubric and `pipelines/fraud/report.ts` structured brief format useful for `@pack-ai-fde`) |
| **`PedroDnT/volatility-forecasting`** | `2026-10-01 19:21` (`22:21Z`) | Python | `code/03_run_core_models.py` (GARCH/HAR/Tree models), `code/05_dm_tests.py` (Diebold-Mariano), `code/05b_mcs_spa.py` (MCS/SPA), `data/br_iv/ivolbr_raw.csv` | **CROSS-LINK** for `@pack-quant` benchmark/statistical test templates (`dm_tests`, `mcs_spa`) |
| **`PedroDnT/HedgeFund-AgentsOrch`** | `2026-08-13 19:07` (`22:07Z`) | Python | `Orquestra.py`, `tools.py`, `brapi_wrapper.py` (older BrAPI-based multi-agent prototype) | **CROSS-LINK ONLY** (superseded by SILO-BZ `api.*` + `silo-mcp`) |
| **`PedroDnT/LLM_FinancialAnalysis`** | `2024-10-24 16:29` (`19:29Z`) | Python / Notebook | `A_dataloader.py`..`F_fetcher.py`, `call.py` (2024 financial statement LLM replication) | **CROSS-LINK ONLY** (legacy) |
| **`PedroDnT/BrazilianVIX`** | `2026-08-13 13:37` (`16:37Z`) | Notebook / Python | `VolCalculation.ipynb`, `oplab_api.py` (IV calculation over Brazilian options) | **CROSS-LINK** for `@pack-quant` (potential future work over `api.option_chain`) |
| **`PedroDnT/SILO-BZ#1228`** | Closed `2026-12-05 18:40` (`21:40Z`) | Issue | Escritura (IPE) debenture indexer extraction gates (`codex/1228-escritura-gates`, plus `vw_fre_debt_terms_cda_indexer` in `#1294`) | **ALREADY CLOSED** (code/migration landed; paid extraction run still pending owner dispatch) |

---

## 6. Readiness Score & Commercial Wedge Selection

### Overall Readiness Score: **86 / 100**
- **Data Freshness & Pipeline Health (26/30):** Core CVM/B3/BACEN/IBGE/FNET pipelines are green (`daily_ingest` + `watchdog` green `2026-12-10`, 36 live datasets in `api.coverage()`). Deductions: `anbima_capture.yml` failing (`-2`), `credit_implied.yml` skipped (`-1`), `health.yml` intermittent morning failures (`-1`).
- **API & MCP Contract Maturity (27/30):** Live catalog v97, 100 `silo-mcp` tools, all 3 research RPCs verified HTTP 200, 1,000-row `22023` refusal verified live. Deductions: `fund_restatements` 30-day timeout (`-1`), `agent_eval.py` `--public-demo` path bug (`-1`), local checkout 52 commits behind `origin/main` (`-1`).
- **CVM 2026 FIDC Readiness (17/20):** HIST 2013–2024 + 2025+ monthly + `tab_VIII` fully working and fresh through `2026-11-30`. Deductions: no `ID_SUBCLASSE` drift guard (`-2`), `cvm_fidc_*` overwrites on restatement without landing-table versioning (`-1`, mitigated by FNET diff).
- **Commercial Reuse & Governance (16/20):** Strong hook/test/integrity culture and active `fund-screens` detector library. Deductions: `supabase` MCP unavailable in current swarm runtime (`-2`), `.venv` absent in local checkout (`-2`).

### Selected Commercial Wedge: **Wedge A — FIDC Delinquency, Subordination & Restatement Monitor**

**Rationale (Why Wedge A over Wedge B):**
1. **Live Data Readiness (~92% for Wedge A vs. ~65% for Wedge B):** All 7 FIDC datasets (`2026-11-30`) and `fnet_documents` (`2026-12-10`) are live and fresh today. By contrast, Wedge B is blocked by failing `anbima_capture.yml`, skipped `credit_implied.yml`, unexecuted paid extraction runs for `#1228`, and ~46% FRE issuer coverage with no ISIN-to-B3 bridge.
2. **Existing Live Primitives:** SILO-BZ already serves `fidc_tranches`, `fidc_aging`, `fidc_cedentes`, `fidc_sacados`, `fidc_portfolio`, `fund_restatements`, `fund_restatement_diff`, `screen_evergreen_aging`, `screen_delinquency_drivers`, `screen_restatements`, `screen_late_filers`, and `screen_silent_filers` via both PostgREST and `silo-mcp`.
3. **High-Leverage Sibling Reuse:** `PedroDnT/fund-screens` (actively updated `2026-12-09`) provides battle-tested `ValuationSmoothingAnalyzer`, `ConcentrationAnalyzer`, and `signal_registry` review-lead framing ready to pair with SILO's `cvm_fidc_tranche` subordination metrics and `fnet_document_diff` restatements.
4. **Strict Compliance Framing:** Every monitor flag is strictly emitted as a **review lead** (matching SILO's `SCREEN_LEAD()` contract: *"A SIGNAL, NOT A VERDICT"*), citing exact CVM/FNET natural keys, periods, and thresholds — never an allegation.

### Prioritized Defect & Action List for Phase 2
- **P0 (Operational Prerequisite):** Branch Phase 2 work from current `origin/main` (not stale local `main` `527963f3` which is 52 commits behind), and provision Python 3.12 `.venv` with `requirements-dev.txt`.
- **P1 (`@pipeline-fix`):**
  1. Add `ID_SUBCLASSE` header-drift / duplicate-key guard in `src/pipeline/ingest_fidc.py` + offline test.
  2. Fix `research_examples/agent_eval.py::_published_demo_access()` to read `api-docs/quickstart.mdx` (fallback `agents.mdx`) + offline test.
  3. Investigate `api.fund_restatements` 30-day unfiltered timeout (`57014`) and document/enforce safe windowing.
- **P1 (`@wedge-builder`):** Build Wedge A (FIDC Delinquency, Subordination & Restatement Monitor) combining subordination ratio / senior-subordinate cushion tracking (`cvm_fidc_tranche`), delinquency/aging triggers (`screen_evergreen_aging`, `screen_delinquency_drivers`), concentration shifts (`fidc_cedentes`/`fidc_sacados`), and FNET restatement diffs (`fund_restatements`/`fund_restatement_diff`), porting review-lead framing from `fund-screens`.
- **P2 (Deferred / Do Not Widen):** `anbima_capture.yml` failure and `credit_implied.yml` skips (Wedge B dependencies) — log as separate issues for owner prioritization.

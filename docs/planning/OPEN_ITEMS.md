# Open items

Written 2026-09-18, closing the session that shipped catalog v28 and v29.
See [§29](#29-coverage-and-data-integrity) for current coverage work and incident
links. Older “Known good” checks describe their original dates.

This is the **single** register of open work. Items 7–11 were merged the same day
as a second list, in `README.md` of this directory, written by another session
that could not see this one; they are folded in here and that list is now a
pointer. Anything provisional or missing goes in this file.

Current API v2 rollout and agent activation are in item 27. Older dated
measurements and proposal sections below are historical context, not proof
that a failure or rollout gate is still current; verify their linked issues.

## API documentation discovery (#1150)

The [reference comparison](API_DOCS_REFERENCE_MAP.md) distinguishes existing v2 operations from missing products. PR #1151 published the first 74 operation pages. The [directory](../../api-docs/v2/endpoints.mdx) now covers 92 standard operations. The [signed supplement](../../api-docs/v2/signed-reads.mdx) covers seven additional user-only reads awaiting gateway rollout (§27).

## Known good as of 2026-10-06

| Surface              | State                                                                                                                                           |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Data API (PostgREST) | catalog **v75** live (`api.catalog()` read 2026-10-13)                                                                                          |
| Docs site            | Mintlify, from `docs.json` and `api-docs/`, at `octo-98895abd.mintlify.site` (checked 2026-11-30; Scalar retired, item 7)                     |
| Dashboard            | `silo-bz-deloslabs.vercel.app` and `silo-bz.vercel.app`, both 200 on 2026-10-06                                                                 |
| MCP                  | `silo-mcp` Edge Function answers at its public URL (405 to a bare GET, as a POST-only endpoint should)                                          |
| Test suite           | 3850 passed, 20 skipped on `main` with `requirements-dev.txt` installed (the suite needs it; `requirements.txt` alone collects 23 errors, #680) |

The done items (1, 2, 4, 5, 6, 7, 8, 9, 12, 16) are in
[`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md); each keeps a
one-line pointer below so the numbering holds.

---

## 1. ~~`balance_sheets` and `cash_flow_statements` — the other two endpoints~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 2. ~~`company_financials` and `income_statements` disagree on net income~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 3. `/growth` is fixed in the repo but not published anywhere

**Blocked 2026-09-25, cause established:** root `vercel.json` builds only
`dashboard/` (`cd dashboard && npm run build`), so `webapp/` is deployed by **no**
project; `CLAUDE.md`'s "both hosted under `silo-bz`" is wrong for `webapp/`.
Needs a decision: a new Vercel project rooted at `webapp/` (an account change),
or moving `/growth` and its sources into `dashboard/`.

`webapp/pages/growth.md` + `webapp/sources/supabase/cia_growth_*.sql`. The
fiscal-year bug is fixed on `main` (PR #270), but the page is **not reachable on
any public URL** — `/growth` is 404 on both dashboard hosts, which are the
`dashboard/` Evidence site, not `webapp/`.

So: no user ever saw the broken version, and no user sees the fixed one either.
Whoever owns the `webapp/` Vercel project needs to deploy it; this session could
not determine which project that is. (`webapp/README.md` records why none can
exist yet: `vercel.json` builds `dashboard/` only, so `webapp/` needs a second
Vercel project or another static host.) Evidence builds its parquet at deploy time,
so the source-query fix only takes effect on a rebuild.

Assessment 2026-10-13 (item 24): only `/growth` is backed by sources; `index`, `financials` and `events` query `cia_*` tables that have no source and would fail when built (inferred, not built).

## 4. ~~Two changelog rows render with phantom columns~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 5. ~~A `MAX()` over a filing date is not a period — check for more of these~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 6. ~~Deploying the API is manual, and that is easy to forget~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 7. ~~The docs site is on Mintlify's generated subdomain~~ (superseded)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 8. ~~Production deployments stopped taking the public hostnames~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 9. ~~`coverage().landed_at` reads a day stale for the B3 lending group~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 10. Supabase storage near the plan allowance

**Measured 2026-10-05 (UTC-3): 87.18 GB, 65% of 135 GB** (`pg_database_size`), with
`cvm_fi_balancete` empty (migration 62). The account table is gone, the database is
under the 100 GB line, and what is left is the owner's call on a smaller compute size.

**Decided 2026-10-01 (owner): retire `cvm_fi_balancete` behind a summary.** Nothing reads the
account table (31 GB, 27% of the database, which was 116 GB that day). Steps: (1) the summary
`cvm_fi_balancete_resumo` (migration 59) and its backfill, `daily_ingest` mode=balancete-summary;
(2) the fee accounts, mapped from CVM's COFI chart (Instrução CVM 438) and carried in the same
summary (done in migration 59); (3) the owner sees the month-by-month check, then the account table is
emptied (migration 62: a guarded TRUNCATE, not a DROP, because migration 22 alters the table on every
schema apply; it fires only when every stored month has summary rows, and the ingest writes only the
summary from then on); (4) the CDA tables stop repeating the fund name in `raw` (about 4.8 GB, measured
2026-10-01). Deleting rows does not shrink the billed disk; the saving comes from a smaller
compute size once the database is under 100 GB, the owner's call.

**Decided 2026-09-29 (owner): measure first, alarm at 90%, retention ready.**
DB Health read **115.65 GB, 86% of 135 GB** on 2026-09-29, after the CDA
block 1 refill (#348) grew `cvm_fi_cda` from 4.2 GB to 6.3 GB. It read
113.57 GB the day before. That is below the 118.1 GB measured on
2026-09-25, so the size is not climbing at a steady ~1.1 GB/day.

1. **Measure.** Read the size from DB Health's daily log for seven days,
   through about 2026-10-06, before choosing between a plan upgrade and
   retention.
2. **Alarm.** DB Health fails above 90%. The 85% warning stays.
3. **Retention.** If the alarm fires, retention falls on `cvm_fi_balancete`.
   The default is to keep 2019 onward. Measure the per-year sizes in Supabase
   first, and get the owner's OK before the delete runs.

**Re-measured 2026-09-25, BLOCKED on a retention decision (Pedro's call).**
`pg_database_size` = **118.1 GB, 87% of 135 GB**, up from 81% (~109 GB) on
2026-09-17: ~1.1 GB/day, which fills the allowance around **2026-10-10**.
Largest relations (incl. partitions and indexes): `cvm_fi_balancete` 33.6 GB,
`cia_account` 29.6 GB, `cvm_fi_cda_acoes` 12.6 GB, `cvm_fi_cda_cotas` 11.0 GB,
`cvm_fi_diario` 8.6 GB, `b3_cotahist` 8.2 GB. Options: a plan upgrade, or
retention on `cvm_fi_balancete` (the largest, and backfillable from CVM, so
dropping old years loses nothing unrecoverable). The daily growth rate is
inferred from two points, not a series; re-measure before acting on the date.

Reported at 81% of the 135 GB allowance on 2026-09-17 and **not re-measured
since**. Ingest stops when it fills, and the largest tables (`cvm_fi_diario`,
`cia_account`, `b3_lending_trade`) grow every day. Worth a real measurement and
a retention decision before it is urgent rather than after.

Assessment 2026-10-13 (item 24): the Receita Federal CNPJ register, a federal candidate, adds about 1.2 GB packed a month, so its decision depends on this item.

## 11. `sdk/silo_client` is not published

**Blocked 2026-09-25:** needs a PyPI account/project name and a token secret;
no repo change unblocks it.

`pip install silo-client` does not resolve; callers vendor the directory. See
[SDK.md](SDK.md) for what else the client is missing (PyPI, wheel CI, async).

## 12. ~~The inflation history is two one-off loads that have not run~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 13. B7 agent loop: Sentinel scheduled, Builder and Scout paused

**Codex workflow extension:** #1077 and #1078 implement issue replies and the shared
priority-ordered queue with a manual Builder dispatch. The weekly gate remains
unset pending a successful manual trial and draft-PR review (#1079). The legacy
Builder stays paused. Sentinel's provider-side execution still needs verification;
its registry id is not runtime evidence. See [registry](AGENTS.md#github-workflow-runners).

[AGENTS.md](AGENTS.md) is approved (2026-09-24). The manual Builder run on FIDC
informe `tab_X_7` (AGENTS.md §5) passed: PR #291 merged on 2026-09-24 with 0
human-edited lines after the agent's commit and a green first CI. The prompt
files `.claude/agents/scout.md`, `builder.md` and `sentinel.md` exist
(2026-09-25). Still the owner's: create the `agent:<name>`
labels, schedule the routines one at a time and fill in their ids in the
AGENTS.md §3a registry, and (optionally) run
`docs/reference/security/sentinel_readonly_role.sql` so the Sentinel can read
`cvm_ingest_log` and `fnet_document`; without it the Sentinel runs on the
public API only.

`bash scripts/setup_agents_wizard.sh` (2026-10-05) walks the owner through the
labels, the Sentinel role and its own cloud environment; the routines are then
created from a Claude session, which fills in the §3a registry.

**2026-10-06: the Sentinel is scheduled** (`trig_012S452r8KbfeRNkua8DVwzr`, daily
08:51 UTC, public mode). The owner chose to run only the Sentinel and to judge
it after about 2 weeks before the Builder and the Scout get routines. What the
setup showed:

- A routine made through the Claude Code MCP (`create_trigger`) has no
  repository and no GitHub access (403). Create it in claude.ai, Routines,
  with the repository attached. Remove the connectors it offers: the Sentinel
  is read-only.
- The routine's environment must allow `dados.cvm.gov.br`,
  `fnet.bmfbovespa.com.br` and the Supabase REST host in its network policy.
  The first test run got 403 from the proxy on all three.
- A raw TCP connection from the cloud sandbox to the Postgres pooler timed
  out (HTTPS worked), so the Sentinel's database mode is not usable there.
- First test with the network open: checks A (CVM headers) and C
  (`coverage()`) ran with no drift. Check B (FNET) did not finish: it needs
  about 15 paced day crawls, which is more than the foreground wait allowed.
  Open: make check B fit a run.

## 14. The gaps backlog: resolution plan (2026-09-24)

Sequences the [COMPETITIVE_GAPS.md](COMPETITIVE_GAPS.md) §7 backlog (B1 to B11).
B1, the FNET register, is built (migration 42) and served since catalog v33
(`api.fund_documents`, `api.fund_restatements`, #286). Waves run in order;
within a wave, items are independent unless marked.

### Wave 1: no decisions needed

| #   | Item                                                                                                                                                              | Catalog |
| --- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------- |
| 1a  | FNET backfill option in `backfill.yml`, so the `run_backfill --fnet-only --fnet-start … [--fnet-sweep]` load can be dispatched from Actions                       | none    |
| 1b  | Serve FNET: `api.fund_documents` and `api.fund_restatements`, following `19_api_contract.sql` (grants, catalog entry, contract test, OpenAPI, SDK version)        | v33     |
| 1c  | Lineage (B6): `git_sha` and `parser_version` on every `cvm_ingest_log` row, exposed through `coverage()`. After 1b, so the two catalog bumps do not collide       | v34     |
| 1d  | Housekeeping: the B3 BDI tables in `DATA_INVENTORY.md` §1 and §3, and `webapp/README.md` stating the site is built but not deployed (item 3). Done on this branch | none    |

Then run the FNET history backfill, **one year per dispatch, newest first**, so
a throttled or failed run costs one year and the most useful history lands
first.

### Decision gate 1: Pedro

Nothing in wave 2 that depends on these starts until each has an answer.

1. The older `fidc_*` endpoints trim silently at 500 / 5000 rows. Switch them
   to raise-only (SQLSTATE `22023`), like the newer ones?
   **Answered 2026-09-26: no.** Keep the silent trim; wave 2e is dropped.
2. Put `versao` into the keys of `cvm_fii_mensal` and `cvm_fii_periodic`? This
   changes their grain, and it is what stops a restatement overwriting the
   original (`DATA_INVENTORY.md` §2, `COMPETITIVE_GAPS.md` B4).
   **Answered 2026-09-26: yes.** Wave 2d is unblocked.
3. Where to host the read-only MCP (B2)? A new runtime; a Vercel function is
   the obvious candidate. **Answered:** a Supabase Edge Function, deployed
   2026-09-25 as `silo-mcp` (retired by #1065; MCP v2 `silo-mcp-v2` replaces it).
4. A read-only database role for the Sentinel agent ([AGENTS.md](AGENTS.md),
   item 13)?
   **Answered 2026-09-26: yes.** `docs/reference/security/sentinel_readonly_role.sql` plus
   `default_transaction_read_only = on`; the owner runs it by hand. Role not yet
   present (checked `pg_roles` 2026-09-26).

### Wave 2

| #   | Item                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | Needs              |
| --- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------ |
| 2a  | ~~`api.screen_restatements`: funds and months with restated filings, by `modalidade`~~ done, catalog v37 (`25_api_filing_screens.sql`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 | 1b                 |
| 2b  | ~~Filing punctuality and silent funds, from FNET delivery timestamps~~ done, catalog v37 (`screen_late_filers`, `screen_silent_filers`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | 1b                 |
| 2c  | B4, field-level restatement diffs (`fnet_document_diff`): designed in [DOCUMENTS.md](DOCUMENTS.md), §11 decided 2026-09-26 (slice 1: FIDC mensal, 2026 backfill); built: ingest (migration 46, `fnet_diff`) and serving (`fund_restatement_diff`, catalog v40)                                                                                                                                                                                                                                                                                                                                                         | 1b                 |
| 2d  | FII keys carry `versao`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                | gate 1, yes to (2) |
| 2e  | ~~`fidc_*` caps raise instead of trimming~~ (dropped: gate 1 answered no)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | gate 1, yes to (1) |
| 2f  | B4 backfill of 2025 and earlier: restatement diffs for older years, newest-first, one year per dispatch; depth and runner-time budget set from the 2026 run's runtime and FNET latency (DOCUMENTS.md §11, decision 6). **2026 evidence (2026-10-05):** 16 `fnet`/`diff` runs, all ok, 6.8 min on average and 27.5 at most, 333,988 diff rows; of 20,056 `fnet_document_pair` rows 1,986 are `compared`, 17,976 `unpairable_no_link` (no `cnpjFundo` link yet; decision 4 has them wait for the sweep, now 1/150 of the FII/FIDC registry a night), 88 `unsupported_root`, 6 `declared_mismatch`. Depth is Pedro's call | 2c's 2026 run      |
| 2g  | Distribution notices (#1433, design #1420): `fnet_distribution` and its raw bodies are built (migration 107, `src/pipeline/fnet_distribution.py`, daily over the last 7 delivery days). **Owner step:** after the merge, dispatch `backfill.yml` with `fnet_distribution` and `fnet_start` / `fnet_end`, one year per dispatch, newest first (about 5,000 notices, 1.5 h a year at 1 req/s), re-dispatching a year until the log says nothing is left. Not yet served: no view or `api.*` function. `scripts/check_staleness.py` flags `heal_fnet_distribution` (#1445). The watchdog retries the bounded daily queue on this flag only (#1536). Historical loads stay separate. | 1a |

### Wave 3

| #   | Item                                                                                                                                                                     |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 3a  | B2, the read-only MCP over schema `api`: **deployed 2026-09-25** (49 tools)                                                                                              |
| 3b  | ~~B3 remainder: `company_events`, `macro_series`, `ptax`~~; **done 2026-09-25** (catalog v38, `26_api_events_macro.sql`); CRI/CRA still parked: needs a third kind of id |
| 3c  | B5, Sheets and Excel recipes: shipped with 1d; the page described v1 CSV and left with v1 (#1065)                                                                                               |

### Wave 4: later, in order

- **B7.** One manual Builder run on FIDC `tab_X_7` (item 13), then Scout and
  Sentinel only if it passes. **Passed 2026-09-24 (PR #291); prompts written
  2026-09-25; labels and routines pending.**
- **B8.** DI curve and futures (`INSTRUMENTS.md` Phases B and C). **Ingest done
  2026-09-27 (PR #355, migration 48):** DI1 per contract from 2018, B3 `PRE`,
  `DOC` and `DPL` curves from 2008; **history loaded 2026-09-28** by the
  `market_backfill.yml` dispatches, with the `EIA_API_KEY` secret set. Gaps
  are the source's: B3 serves empty archives for `TS150827` and `PR210610`,
  `PR210104`'s newest version is malformed, and on 2018-05-10 and 2025-09-11
  its Price Report omits open interest for contracts that held positions
  (research doc §10, missing sessions). **Served since catalog v42** (`27_api_rates.sql`):
  `future_curve`, `future_series`, `curve`, `curve_history`, live after the
  next analytics apply and a `deploy_mcp.yml` run. **Shown on the dashboard's
  `/rates` page since 2026-09-30** (curves, breakevens, DI1 open interest). **Dollar futures (DOL, WDO)
  2026-10-21 (owner priority; #999 ingest, #1000 serving, catalog v76):** merged, **analytics applied and MCP
  deployed 2026-10-21** (runs 39612323250 and 39616858547); the daily run loads them and the history from 2018 is a
  one-time `market_backfill.yml` run (39617548892), **loaded 2026-10-21**: 2018-01-02 to 2026-10-20, the same sessions as DI1; the 2021 job is red only on `PR210104`, and the owner keeps that gap. `coverage()` gains a `dollar_futures` row (2026-10-22; live after the next analytics apply). COTAHIST has no futures; its
  `DOL*` codes are ETFs. The futures arm of
  `api.panel` (`id_type='future'`, phase B) is built (catalog v61). Owner decision: whether
  2021-01-04's DI1 may come from that day's earlier, well-formed versions of
  the Price Report. Owner-only, only if VIX itself is wanted: a signed Cboe
  licence (permissions@cboe.com) before setting the `CBOE_VIX_LICENSED`
  repository variable. Until then the risk regime is the OFR Financial Stress
  Index (`docs/reference/research/dustin_br_data_sources.md` §3.C).
- **B9.** Alerts, only on signals from waves 1 and 2 once they exist.
- **B10.** Document text (Stage 3), priority categories only.
- **B11.** Per-event adjusted prices, where verified.

Assessment 2026-10-13 (item 24): proposes dashboard pages and federal sources that this backlog does not list.

## 15. Portfolio diagnosis: decisions still open (2026-09-26)

Fee comparison slice (#614 / #609): implemented as `api.portfolio_fee_peers` and
`fees.comparison`; see [method and rollout](../reference/portfolio/fee-peer-comparison.md).
Analytical SQL, MCP and engine deployment plus live coverage/cold performance
validation remain. #609 was resolved by the owner on 2026-10-05; its data side
(branch `demo/equivalents-etf-peers`, catalog v66) adds ETF fee peers through the
class → index YAML (`src/portfolio/rules/equivalents/class_index.yaml`, every pair
`proposta` until the owner approves it) and `api.class_return_distribution`. The
engine copies the fund/ETF peer split and the report prints it (`demo/report-returns-tax`).
The owner approved the YAML's 11 pairs. The equivalente de mercado is wired in the engine (schema 1.13,
`equivalents`, `src/portfolio/market_equivalent.py`) and the report (branch `demo/equivalente-pct-cdi`), through
the new `api.portfolio_equivalents` (catalog v68). Open: the analytics-only apply and `deploy_mcp.yml` for
catalog v66 and v68, then live coverage. This does not complete #607 (brief).

Return block (#610, owner's resolution of 2026-10-05): implemented in the engine
only, schema 1.10 `returns` (`src/portfolio/returns.py`; keys in
[engine-output.md](../reference/portfolio/engine-output.md)); the report shows it,
and the tax block (#613, engine 1.11), since `demo/report-returns-tax`. "% do CDI" (engine 1.13, #606
addendum Q36) is computed only for a fund whose own filed benchmark (Extrato `PARAM_TAXA_PERFM` or lâmina
`INDICE_REFER`, served by `portfolio_fees` since catalog v68) is CDI or DI by the spelling list
`src/portfolio/rules/benchmark_cdi.yaml`. Remaining: fixed-income ETFs stay "não avaliado" until
`api.trade_consolidated_history` (catalog v65, #632) is deployed to the live MCP.
The per-asset performance attribution (owner, 2026-10-06) is the retroactive contribution of engine 1.15,
`returns.contribution`: back-cast from today's values, labelled, with the evaluated part's coverage and no portfolio
total.

**Superseded by map #510 (2026-10-03).** #340 and #341–#345 were closed as not
planned on 2026-09-30. The demo is now map #510 (its tickets say `Part of #510`; the `demo-diagnostico` label was retired 2026-10-13),
built on the Phase 0 note `docs/reference/research/portfolio-diagnosis-phase0.md`.
The owner's decisions of 2026-10-02 (UTC-3), recorded on #510:

- Hosting on Cloudflare: revised on #519 to one Worker (static assets) plus a
  Container for the Python engine, no Pages. The first safe deploy, a
  health-only Worker and Container (`deploy/cloudflare/`,
  `deploy_cloudflare.yml`), went green on 2026-10-03. The engine image
  (`deploy/cloudflare/engine/`, built and smoked by `engine_image.yml`) is
  step 1 of slice E; step 2 (#572) runs it as the Worker's Container behind
  `POST /diagnose` and an upload page, deployed on 2026-10-04, with silo-mcp and
  api.openai.com reached through the egress allow-list. **The report is blocked:**
  OpenAI answers 403 `model_not_found` for `gpt-6-luna` with the key in
  `OPENAI_API_KEY` (every gpt-6 model, per `probe_openai_models.yml`). Owner's
  choice of 2026-10-04: `gpt-5.1` at medium reasoning (`demo/llm-gpt-5-1`).
  Deploy run 37226627623 then produced a complete report (US$0.31, 218 s), but
  the marked one came back with narrative `unknown` and the privacy probe did
  not run; `fix/narrative-reason-header` names the cause in a header and runs
  the probe before failing. Run 37230811125 showed the Redator cut at 16,000
  output tokens (11,091 reasoning), so the OpenAI limit is 32,000
  (`fix/llm-max-tokens-32k`). Next: redeploy. OpenAI marks
  gpt-5.1 deprecated (shutdown 2027-04-01, replacement gpt-6-sol), so the model
  has to move again before then.
- Engine in Python `src/portfolio/`, set-based `api` functions in
  `31_api_portfolio.sql`, Supabase reached through the read-only `silo-mcp`.
- Sunday scope: spreadsheet input, blocks 1, 3, 10, 11, 14 (screens), 4, 2, PDF.
- The disclosed fund fee must be correct, not only the balancete estimate:
  slice A adds the `cad_fi` fee columns (migration 64) and the CVM lâmina.
- Cost cap US$1.00 per report; investigator cap 20 searches per report. The
  investigator is built (engine 1.12, #605, branch `demo/investigator`): inside
  the same US$1.00 cap (at most US$0.30 of it, LLM and Exa), 5 searches per item,
  180 s. It ships `on` since 2026-10-06 (`SILO_INVESTIGATOR` in `wrangler.jsonc`,
  owner's Q49, in place of a supervised run first). **Owner review:** the coordinator
  domains in `src/portfolio/rules/investigator/coordinators.yaml`: BTG (2026-10-05)
  and XP (2026-10-06) are `aprovada`; more can be proposed from
  `docs/reference/research/issue-document-sites.md`. Still open: the report's HTML section, `portfolio_instruments`
  serving the CRA/CRI ISIN (branch `demo/instruments-isin`), and a read path from
  R2 for the document cache.
- Report LLM (owner, 2026-10-03): the Anthropic key has no credits, so the Redator and
  Revisor run on OpenAI at medium reasoning (`SILO_LLM_PROVIDER=openai`, branch
  `demo/openai-provider`), `gpt-5.1` since 2026-10-04 (was `gpt-6-luna`); `anthropic` stays selectable, the cap is unchanged.
- **Parked:** the material-restatement thresholds below. Restatements are
  reported as "revised, not assessed" until they are set. The abnormal-movement
  rule is no longer parked: owner's decisions of 2026-10-03 are implemented as
  `api.portfolio_movement` (catalog v54) and the engine's `movement` section
  (schema 1.3), branch `demo/movement`: atenção beyond 2 class standard
  deviations (table only), forte beyond 3 (text, Investigator trigger), class =
  the ANBIMA class as filed in the Extrato, winsorized at the 1st and 99th
  percentile, at least 30 peers. Live after an analytical apply and a
  `deploy_mcp.yml` dispatch. Measured flag rates are 5.2% to 5.7% (beyond 2) and
  2.4% to 2.9% (beyond 3), below the owner's 10% and 6%; see the CHANGELOG row.
- **Served since catalog v51** (`31_api_portfolio.sql`): `api.portfolio_resolve`,
  `api.portfolio_fees`, `api.portfolio_lookthrough` (blocks 1, 3, 2, 10 of the
  engine). Live after the next analytical apply and a `deploy_mcp.yml` dispatch.
- **Catalog v52** (branch `demo/extrato`): the disclosed fee is read from the CVM
  Extrato first (`cvm_fi_extrato`, migration 66), then the lâmina, then cad_fi,
  with `filed_zero` and `implausible_filed`. Live after the schema apply, an
  analytical apply and a `deploy_mcp.yml` dispatch; the table is empty until a
  `daily_ingest` run (current file) or a `backfill.yml` `fi_doc_type=extrato`
  dispatch (yearly files, 2021 onward) loads it.
- **Engine and report on catalog v52** (branch `demo/engine-extrato`): `src/portfolio/fees.py` reads the
  Extrato columns and follows `disclosed_origin`; the report reads the engine through `report/adapt.py`.
  Both were tested offline against canned rows, not against the live function.
- **Catalog v55, engine 1.4** (#552, branch `feat/lamina-beside-extrato-552`): when the Extrato files 0 or
  above 5% a.a., `api.portfolio_fees` returns the lâmina's fee beside it, or makes a NEWER lâmina with a
  fee in (0, 5] the source (`fee_resolution`), and flags a factor of exactly 10 or 100
  (`extrato_scale_factor`). Nothing is rescaled or summed. Live after an analytical apply and a
  `deploy_mcp.yml` dispatch.
- **Catalog v56, engine 1.5** (branch `feat/fee-totals-lamina-etf`, owner's decisions of 2026-10-03): a
  `lamina_newer` fee is summed and compared like any disclosed fee, still flagged "fontes divergem". ETFs carry
  a fee: `portfolio_resolve` maps an ETF ticker to its CNPJ (`etf_ticker`) and `portfolio_fees` serves the
  etfsbrasil.com.br fee (`etf_site_*`), summed apart in the engine. Live after an analytical apply and a
  `deploy_mcp.yml` dispatch. Open: the ETF fee is a third-party scrape that self-skips without `APIFY_TOKEN`;
  a CVM-filed ETF fee source (the regulamento) is not ingested.
- **Catalog v57, engine 1.6** (branch `feat/etf-cotistas-pl`, owner's decision of 2026-10-03): each ETF line
  also shows the site's cotistas and PL from the fee's snapshot (`etf_site_nr_cotistas`, `etf_site_pl`),
  credited to etfsbrasil.com.br with the date, never summed. Live after an analytical apply and a
  `deploy_mcp.yml` dispatch. Open: CVM has no 2026 daily report row for any registry ETF, so the same
  `APIFY_TOKEN` dependency applies.
- **Engine 1.7** (branch `fix/portfolio-diagnosis-usefulness`, owner's approval of 2026-10-04, after a real
  41-line statement lost 52% of its value to one `portfolio_resolve` timeout): resolve is split and retried, a
  statement CNPJ identifies its fund when resolve does not, an infrastructure failure answers 503 instead of a
  PDF, the spreadsheet takes `vencimento` and `taxa`, repeated assets merge, the gaps section is fixed text, and
  the report gains issuer, maturity and FGC tables. Open: CRA/CRI/debenture identification by code (next PR);
  concentration by manager and fund liquidity need an `api` path for the manager's CNPJ and the lâmina's
  `qt_dia_pagto_resgate`, which no function serves today.
- **Engine 1.8** (branch `feat/portfolio-report-charts-fees-risks`, owner's brief of 2026-10-04): the report gains
  static SVG charts beside their tables, the fee headline "Quanto a carteira paga em taxas" (`fees.summary`) and
  "Principais riscos" (`risks`, fixed thresholds in `src/portfolio/risks.py`). Open: the liquidity risk row stays
  "não avaliado" for the same missing `api` path as above.
- **Catalog v61** (branch `feat/api-portfolio-instruments-terms`, migration 73): the two `api` paths the items
  above were waiting for. `api.portfolio_instruments` maps a statement's CRA/CRI code to its series in
  `cvm_securit_serie` and a debenture ticker to CDA block 4 (ISIN, issuer code, funds holding it, their mark);
  `api.portfolio_fund_terms` serves the manager and administrator from `cvm_fund_registry` and the redemption
  terms from the Extrato, else the lâmina. Live after the schema apply (index), an analytical apply and a
  `deploy_mcp.yml` dispatch. Open: the engine side (identification by code, concentration by manager, the
  liquidity risk row) is a separate branch.
- **CVM 175 levels** (#543, branch `claude/cvm175-levels-543`, migration 67):
  `cvm_registro_fundo` / `_classe` / `_subclasse` let a class reach its fund by
  `ID_Registro_Fundo` and a subclass its class by `ID_Registro_Classe`. Empty until
  the next `daily_ingest` applies the migration and loads the registry; then check
  that class → fund links resolve (132 of 36,770 did in `cvm_fund_registry`). Not
  served yet: `api.portfolio_resolve` / `portfolio_lookthrough` would need a view
  over the three tables.

The list below is the 2026-09-26 state, kept for the parked thresholds and the
other open points. Design: `PORTFOLIO_DIAGNOSIS.md`. Old tickets: map #340
(#341–#345), closed.

Data blockers:

- **#348 is done.** CDA block 1 had kept one bond per fund. #357 fixed the
  key, and every year from 2005 to 2026 was re-ingested with `backfill.yml`
  `fi_force` (#358), in runs 36334547066 and 36507066869 (2026-09-27 and
  2026-09-28). The issue was closed on 2026-09-29.
- **#352 is open:** CDA block 2.

Neither blocks writing code; each blocks a demo number.

- **Equal-risk-contribution grouping.** Holding level is the default. Open:
  whether a what-if may group by issuer or asset class instead.
- **Minimum history per holding.** How many of the 60 monthly returns a holding
  needs before it enters the covariance; fewer is an unknown section, never a
  filled series.
- **Material-revision fields and thresholds.** The named field list and the
  numbers, keyed on `field_path` / `leaf` (`cvm_column` is NULL). Set when the
  demo FIDC is chosen.
- **Demo portfolio positions.** About eight real positions containing the three
  planted findings: a directly held stock also held through a fund, a material
  FIDC restatement, an NTN-B.
- **Warning severity scale.** Not designed.

## 16. ~~Two B3 matviews have no refresh path (found 2026-09-29)~~ (done)

Moved to [`docs/archive/OPEN_ITEMS_DONE.md`](../archive/OPEN_ITEMS_DONE.md) on 2026-10-06.

## 17. Audit protocol and the 2026-10-02 architecture review: resolved and open

Written 2026-10-02 from an architecture review that found six deepening
candidates. Candidate 02 (one audit protocol for ingest slices) is mostly built;
the rest was looked at and deliberately left. Nothing here is broken in
production. The code changes below deploy with the next daily ingest, not at
merge.

### Resolved

| PR   | What it settled                                                                                                                                                                                                                                                                                                                |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| #495 | ANBIMA, ETF market and CVM could finish without a `cvm_ingest_log` row (integrity rule 3); they now always write one. `AGENTS.md` now states the real `upsert_rows` signature and chunk (500 by default, CI sets 5000).                                                                                                        |
| #496 | ANBIMA raises when a boletim parses to zero records (owner decision), instead of logging a clean empty run. `run_b3_events`'s docstring says what the step does.                                                                                                                                                               |
| #497 | `cnpj_length_check.yml`, a read-only, manual workflow with no secrets, that measures CNPJ digit lengths in CVM source files. It cannot touch the database or the dashboard.                                                                                                                                                    |
| #498 | Rule 4 says what `mapping.coerce("cnpj")` does (strip punctuation, zero-pad to 14). Measured 2026-10-02: every fund, class, company, FIDC and FII identity CNPJ already has 14 digits, so it pads nothing there. A column that can hold a CPF is typed `text`.                                                                 |
| #499 | `ingest_log.audited` can end a run `skipped`, or `error` without raising, through `Outcome(rows, status, error)`. A bare row count still means `ok`.                                                                                                                                                                           |
| #500 | Market and ANBIMA write their audit rows through `audited`; their own start and finish code is gone.                                                                                                                                                                                                                           |
| #501 | All 14 `B3Ingestor` methods go through one `_audited` helper; `_log_start`, `_log_finish` and `_doc_type_of` are gone. A partial B3 failure still writes an `error` row and returns normally, so the step stays green (owner decision). `audited` takes an optional `run_id` for the corporate-event sweep's proof provenance. |

Decisions taken by the owner on 2026-10-02: ANBIMA raises on an empty parse; B3
partial failure keeps exit 0 and the docstring says so; measure the CNPJ padding
before changing rule 4.

### Open

1. ~~**Check the B3 audit rows after the next daily run.**~~ Done 2026-10-05:
   the twelve `b3` `doc_type` values kept their names, and each of the four
   sweeps of the last three days carries a `run_id` matching its
   `corporate_events` row. The errors in the week are the source's (BTBTrade
   504/499 on 10-01, a FORWARD-less 2025-08-13 consolidated file) or the stale
   monthly caption #473 turned into a skip; `investor_participation` stops at
   2026-09-30 by design (T+2, the 10-01 reference needs the 10-05 session).
2. ~~**Phase 4 of candidate 02: CVM.**~~ Done 2026-10-07 (#691,
   `orchestrator/691-cvm-raises`): all `CVMIngestor` slices go through one
   helper, `_audited`; the 32 copied blocks are gone. Owner decision of
   2026-10-06: a failed CVM slice writes its `error` row, then raises, as BACEN
   does (B3 keeps exit 0, #501). `daily_update` and `backfill` run every other
   slice first, then raise `CVMRunFailed`; `run_daily` and `run_backfill` still
   run the other sources and exit 1. `_log_start` / `_log_finish` stay, because
   they hold the CVM status rules and the failure ledger.
3. **ETF market is not migrated.** It was a synchronous call from `run_daily`
   (since #868 its own job); folding it into the async `audited` would change
   the event loop. It already writes through `ingest_log.start` and `finish`.
4. **Candidate 01, one home for each API endpoint's facts.** The inventory found
   no drift across 67 endpoints, so the large refactor is not recommended. An
   optional small version: generate the `catalog.postgrest` dict and pin the SDK
   version. Owner has not decided. Partly done 2026-10-07 (architecture
   review, `claude/arch-endpoint-manifest`): `serve/endpoint_manifest.py` reads
   each endpoint's kind, parameters, grant and paging off the SQL; the row-cap
   lists and counts in `serve/catalog.py` come from one declaration that
   `tests/test_endpoint_manifest.py` pins against it. The `postgrest` dict is
   still typed by hand (now checked against the manifest). Also 2026-10-07
   (`claude/arch-mcp-tools-manifest`): the MCP tool names are generated from the
   manifest into `contract.generated.ts`; `tools.ts` keeps only titles.
5. **Candidates 03 to 06, untouched:** the CVM dataset matrix in one place; one
   source runner for the `run_*` entry points; row ingest as one module (parse,
   drop, count); a read-side seam so SQL rules are not restated in Python.
6. **Rule 4 says every record passes `DataValidator`, and the CVM ingests do not
   all do it.** Rule and code disagree; which one changes is the owner's call.
7. ~~**The CNPJ measurement did not cover** CDA, securitization, FIP, the ETF
   registry or company filings.~~ Measured 2026-10-05, every column a field map
   types `cnpj`, in every member the ingests read: CDA 2026-08 (all blocks,
   with block 2's `CNPJ_FUNDO_CLASSE_COTA`), FIP trimestral 2023 and
   quadrimestral 2025/2026, CRI/CRA/OTS informe mensal 2026, DFIN CRA/CRI 2025,
   IPE and FCA 2026, ITR 2026, DFP 2025, and the ETF seed (187 rows). All have
   14 digits, so `coerce` pads nothing there either. The one ragged column
   seen, `CNPJ` in the securitization `cedente_devedor` member (CPFs, text,
   10 to 33 digits), is not read by any ingest.
8. **CVM skip versus error is a substring match** on `"Data not found"`, from
   `ValueError(f"Data not found at {url}")` in `cvm_fetcher.py`. B3 and market use
   typed exceptions. A reworded message would turn a skip into an error.
   **Guarded 2026-10-04** (`tests/test_not_published_contract.py`): the fetcher's
   real messages are classified end to end, so a rewording fails CI. The typed
   exception no longer waits for item 2: since #691 every CVM slice ends in
   `_audited`, so only `cvm_fetcher.py` and `_classify_finish` change. Not
   started.
9. **Smaller findings:** ~~nine `tests/conftest.py` fixtures with no users~~
   (re-checked 2026-10-04: twelve, removed by owner's OK on
   `claude/remove-unused-conftest-fixtures`). ~~No pipeline-level test for
   `ingest_etf_market.py`~~: stale, `TestIngestEtfMarket` has covered the
   scrape, skip, error and audit paths since 2026-10-02; the default
   registry-ticker path and the dropped-record count got tests on
   `claude/etf-market-pipeline-test`, which also fixed (owner's OK) `_run()`
   returning `ingest_etf_market(conn)` unawaited, so
   `python -m src.pipeline.ingest_etf_market` scraped nothing. (ANBIMA's log
   columns are now tested through `daily_update`.)
10. **Stale remote branch `claude/audit-row-gaps`** (merged as #495, with later
    commits lost; the follow-up went out as #496). Delete only if the owner says so.

Assessment 2026-10-13 (item 24), on point 6: `DataValidator` runs on 15 of 75 datasets; the per-family table is in `DATA_INVENTORY.md` §1.

## 18. Brief and client constraints (#607, #614)

Implemented on `demo/brief-client-fit`: brief, expandable appendix, HTML upload delivery with browser PDF on request, optional declared client constraints and factual maturity/cash checks. Profile suitability remains not assessed. Deploy and live owner-portfolio validation pending. Contract: `docs/reference/portfolio/brief-client-fit.md`.

## 18. Debenture secondary-market capture (#662)

**Approved recovery validated; experiment still inconclusive (2026-10-08,
UTC-3).** PR #734 merged as `2c1ef8c38989820f5678bd4df193e420d24156ac`.
Following specific owner approvals, migration 74 and captures for 06/10 and
30/09–06/10 landed in production. Read-only recheck: both snapshots complete,
zero drops; the five-session capture contains 59,670 facts and 1,181 DEB codes.
COTAHIST 06/10 was recovered once: 17,453 rows, including 1,533 cash rows.
Do not repeat that recovery or run an annual backfill. Permanent credit capture
was off under the approved rollout scope until the owner set `B3_CREDIT_ENABLED=1` on
2026-10-29 (daily run from 2026-10-30). Since #1116 the capture runs every night with
no flag, and `B3_CREDIT_ENABLED` gates only the implied rate. The ANBIMA rate capture (#1006, #1014)
and the calculated implied rate (#1007, `api.credit_implied_rate`, catalog v79)
build on it and are tracked in the changelog, not here.

The [executable audit and experiment gates](../reference/research/debenture-equity-experiment.md)
now reproduce existing-data coverage and name candidates, including commercial
names: 804 unique CNPJ candidates, two ambiguous, 375 unmatched. Of the unique
candidates, 365 bond codes reach equities with positive cash closes in this
window, representing 82 candidate CNPJs. These are not verified issuance links.
The [read-only runner](../../research_examples/debenture_equity/README.md) never
loads data or certifies strict historical PIT from retrieval dates.

Offline experiment/preparation now implemented; twenty-six documented original-issuer
links are available (ALPA13, ALUP18, ANIM18, ASAI18, BSA318, BRKMA6, CAMLB1, CSED12,
ARML13, CSAN18, CCROA5, CTEE18, CGASA1, ENEV13, DXCO13, EGIE27, BRST15, DESK17, HYPEA8, IOCHA3, IRBR12, ITSA17, JHSF1A, MATD12, JALL13, MILSA0). The runner uses current total-return equity/IBOV exports, trailing
beta, past-liquidity equity selection, chronological purges and dependence checks.
Initial live run: four one-session outcomes, no primary five-session outcomes.
Owner approved all 13 recovery slices for 01/07–29/09. After an initial transport
failure, all 13 are now complete: 770,562 facts, zero drops, valid hashes, audits
`ok` and nine distinct metrics per source group. The execution-time peak credit
allocation increase was 400,982,016 bytes (later 386,850,816), below the 1 GB stop.
All 69 known study sessions are delivered;
no recovery windows remain. Expanded twenty-six-link offline run: 935 overlapping horizon rows from 22 issuers
(355/336/244 at 1/5/20 sessions; ENEV3/BRST3 lack trailing beta history, MATD12/MILSA0 only have excluded intragroup trades), all inconclusive; strict PIT still zero. FCA recorded
listing intervals are enforced and exact-date sector robustness is implemented;
available B3 sector history starts 16/09 and cannot cover training. The three-month pilot
cannot meet fixed training/validation/test floors despite completed recovery;
dated identity changes, longer protocol, sector coverage and power assessment remain.
The documentary candidate target is met, but the primary untouched test still has
18 issuers/15 dates, below its unchanged acceptance floors.

A [versioned prospective design candidate](../../research_examples/debenture_equity/prospective-design.md)
now specifies 90/50/100 reference sessions, cutoff and immutable label/input
requirements, a development-only power grid and the requirement-by-requirement
completion audit. It is unactivated. A local retention helper now verifies hashes, byte budgets and
actual-clock cutoffs without fetching or certifying PIT; collector/evaluator and
power assessment implementation, owner acceptance and future elapsed history remain.
The evaluator foundation now separates frozen features from coherent realized
label vintages, preserving class/ISIN, alpha/beta and prior pilot behavior.
Archive/input integration now reparses raw credit, validates availability and
calendar coverage, and selects complete company FCA filings without resurrecting
removed tickers. Independent completeness/source acceptance, prediction/label
availability and power assessment remain open.
An offline realized-outcome replay now links one on-time label archive to its
frozen input, verifies post-exit collection/publication and checks actual
availability at a fit cutoff. Accepted original-version selection, availability-aware
fitting, frozen predictions and independent source/convention acceptance remain.
Canonical original slots now refuse replacement within an externally pinned
first-input scope and do not search alternative archives. Pre-outcome acceptance
of that pin, prediction-bound inputs, late/missing/revision handling and
availability-aware fitting remain required.
First-test fitting preparation now uses canonical available development labels,
fixed 90/50 calendar cuts, purged train/validation tuning and final-refit lineage.
It is offline preparation, not proof of publication before entry; inventory
acceptance, frozen prediction publication/reuse, power and financial/PIT gates remain.
Local prediction publication/reuse now enforces actual-clock cutoffs, exact
original-fit replay and unchanged initial parameters on later test signals.
It does not activate the design or establish the exchange entry-close; accepted
scope/inventory, power, sector robustness, collector/retention and source/PIT gates remain.
The necessary nested-development date audit now proves V2's horizon-20 ceiling
is only 37 primary / 34 delayed dates, below the unchanged 60-date power floor.
A separate unactivated V3 120/60/100 proposal gives 74 delayed dates in perfect
coverage, not estimated power. V2/defaults and all floors remain intact. Actual
nested losses/calibration, acceptance and prospective observations remain required;
the V3 302-session storage scenario grants no additional production authority.
Canonical-archive nested development loss generation is now implemented with
availability/exit purges, expanding training/rolling validation, frozen feature
binding and sparse OOS loss/parameter lineage. It loads no test labels and makes
no timely-publication or power claim. Fold-rule acceptance, qualifying real
prospective observations, sector/issuer robustness, null/block calibration and
MC uncertainty remain; no test activation or production authority is added.
Conditional crossed-issuer/non-circular calendar-block simulation now preserves
the full OOS session axis and missing activity, reports null/gain-grid rejection
frequencies with MC intervals and counts empty/incomplete draws. It is numerical
preparation, not independent training/activity or hybrid-inference calibration.
No qualifying prospective history or sector/dominance/delay acceptance is supplied,
and all reports retain not-estimable/no-MDE/no-activation/PIT-false status.
The nested development comparison now optionally learns sector controls only
from available purged training labels, excludes missing/unseen sectors, preserves
date floors and reports successful-fold category/attrition counts. Frozen sector
binding and separate controlled/uncontrolled loss scopes are enforced. Actual
coverage, held-out controlled predictions/scoring, dominance/delay/placebos and
independent training/activity calibration still need evidence; primary prediction
publication and production are unchanged.

The approved three-month recovery and its storage checks are complete. The
[execution reset](../reference/research/debenture-equity-experiment.md#execution-reset-reviewed-2026-10-08-utc-3)
puts one complete collector/archive/replay rehearsal and a concrete one-session
approval package first (2–4 hours estimated active effort, checkpoint at 2 hours).
Ingestion is mandatory: an approved canary must persist raw captures, validated
facts and one audit per capture through the existing ingestor. Then deliver
specifically approved recurring daily/watchdog ingestion, verifying the first
three scheduled cash sessions, cutoff archives and cumulative cost. Permanent
capture stays off until that approval; ingestion need not wait for model/power
acceptance. Reuse existing equity/FCA/benchmark/sector ingestion.
The [credit ingestion canary package](../../research_examples/debenture_equity/ingestion-canary.md)
is implemented locally with a hash-pinned 08/10 single-session request, expiry
09/10 at 10:00 UTC-3, explicit size/storage thresholds, private retained response
and exact persisted fact/audit verification. Owner then authorized an immediate
07/10 retrospective operational attempt: on 08/10 at 18:44 UTC-3 the 32,893,413-byte
export exceeded the approved 30 MB gate; one error audit recorded zero facts,
no capture landed and credit allocation was unchanged. The superseded 09/10
heartbeat is paused; no retry/activation followed. See the canary runbook for evidence.
The local source-backed FCA adapter and seven-component collector are implemented:
current retained ZIP evidence covers 26 reviewed CNPJs and 32 equity/unit rows.
The bounded SELECT ran, but returned zero qualifying credit captures; no real
seven-component archive exists. Links reviewed through 06/10 require dated
review for 08/10 eligibility. Historical PIT and independent completeness remain open. Keep credit-ingestion acceptance separate from
full research snapshot/PIT acceptance. Specific canary approval remains required.
Then: accepted prospective development contract
with dated identity/source/convention and storage/retention gates; real development
calibration; frozen untouched-test evaluation. No further statistical helpers or
cohort expansion precede the collection seam. Protocols/floors and production
authority remain unchanged; elapsed history cannot be accelerated by local code.
REUNE traded
rates/access and benchmark conventions (#661) remain separate dependencies under
ADR 0004. ANBIMA's public pages publish indicative, not traded, rates for the last
5 sessions only. A forward capture exists for debentures (#1006) and CRI/CRA (#1014).
GitHub marked the weekly all-pages workflow disabled on 2026-10-30. The daily
workflow now defines a private prices-only capture (#1316). Neither #662 nor
#628 is closed by this pilot recovery.

Historical [local capture/storage measurements](../reference/research/debenture-secondary-market-validation.md)
and [schema-lock recovery](../reference/research/ingest-recovery-2026-10-07.md)
remain timestamped evidence of their earlier state. The production approvals and
recoveries above supersede their then-pending rollout status.

The separately approved 40 MB 07/10 operational canary succeeded on 08/10 at
18:49:55 UTC-3: 13,806 facts / 1,534 nine-metric groups, zero drops/missing dates,
raw hash and exact persisted facts reconciled, one successful audit, exit 0 and
valid completion receipt. Credit allocation grew 14,270,464 bytes; elapsed time
141.195 seconds. Evidence and limitations are in the debenture ingestion-canary
runbook. The earlier failed audit remains visible. No schema, permanent activation,
new dataset or PIT certification; the next-day heartbeat stays paused. Recurring
weekly-window cost and the first three scheduled cash sessions remain unverified.

The [recurring activation package](../../research_examples/debenture_equity/recurring-ingestion-approval.md) revalidates the existing 30/09–06/10 production window (59,670 facts, 82.13 MB raw, 73.103 seconds) instead of repeating it. Local repeat allocation was 38.53 MB, not a production measurement. The owner approved recurring daily/watchdog activation. The environment wiring is in PR #769; enabling the repository variable follows its green merge. First-three-session acceptance remains pending.

Assessment 2026-10-13 (item 24): the B3 OTC backfill has no workflow input (CLI only) and no dashboard page reads `fact_credit_market`. The input is `daily_ingest` `mode=b3-credit` since #882; it refuses a window over 7 days, so each dispatch is one owner-approved slice.

## 19. COTAHIST preserved fields and code reference (#720)

Implemented on `codex/cotahist-complete-serving`, catalog v70: market 021 is block trading;
sourced supplemental interpretations accompany dated labels. The existing SQL
routes expose preserved market/board/term identity and contract fields; HTTP
history accepts additional raw fields explicitly. The catalog publishes dated
CODBDI/TPMERC/INDOPC references without inventing unknown descriptions.
Production analytical apply, MCP redeployment and live acceptance remain pending.
No new collection or source-vintage archive is part of this change.
[Audit and field map](../reference/research/cotahist-storage-serving-map.md).

## 20. Diagnosis coverage: three gaps to close (#765), proposal for the owner

**Status: proposal, not built. Needs the owner's approval before any work.** From the trace audit of the
2026-10-08 real report (`docs/reference/research/report-v2-trace-audit.md`). Shares are of that portfolio's value.
Ranked by share of the portfolio against the work to close it.

| #   | Gap                                        | Share  | Smallest change that closes it                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Work                    |
| --- | ------------------------------------------ | ------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------- |
| 1   | 2 funds ambiguous: "a cota não desempatou" | 19,55% | **Built in #783 (catalog v72), approved 2026-10-09.** Measured before building, the proposed fix (the last quota on or before the date) would have resolved neither line. One line abbreviated the fund type, so the real fund was no candidate (12,7%): a name hint now adds it, behind the candidates that scored on their own, ambiguous unless its quota matches. The other (6,0%) had five FIAGRO candidates, which file no daily quota: on a month-end date their `cvm_fiagro_mensal` quota is compared. Verify on the live database after `daily_ingest` `mode=analytics-only` by resolving the two lines again. | Done in #783            |
| 2   | 2 Tesouro titles without a return          | 9,07%  | **Measured 2026-10-09 (#802): would move this portfolio by 0 of the 9,07%.** The Treasury's public price file (ODbL, daily) has a `PU Base` for the NTN-B on every month-end of the window, but that title pays coupons, which the file does not carry; the LTN is not in the file. A build helps the coupon-free Direto titles, not this report. Needs the owner on three points (licence, a posted quote as a mark, coupon titles): `docs/reference/research/tesouro-direto-price-source.md`.                                                                                                                         | Measured, not built     |
| 3   | 2 debentures without a return              | 8,03%  | SILO already captures B3 OTC debenture prices (`b3_credit_observations`, migration 74). Grant a serving function and read it as the debenture's price series.                                                                                                                                                                                                                                                                                                                                                                                                                                                           | Rule over existing data |

Not in the top three: 6 CRA and CRI without a return (21,52%), handled by #766 (the securitizer's curve in
`cvm_securit_serie`, `api.portfolio_credit_returns`, catalog v71, engine schema 2.1: the owner accepted the guards on
2026-10-08, and they evaluate 1 of the 6, `docs/reference/research/portfolio-return-coverage.md` section 8), and 1 CDB
unidentified (15,45%; no public bank-issuance registry is ingested; since #766 its contracted return, from the rate the
statement prints, is in the annex, apart from the measured coverage). Item 3 uses B3's own OTC prices, not #766's method B (the median fund mark,
which evaluates 0 of the 2 debentures). Two suspected join gaps to check before any build: 2 multimercado funds with
no CDA for 2026-04 (6,99%) and the same 2 with 9 and 10 of 13 month-end quotas missing.

Assessment 2026-10-13 (item 24): Tesouro Direto is the first federal candidate there too.

## 21. Debenture observation serving (#789)

Owner approved the observation-only plan. SQL read function and local rollback
behavior tests implement capture selection before code filters, audit-aware
cutoff, full settlement/classification grain and refusal above 1000 groups.
Catalog/OpenAPI/HTTP/SDK/tool contracts are implemented and verified locally;
CI and production rollout acceptance remain pending. #774 returns
remain separate. Recurring capture remains disabled after its storage stop.

## 22. ~~RJ discovery from DJEN needs the `DJEN_RELAY_TOKEN` secret (#846)~~ (done)

Done 2026-10-13: the owner set `DJEN_RELAY_TOKEN` in Supabase and GitHub. DJEN is read daily
through the Edge Function `djen-relay` in `sa-east-1`; September 2026 was backfilled (27
courts, all `ok`). Coverage is in `public.rj_coverage` and the epic status comment (#841).
`BR_PROXY_URL` stays as an optional fallback.

Assessment 2026-10-13 (item 24): `rj_case` and `rj_document` are not served. The watchdog healed RJ on its own flag from #870 until #877; since 2026-10-18 the RJ collector is dispatch-only and the watchdog no longer heals it. Update 2026-12-10 (#1382): `rj_collect.yml` runs daily again at 08:07 UTC-3 (11:07 UTC), so `scripts/check_staleness.py` reports RJ as a side source (`heal_rj`), outside the daily exit code; the watchdog has no RJ recovery step. Update 2026-12-12 (#1397): when `heal_rj` is true the watchdog runs `rj_collect.yml`'s steps in its own last job, `rj`, inside the same run.

## 24. Assessment 2026-10-13: proposed tickets (#862)

**Status: proposals. None of this is approved work.** The assessment traced all 75
ingested datasets from source to `api` and dashboard, measured the daily workflow,
and compared both with similar public-data projects (PUDL, Base dos Dados, dbt,
OpenBB, Singer). The narrative is the private
[assessment page](https://claude.ai/artifact/P2p43ugfcfrQoSzqkHMVMY); the owner can share it. The row-level lineage is in
[`DATA_INVENTORY.md`](../reference/DATA_INVENTORY.md) §1 and §3. Each line below is
filed as a GitHub issue under the map #865 (children #866 to #893); the owner
marks the ones an agent may take (`ready-for-agent`). Lines marked **owner** need
a decision first.

**Data-loss risks (urgent)**

- **The CVM probe gates the whole daily run.** Fixed on branch
  `orchestrator/866-cvm-probe-scope` (#866, owner's design of 2026-10-13): the
  probe records `cvm_ok`, "Run daily update" and watchdog recovery run under
  `!cancelled()` with `CVM_REACHABLE`, `run_daily` skips only the CVM entities
  (one `skipped` row each, doc_type `daily_scope`), and a last step keeps the run
  red. Gate files: the owner merges.
- **The 2027 partition rollover.** Shipped (#867): migration 76 creates the
  `_2027` partitions and re-bounds `_future` from 2028; `health.yml` check 4d fails
  while any `_future` partition holds rows. It goes live on the next daily apply
  ([`DATABASE_MAINTENANCE.md`](../reference/DATABASE_MAINTENANCE.md) §6). Live read
  2026-10-13: 0 rows in all three `_future` partitions.

**Workflow: small changes**

- ~~Run B3 events, market data and FNET as three parallel jobs; let `fnet-diff`
  wait for FNET only. Worst case about 165 to 75 min (inferred).~~ Done on branch
  `orchestrator/868-post-hook-jobs` (#868): jobs `b3-events`, `market-data`,
  `fnet-register` (`fnet-diff` needs it alone), all after `ingest`.
- ~~Move the Apify ETF scrape (1,145 s measured) after the deploy hook.~~ Done
  (#868): job `etf-market` (`run_etf_market`); the watchdog re-runs it.
- ~~Fix the apt cache key (it hashes `requirements.txt`); drop the dead
  `CVM_FI_CONCURRENCY` from the daily env; align `CVM_DAILY_CONCURRENCY=8` with
  pool 4.~~ Done (#869): the variable is gone; 8 on a pool of 4 is measured and
  pinned (#959); the apt cache step is removed, since the runner image ships
  `psql` and the schema action never runs apt, so the cache never saved.
- ANALYZE only the tables a run changed; fix the "of 20" message (27 tables).
  Shipped (#869): tables with `n_mod_since_analyze > 0`, one psql session.
- Run DB Health and the watchdog on `workflow_run` of the daily run, not fixed
  clocks. Fixed on branch `orchestrator/870-health-on-workflow-run` (#870): both
  run when "Daily CVM Ingest" completes, with fallback crons at 07:30 and 07:40
  UTC-3 (10:30 and 10:40 UTC). Gate files: the owner merges.
- Print per-file timings in `scripts/apply_analytical.sh`.
- Let the watchdog heal FNET, FNET diffs and RJ. Fixed on the same branch
  (#870): `scripts/check_staleness.py` writes `heal_fnet`, `heal_fnet_diff` and
  `heal_rj`, each re-running only its source; FNET and RJ errors no longer
  re-run `run_daily`, which could not heal them.

**Workflow: structural (owner; an ADR first)**

- A migration ledger (`schema_migrations`) instead of replaying `schema.sql` and
  75 migrations every run (up to 14 m 25 s measured; 5 dated failures before
  ingest).
  ADR 0006 is written and Proposed (#872); the owner accepts it before any change.
- `REFRESH MATERIALIZED VIEW CONCURRENTLY` plus a hash ledger of analytical files,
  instead of DROP … CASCADE of all 36 files (about 28 min stated). This changes
  the recorded rule "the re-create is the refresh" (`DATABASE_MAINTENANCE.md` §7).
  ADR 0005 is written and Proposed (#873); the owner accepts it before any change.
- Conditional download: CVM `Last-Modified`, `actions/cache` for
  `CVM_CACHE_DIR`, CDA months M..M+5 re-read only when a file changed.
- `COPY` into a staging table, then one `INSERT … ON CONFLICT … WHERE IS DISTINCT
FROM`, instead of `execute_values`.
- ~~One HTTP session per run, one shared retry helper (11 fetchers copy the loop),
  one CNPJ helper (8 copies).~~ Done (#876): `src/fetchers/http.py` holds the retry
  policy and a CVM download keeps one session across its attempts (a session per
  download, not per run); `src/cnpj.py` is the CNPJ helper. Still copied: the
  check-digit math (`validation.py`, `statement_ocr.py`) and the row hash
  (`mapping.py`, `ingest_fii.py`).

**Data gaps**

- ~~Decide, per table read by nothing, to serve it, show it or stop ingesting it:
  `cvm_registro_fundo/_classe/_subclasse`, `cvm_fidc_garantia`,
  `cvm_fii_periodic`, `cvm_securit_mensal`, `rj_case`, `rj_document`. **owner**.~~
  Done 2026-10-18 (#877): the owner chose to stop ingesting all eight; the slices
  are off, tables and rows kept (`docs/reference/DATA_INVENTORY.md` section 3).
- Serve the dashboard-only tables, or record why not: ~~`cvm_fi_perfil`~~ (served
  by `api.fund_investors`, catalog v92, #1090),
  `cvm_securit_fluxo`, `cvm_securit_dfin`, `mkt_series`,
  `b3_investor_participation_monthly`.
- ~~Add `assert_map_matches` to the ingests without it: CDA blocks 1/2/4/6,
  `cad_fi`, FIDC tranche and tranche flows, FIP, FII `anual` and `dfin`, all CIA,
  the ETF registry.~~ Done (#879).
- ~~Give `cvm_etf_registry`, `cia_company`, `anbima_class_monthly` and
  `b3_credit_capture` a named `uq_` constraint (rule 5).~~ Done (#880): migration
  77 adds the first three; `b3_credit_capture` keeps its run UUID as the natural
  key, recorded in the migration header.
- Add raw-file fixtures for the CVM, CIA, BACEN, IBGE, ANBIMA, COTAHIST and B3
  events tests, which use inline rows only.
- ~~A workflow input for the B3 OTC backfill (CLI only today); a backfill path for
  `b3_corporate_event`.~~ Done (#882): `daily_ingest` modes `b3-credit` (one
  slice of 7 days at most) and `b3-corporate-events-full`.

**Dashboard**

- A listed-companies page: statements, events, RJ filings (item 3).
- ~~A filings page: the FNET register, late and silent filers, restatement diffs.~~
  Done on branch `orchestrator/884-filings-page` (#884): `/filings`.
- ~~A federal macro section: the IPCA item tree and its history, IPCA-15, the EX2
  and MA cores, GDP, the Focus monthly and Selic paths.~~ Done (#885) on
  `/macro`; the Selic path is the Anuais year-end path, because the per-meeting
  endpoint stores one meeting per survey date (its horizon key is NULL).
  #945 keys new Selic rows on the meeting (`Reuniao`); the history refill and
  the NULL-row cleanup wait for the owner, then the per-meeting path can be drawn.
- An instrument explorer (quotes, index history, corporate actions); lending
  trades on `/short`.
- ~~Text fixes: `flows.md` ANBIMA claim, `macro.md` "25-code" (26) (done, #885), README "fifteen
  pages" and `npm install`, `vercel_should_build.sh` "~90 queries" (144), the
  `/ops` entity list without fnet, ibge, market, etf_market and rj.~~ Done on
  branch `orchestrator/887-dashboard-text-fixes` (#887).

**Federal sources (owner; each is its own decision)**

- Tesouro Direto prices and rates, daily CSV (item 20, gap 2; three decisions in
  `research/tesouro-direto-price-source.md`).
- Federal public debt: stock, issues and redemptions, monthly.
- SICONFI (RREO, RGF, DCA): JSON API, no key.
- BCB Olinda: IF.data built (#1456, migration 108) and served by api.bank_financials (#1459, live after the analytics apply; history backfill pending); bank balance sheets (Cosif), SCR.data.
- Receita Federal CNPJ register, monthly, about 1.2 GB packed (item 10).
- SUSEP SES and BNDES financial indicators.

**Architecture**

- A test that pins the endpoint list in `docs/reference/API.md` to the catalog
  (87 SQL functions, 81 MCP tools, 68 SDK calls, 46 named in API.md).
- ~~Route the 9 scripts that open their own DB connection through `pg_client`.~~
  Done (#890): `pg_client.connect` and `connect_async` (only `apply_schema.py`'s asyncpg
  fallback stays raw); `apply_schema.py` has a test. #947 moved the last two asyncpg
  scripts to `pg_client.connect` and removed `connect_async`.
- Done (#891): the map in `.claude/hooks/pre-push-docs.sh` covers `src/portfolio/`
  and `deploy/cloudflare/`, and a migration that adds a table holds the push until
  `DATA_FLOW.md` is edited.
- A rate limit on the Cloudflare upload Worker (the `ratelimits` binding); it
  calls a paid LLM behind one shared token. **owner**.
- ~~Stale code comments: `03_fact_bacen_monthly.sql` ("nothing in `api` reads a
  bacen table"), `daily_ingest.yml:70-72` (`CVM_FI_CONCURRENCY`).~~ Done (#893,
  and #927 for `daily_ingest.yml`).

## 25. RJ document coverage by court (#841)

**Measurement resumed.** The [11 Dec decision](https://github.com/PedroDnT/SILO-BZ/issues/841#issuecomment-7627723311)
covers a read-only check by court. The [24 Dec measurement](https://github.com/PedroDnT/SILO-BZ/issues/841#issuecomment-8052041787)
found 582 of 3,158 discovered cases with an administrator link (18.4%).
This cohort differs from the September cohort below. Broader collection remains
on hold. See [§29](#29-coverage-and-data-integrity) for the decision still open.

October baseline: the AJ-site collector (75 domains), DJEN discovery through `djen-relay`, the
resolver, and the coverage view `public.rj_coverage`. On 2026-10-13, **425 of the 2,220
September 2026 DJEN cases (19.1%)** had a document link from an AJ site; #846 asks for
about 40%. Only 426 of the 2,220 cases name an inventoried AJ, so even a perfect resolver
reaches about 31%. Numbers per court are in the epic status comment (#841).

Open, if the owner picks this up again:

- **RJ-5 (#847), decided 2026-10-14 and closed:** no paid feed, annex documents out of
  scope, DataJud not used while SILO's non-commercial use is not settled. Reopen #847 if
  one of these changes.
- **State lists (#846), measured 2026-10-13:** the TJPR CONSEPRE search answers 405 to its own
  page; TJMT RecuperaJud was in maintenance and its robots.txt disallows the page; TJRJ's
  server sends no intermediate certificate, so TLS fails from a runner too (about 2 points at
  most, 64 cases); JUCEMG lists 840 RJ companies with no process number.
- **More AJ adapters (#845):** the JS sites and the sites marked "not read" in
  `src/fetchers/rj/sites.py`.
- **Owner, Supabase dashboard:** delete the spike Edge Functions `djen-reach-probe` and
  `djen-sample-probe` (#843); the MCP has no delete tool.

## 26. Point-in-time record of CVM source files: off until the owner creates the bucket (#982)

Most CVM tables are upserted in place, so a correction replaces the old value and
`fetched_at` (first insert only) cannot say when it appeared. Since #982 the daily
ingest job can keep each CVM file it downloaded in R2, under
`raw/cvm/<url path>/<sha256>`, one object per distinct content
(`scripts/archive_raw_sources.py`). It records from the day it is enabled; the past
cannot be rebuilt. **Owner, to enable:**

1. Create a private R2 bucket (for example `silo-raw-sources`) and an R2 API token
   with object read and write on that bucket only.
2. Add the repository secrets `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` and
   `R2_ENDPOINT` (`https://<account_id>.r2.cloudflarestorage.com`), and the
   variables `R2_BUCKET` and `RAW_ARCHIVE_ENABLED=1`.

Once enabled, a failed upload turns the daily run red as its last step. Size is not
measured yet; the current-month FI daily file changes every day, so expect tens to
hundreds of MB a day.

## 27. API v2 rollout and agent activation (#1061, #1065, #1079)

Rollout and acceptance (Brasília):

- **P0 #1021 closed:** eight consecutive DB Health runs passed across 3–6 November,
  including scheduled run [42203607038](https://github.com/PedroDnT/SILO-BZ/actions/runs/42203607038).
- **P0 #1042 closed:** bounded production calls confirm company lookup and its
  truncation flag, holding-fund names and position kinds, quarterly financial
  filtering, and the catalog's DOC short-vertex warning. Fixes are merged in #1043/#1044.
- **V2 rollout #1061 closed:** the owner confirmed the Pro grant, production REST
  and MCP v2 deployments, and live tier and tool discovery checks on 2026-11-11.
  The [December 1 MCP v2 evaluation](../reference/research/agent-evaluation-v2-gpt-6.1-terra-results.md)
  merged in #1276 and scored 6/12, up from 3/12 on the previous v2 run and 2/12 on
  v1. The cost ledger retains the prior US$1.56 reserve until billing is reconciled.
- **Agent activation #1079 remains gated:** the owner recorded a successful
  Sentinel provider run and queue-only Builder run
  [46645383339](https://github.com/PedroDnT/SILO-BZ/actions/runs/46645383339).
  Wait for an eligible dataset/API issue, then review one bounded Builder trial
  before the owner enables the weekly schedule. Keep the legacy Builder paused.
- **V1 retirement (#1065).** [#1499](https://github.com/PedroDnT/SILO-BZ/pull/1499)
  restricted anonymous database access. Diagnosis moved to authenticated v2
  in #1530. SDK routing and seven user-only POSTs followed in #1529 and #1535.
  The 28 December check still found the legacy MCP active and all seven paths
  returning 404. Keep [#1052](https://github.com/PedroDnT/SILO-BZ/issues/1052)
  open for the [deployment, consumer and retirement checks](../reference/V2_CUTOVER.md).
- **Sentinel public mode.** [The v2 reader](https://github.com/PedroDnT/SILO-BZ/pull/1503)
  merged on 25 December. Before the revoke, the reader returned all 39 distinct
  freshness keys and matched them to the anonymous v2 catalog.
  After the revoke, check the public probes in [DB Health](../../.github/workflows/health.yml)
  and repeat the full read from the merged revision. Confirm the routine used
  that prompt revision and reached check C. An early exit leaves C unchecked.
  Neither a one-row probe nor key parity proves upstream completeness.

## 28. Debenture indexer from the escritura (#1228)

Status: code shipped; the first run is the owner's (unparked 2026-12-02). The
FRE text often states a rate with no index (ELET16: "Remuneração: 6,8770% a.a.",
an IPCA bond); the escritura names it. `src/pipeline/escritura_debt_terms_pipeline.py`
reads the `cia_event` escrituras (4,004 filings, 507 companies), their PDF text
layer only, with the #1212 gates, into `cia_escritura_debt_terms_extracted`
(migration 91), keyed on the IPE protocol. Next: the owner dispatches
`fre_debt_terms.yml` with `source=escritura`, `protocolo=1283787,1291974`
(ELET16's RAD `numProtocolo` values; the full `cia_event.protocolo` also matches;
a filter that selects nothing ends `error`), `dry_run=true`, then a `limit` run; the share of scans (`no_text`)
and the cost per filing are measured then.

## 29. Coverage and data integrity

**28 December 2026 · Brasília · local scope approved.** See [the existing plan](../../plan.md)
for acceptance and rollback. Keep expansion frozen. GitHub owns assignments and labels.

| Order | Evidence still needed |
| --- | --- |
| Recovery | #1532 and #1533 cover the current scheduled failures. Retain missing documents while reconciling the three 2026 member slices. Require successful scheduled daily and health runs. #1540 closed #1536 and delivered the diagnostic. #1544 closed the incident routing follow-up #1543. Both reports remain open. |
| 1 · Chronology | [#1541](https://github.com/PedroDnT/SILO-BZ/issues/1541) is implemented on its branch under the [approved contract](DOCUMENTS.md#5-how-versions-are-paired). The original 99 synthetic checks now pass, including same-day inversion, stale reads and cutoff cases. Retain every filing edition and one current comparison per filing. Review legacy impact before release. Keep item 2f on hold. |
| 2 · Identity | Keep the 17 nonunique occurrences and 9 filing-version collisions visible. The local FRE reader retains tied IDs without choosing between same-day editions. Resolve identities only from native evidence. #1515 still loses letters. #1486 has replay evidence. #1510 has a parser fix and outstanding stored-text reconciliation. Preserve all versions and require source key evidence before any repair. |
| 3 · Tests | Local regressions exercise provenance, period, unit, role and abstention cases. Verify source coverage independently. #1511 has positive monthly witnesses. #1512 now needs separate scope for the opinion member. #1482 closed with residual coverage caveats. |
| Hold | Keep #1527, all #1513 pilots, new collection and monitoring on hold. #1052 owns rollout. #1489 covers documentation only. #841 covers court links and #1537 covers role evidence. Keep automatic attribution, the blind pilot and §30 deferred. #1480 stays parked. |

<details>
<summary>25 December baseline, including earlier package numbers and closed alerts</summary>

**25 December 2026 · Brasília.** [Acceptance criteria and measured baseline](../../plan.md).
The five implementation issues under #1413 are closed. Prioritize recovery,
coverage and version integrity before new features. GitHub carries current
assignments and status. Package numbers refer to the plan.

| Priority | Work and next decision |
| --- | --- |
| P0 | #1404 · Verify failing health checks against receipts and the next scheduled run. Separate source outages from adapter failures. Three dead RJ sites suspended by the owner on 25 Dec; a green scheduled check is still to confirm. |
| P1 | #1435 · Reconcile failed daily slices and later recoveries. #1488 is the separate P2 archive retry proposal. Any retry must account for the affected session. |
| P1 | Packages 0 and 3 · Reconcile expected and observed slices and estimate historical load cost in parallel. For #841 verify collection health and document coverage by court before expanding. Track case-to-company evidence separately under [#1537](https://github.com/PedroDnT/SILO-BZ/issues/1537). The blind pilot awaits an authorized snapshot, dated filings, registry history and independent labels. Automatic attribution remains on hold. |
| P1 | Package 1 · #1486 blocks governance replay. Reconcile the three affected members by year and filing. Verify the seven tables in 112 separately. |
| P1 | [#1387](https://github.com/PedroDnT/SILO-BZ/issues/1387#issuecomment-8052042725) · Reconcile the remaining mismatch (276 of 277 covered on 23 Dec). [#1482](https://github.com/PedroDnT/SILO-BZ/issues/1482#issuecomment-8052043719) · Verify the full priced universe after #1483. The 24 Dec capture used the previous parser and omitted one of the four incident codes. Both code fixes have merged. |
| P1 | #1065 closed with #1499. Verify the scheduled application and consumer access under #1052 (§27). Privilege changes and deployment remain owner actions. |
| P2 | Packages 2 and 4 · #1472 and #1473 shipped in #1487 and #1500. Verify migrations 113–114 and the filing index before using relationships. |
| P2 | Package 5 · Verify serving and point-in-time behavior. Keep #1052 open for rollout evidence. [#1489](https://github.com/PedroDnT/SILO-BZ/issues/1489#issuecomment-8076194937) covers only the [service map](../reference/DATA_INVENTORY.md#5-which-code-calls-which-service) and [gaps](../reference/DATABASE_MAINTENANCE.md#service-map-gaps-checked-2026-12-25). Expansion remains on hold. |
| P2 | #1371 · The owner promoted Lei 15.588/2026 on 25 Dec: its 5% IR is in the tax rules from 2027-01-01. The FII and Fiagro charge of art. 36 has no issue yet. |
| P3 | #1480 stays parked. |

</details>

Release a dataset for historical research only when period coverage, known gaps,
available versions and cutoff tests are documented. A production replay or
deployment is a separate decision.

## 30. Covenant levels from the trustee annual reports (proposal, 2026-12-27)

Status: **proposal, not started.** No code, no table and no issue exist. It waits
for the owner and does not change the priorities of item 29 (expansion is on hold).

`cia_event` holds the link of each annual report of a debenture trustee, and
nothing reads the content. 1,245 reports of 369 companies were delivered in 2026,
and 9,875 since 2018 (counted 2026-12-27). Many print the covenant limit, the
measured level of each quarter, the rating and the asset code. We found no table here
with the measured covenant level of a debenture.

A rule-based reader exists in the companion research repository, with no model
call. On 24 reports that its author did not see, 178 of 178 facts were right and
178 of 211 were found. 163 of the 178 come from one trustee; for the others it
found 15 of 46. No person has checked the answer key.

The [plan](https://github.com/PedroDnT/Neuro-Symbolic-World-Model-for-Brazilian-Market/blob/main/docs/SILO_TRUSTEE_REPORTS.md)
has 5 steps, each with a stop test (PR 40 and 41 of that repository).
The first 2 need no new code here:

1. **Failed 2026-12-27.** `fre_debt_terms.yml` run 52113383984, the `dry_run` of
   item 28: both filings got an HTML page in place of the PDF (HTTP 200), on each
   of 2 attempts. Nothing was read or stored. The plan stops here: do not work
   around the refusal. Item 28 uses the same downloader, so it is blocked too.
2. **Passed 2026-12-27.** On `pypdf` text, which this repository uses, the reader
   gives the same rows once the extra spaces and empty lines are removed. As
   extracted, it finds 15 of 211 facts and none is wrong.

Owner decisions before a table is built: whether to store rating grades (the terms
of the agencies are not all read), and whether to test the covenant levels in the
research model first.

### LangExtract test for trustee reports (proposal, parked)

* Hypothesis: LangExtract finds facts that our readers miss, mainly for trustees other than Pentágono.
* Key assumption: those facts are in the text that `pypdf` extracts.
* Smallest test: run it on reports from other trustees and compare with an answer key. The 6 in the current test set are too few for a decision.
* Reject if: fewer than 95% of its facts are right, or it finds no more than our readers.
* Cost: paid model calls. Above US$ 5 needs the owner's approval.

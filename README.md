[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/PedroDnT/SILO-BZ)

# SILO: Brazilian public financial data, ingested daily and served to people and AI agents

SILO is a production system. A GitHub Actions cron pulls the day's filings from **CVM**, **BACEN**, **IBGE**, **ANBIMA** and **B3** (including Fundos.NET), plus court notices on judicial recoveries, validates them, upserts them into one Supabase Postgres warehouse, rebuilds the analytical layer and republishes the public dashboard. It keeps a verifiable record of **funds**, **listed companies** and **markets**, for researchers, AI agents and anyone checking a claim against what was actually filed.

It is built for financial accountability, not for choosing investments: there is no advice, rating or recommendation anywhere in it. A failed fetch raises, a field the source did not publish stays blank, and an unknown identifier returns nothing rather than a plausible number.

| Start here  | Link                                                                                                                                  |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| Dashboard   | [silo-bz-deloslabs.vercel.app](https://silo-bz-deloslabs.vercel.app/) (rebuilt every Monday after the ingest; the page header says when) |
| Read API    | `https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-api/v2/` (the v2 gateway; anonymous calls need no key)                  |
| Caller docs | [Mintlify](https://octo-98895abd.mintlify.site/) — REST/MCP guides and interactive operations, built from `docs.json` and `api-docs/` |
| For agents  | [`skill.md`](skill.md), [`llms.txt`](llms.txt)                                                                                        |

## Find the right guide

| Task | Guide |
| --- | --- |
| Trace a field to its source and understand the data model | [Data inventory](docs/reference/DATA_INVENTORY.md) · [Data modeling](docs/reference/DATA_MODELING.md) |
| Reconstruct an FIDC review using only filings available at the decision date | [Aging, subordination and filing versions](docs/reference/research/FIDC_RESEARCH.md) |
| Reproduce a research example or check its limitations | [Research guide](docs/reference/research/README.md) |
| Operate or change the system | [Architecture](docs/architecture/SYSTEM.md) · [Documentation index](docs/README.md) · [Open items](docs/planning/OPEN_ITEMS.md) |

## The five rules

Every change is held to these (`AGENTS.md`) by the offline test suite.

1. **Never fabricate.** No fallback values, no fills, no inferred joins.
2. **Never swallow a failure.** It raises, or it is written to `cvm_ingest_log`.
3. **Provenance from source keys.** Every row keeps its natural key and its original CSV row (`raw`); every ingest writes exactly one audit row.
4. **Validate before upsert.** Invalid rows are dropped and counted, never coerced.
5. **Idempotent by construction.** Named UNIQUE keys and `ON CONFLICT ... DO UPDATE`; a re-run is always safe.

## What it covers

| Population                        | Source             | Data                                                                                                                           | Frequency                                                                     |
| --------------------------------- | ------------------ | ------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------- |
| Funds: FI                         | CVM                | daily NAV and flows, holdings (equities by B3 ticker, fund quotas, debentures), investor profile, balance sheet                | daily / monthly                                                               |
| Funds: FIDC                       | CVM                | NAV, delinquency, tranches, aging, originators, debtors, sector, guarantees                                                    | monthly                                                                       |
| Funds: FII, FIP, FIAGRO           | CVM                | NAV, yield, distributions, property detail (every FII filed version kept)                                                      | monthly / yearly                                                              |
| Securitisation (CRA, CRI, OTS)    | CVM                | emissions, per-series status and rating, cash-flow waterfall                                                                   | monthly / yearly                                                              |
| Listed companies                  | CVM                | registry, ITR/DFP accounts, IPE events (Fatos Relevantes), FCA tickers, share counts, free float and debt issues (ITR/DFP, FRE), insider positions and trades (VLMO), shareholders, pay per body, related-party transactions, directors, committees, management ties, stakes in other companies, share classes and foreign issues, auditors, signatories and the filing index (FRE), auditor's report and statements text (ITR/DFP parecer) | per filing                                                                    |
| Market tape                       | B3                 | COTAHIST quotes, corporate events, fixed income ETF prints (`api.trade_consolidated_history`), daily levels of twelve indices (IBOV from 1968, `api.index_history`) | daily                                                                         |
| Securities lending and flows      | B3 BDI             | short balance, borrow rates, trade tape, investor-type flow, index float, instrument registry                                  | daily, **not backfillable** (about 21 business days of retention, no archive) |
| Rate curves                       | B3                 | DI1, DOL and WDO futures and the PRE, DOC and DPL reference curves                                                             | daily                                                                         |
| Macro                             | BACEN, IBGE        | SGS series (SELIC, CDI, IPCA, IGP-M), PTAX, Focus; IPCA item tree (SIDRA)                                                      | daily / monthly                                                               |
| Sovereign bonds (Tesouro Direto)  | Tesouro Nacional   | the Treasury's posted daily buy and sell rates and prices per title, from 2004-12-31 (`tesouro_direto_daily`, ODbL licence; `api.treasury_direct`, `/v2/curves?kind=treasury`) | daily                                                                         |
| Global backdrop                   | Treasury, EIA, OFR | UST par curve, Brent, OFR Financial Stress Index (dashboard only, not served by the API)                                       | daily                                                                         |
| Fund documents                    | B3 FNET            | document register (metadata only), including FIDC restatements                                                                 | daily                                                                         |
| Recuperação judicial documents    | CVM IPE, AJ sites, DJEN | links (never files) to RJ case documents: listed companies' IPE filings (`api.rj_listed_documents`), the case pages of administrador judicial websites, and the RJ cases and acts DJEN publishes (read through a São Paulo Edge Function; needs `DJEN_RELAY_TOKEN`) (`rj_case`, `rj_document`, not served yet) | per filing / daily                                                            |
| Debentures (private credit)       | CVM, ANBIMA        | public offerings (Res. 160 from 2023, registered ICVM 400); ANBIMA terms, agenda and 5-session indicative rates for debentures, CRI and CRA, and a calculated yield for each B3 DEB trade PU (`b3_credit_implied_rate`, served by `api.credit_implied_rate`) | backfill / manual                                                             |
| Class benchmarks and ETF snapshot | ANBIMA, Apify      | monthly class figures; scraped ETF NAV and price (gated on `APIFY_TOKEN`)                                                      | monthly / daily                                                               |

Where each dataset lands, at what grain and what is ingested but not yet served: [api-docs/data-inventory.mdx](api-docs/data-inventory.mdx) and [docs/reference/DATA_INVENTORY.md](docs/reference/DATA_INVENTORY.md). The schema is `src/store/schema.sql` plus the append-only `src/store/migrations/`.

## How it works

Fetch (`src/fetchers/`, HTTP only), parse (`src/parsers/`, validated rows), store (`src/store/pg_client.py`, upsert on the natural key), orchestrated by `src/pipeline/`. Everything runs in GitHub Actions against Supabase; there is no server to keep up. Times are UTC-3, with UTC in parentheses.

- **03:00 UTC-3 (06:00 UTC), `daily_ingest.yml`:** schema and migrations, `run_daily`, `ANALYZE`, analytical rebuild, dashboard deploy hook, then independent jobs for market data, the ETF snapshot, the FNET register and the private five-session indicative price archive. If a source fails the run goes red, but the last three steps still run; only a failed schema apply or analytical apply holds them back. A failed CVM probe skips only the CVM sources, and the run still goes red (#866).
- **When the daily run completes, `health.yml` and `watchdog.yml`** (fallback crons 07:30 and 07:40 UTC-3, 10:30 and 10:40 UTC): health reads the audit log and the tables and fails loudly when they disagree; the watchdog re-runs stale slices, and FNET, FNET diffs and RJ each on its own flag (RJ by running `rj_collect.yml`'s steps as its own last job).
- **05:00 UTC-3 (08:00 UTC), `publish_check.yml`:** confirms the public URL serves the new build.
- **08:07 UTC-3 (11:07 UTC), `rj_collect.yml`:** judicial-recovery document links and watched DJEN notices. DJEN requires `DJEN_RELAY_TOKEN` or `BR_PROXY_URL`. Missing access is logged as a skipped slice.
- **On demand, `backfill.yml`:** one entity and year range at a time.

The system in four short pages, in `docs/architecture/`:

| Page                                          | Answers                                                        |
| --------------------------------------------- | -------------------------------------------------------------- |
| [SYSTEM](docs/architecture/SYSTEM.md)         | What the parts are, who reads what, which boundaries matter    |
| [DATA_FLOW](docs/architecture/DATA_FLOW.md)   | How a source file becomes a row, a matview and an `api` answer |
| [OPERATIONS](docs/architecture/OPERATIONS.md) | The daily timeline, and what a failed run leaves behind        |
| [DECISIONS](docs/architecture/DECISIONS.md)   | The rules already decided, each with its source                |

Where every doc lives: [docs/README.md](docs/README.md).

## How it is read

| Surface    | What it is                                                                                                                                                                                          | Link                                                                                                                                  |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| Read API   | The `silo-api` v2 gateway (14 resources) over schema `api`: resolve with `search`, check `coverage`, then read. A result over a limit is refused or marked partial, never silently truncated | [`api-docs/v2/`](api-docs/v2/quickstart.mdx) |
| `serve/`   | Local read-only Flask adapter over schema `api`; not the public API                                                                                                                                 | [docs/reference/API.md](docs/reference/API.md)                                                                                        |
| MCP server | MCP v2 (`silo-mcp-v2`, 14 tools `silo_<resource>`) at `https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-mcp-v2`. API v1 (anonymous PostgREST and the `silo-mcp` server) is retired (#1065) | [`api-docs/v2/mcp.mdx`](api-docs/v2/mcp.mdx), [docs/planning/API_V2.md](docs/planning/API_V2.md) |
| Dashboard  | `dashboard/`, Evidence.dev static snapshot (22 pages, including `/dormant`, `/filings`, `/options` and `/recent`), rebuilt every Monday after the ingest by the deploy hook                                                                                  | [live site](https://silo-bz-deloslabs.vercel.app/), [page list](dashboard/pages/index.md), [dashboard/README.md](dashboard/README.md) |
| Webapp     | `webapp/`, Evidence.dev site over the CIA Aberta tables (financials, Fato Relevante feed)                                                                                                           | [webapp/README.md](webapp/README.md)                                                                                                  |
| Notebooks  | Runnable end-to-end examples                                                                                                                                                                        | [`notebooks/`](notebooks/)                                                                                                            |

Sign-in (GitHub OAuth, [`/signin.html`](https://silo-bz-deloslabs.vercel.app/signin.html)) raises the caps and the query budget for a token holder. A merge does not rebuild the dashboard: only the deploy hook does, so to publish sooner dispatch `daily_ingest` with `rebuild_dashboard=true`.

## Operating it

| Workflow           | When                                     | What                                                                                                                                                                                                                                                                                                                                             |
| ------------------ | ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `test.yml`         | every PR and push                        | the offline pytest suite; on dispatch, a read-only `api.*` smoke against production                                                                                                                                                                                                                                                              |
| `daily_ingest.yml` | 03:00 UTC-3 (06:00 UTC), and on dispatch | `daily` is the scheduled run, ANALYZE and analytical refresh included; `analytics-only` is just those two; `b3-backfill` loads yearly COTAHIST zips; `b3-cash-dividends` loads B3's cash-distribution history; `b3-trade-consolidated` loads the fixed income ETF prints; `b3-credit` loads one owner-approved slice of B3 OTC debentures, 7 days at most (`credit_start`, `credit_end`); `b3-corporate-events-full` sweeps every issuer's corporate events once; `balancete-summary` builds the balancete summary from stored months; `cda-fund-name` moves the CDA fund name out of `raw`; `cda-vacuum-full` rewrites the CDA tables with VACUUM FULL. `credit-raw-pieces` is a dry run of the one-time move of old B3 credit raw files to pieces, `credit-raw-pieces-apply` runs it, and `credit-raw-vacuum-full` then rewrites `b3_credit_capture` with VACUUM FULL. The workflow's `mode` options are the full list. `rebuild_dashboard=true` also fires the deploy hook after a manual run |
| `watchdog.yml`     | after daily run; 07:40 UTC-3 (10:40 UTC) | self-healing re-run of stale slices; FNET, FNET diffs and RJ each on its own flag (RJ by running `rj_collect.yml`'s steps as its own last job)                                                                                                                                                                                                   |
| `health.yml`       | after daily run; 07:30 UTC-3 (10:30 UTC) | the health gates; a red run is the alarm                                                                                                                                                                                                                                                                                                         |
| `backfill.yml`     | on dispatch                              | historical fills, one entity at a time; `fi_doc_type` repairs one FI source; `cia_fre_only` limits `cia_aberta` to the FRE tables; `fnet_start` / `fnet_end` / `fnet_sweep` make an FNET-only dispatch (`fnet_diff`, `fnet_distribution`: diffs, notices)                                                                                                                                                                                           |
| `anbima_capture.yml` | Configured for Saturdays 09:00 UTC-3 (12:00 UTC) and dispatch. Manually disabled. | All pages for every priced debenture and CRI/CRA on schedule. On dispatch: one private capture (`asset` debentures or cri_cra, `codes` blank for every priced code, `pages`). Applies the schema first. |
| `credit_implied.yml` | 06:00 UTC-3 (09:00 UTC) when `B3_CREDIT_ENABLED=1`, and dispatch | `date_from`, `date_to`, optional `codes` (the schedule prices the last 10 days): calculated yield of each B3 DEB trade PU into the private `b3_credit_implied_rate` (`credit/implied_rate` in `cvm_ingest_log`); applies the schema first |
| `indicative_gap.yml` | on dispatch | one-off (#1386): `asset` debentures or cri_cra, `codes` blank for every priced code. Reads each bond page's 6-month chart and stores only the PU of the sessions missing from the private 5-session indicative tables (debentures 2026-10-27 to 2026-11-30, CRI/CRA 2026-10-22 to 2026-11-30), rounded to 1 decimal and with no rate, into a private table of its own (migration 105). Applies the schema first. Run it by 2027-04-21, while the chart still covers the gap. |
| `credit_legacy_convert.yml` | on dispatch | one-off: `mode` `dry-run` (1 batch, rolled back), `full` (every batch, stops at 330 min, rerun to continue) or `vacuum` (VACUUM FULL once no legacy row is left) of `scripts/convert_credit_legacy.py`, which moves the legacy `fact_credit_market` rows to the once-per-row layout (#1395); in the ingest writer group |
| `fund_performance.yml` | day 10 of each month, 09:00 UTC-3 (12:00 UTC), and dispatch | optional `end` (YYYY-MM, default two months back) and `sims`: the fund scorecard and factor alpha from SILO's own tables into the private `fund_perf_*` tables, one `run_id` per run (`fund_perf/results` in `cvm_ingest_log`); applies the schema first |
| `research_snapshot.yml` | Sundays 12:17 UTC-3 (15:17 UTC) when `SNAPSHOT_ENABLED=1`; on dispatch | read-only export of the research datasets to Parquet plus `manifest.json`, one consistent state; a 14-day workflow artifact, and R2 `snapshots/<id>/` once `R2_BUCKET` is set (#984) |

CI, agents, deploy and one-off checks:

| Workflow | When | What |
| --- | --- | --- |
| `market_backfill.yml` | on dispatch | historical fill of the market-data series (`sources`, `start_year`, `end_year`), one year per job, in the ingest writer group; applies the schema first |
| `research_build.yml` | on dispatch | read-only build of the DUSTIN-BR research matrix and its walk-forward regime model, uploaded as an artifact with the quality and model reports |
| `deploy_mcp.yml` | on dispatch | deploys the v2 gateway and MCP v2 (`target` `v2`) or `silo-billing` (`billing`) and checks the live gateway; apply analytics first |
| `deploy_cloudflare.yml` | on dispatch | deploys the portfolio-diagnosis demo (Worker and engine container) and checks it end to end with the synthetic statement template |
| `engine_image.yml` | PRs that touch the engine, `src/portfolio/` or its tests; on dispatch | builds the portfolio-diagnosis engine image and smoke-tests the running container; publishes nothing |
| `portfolio_effort_ab.yml` | on dispatch | measures report time and cost at several reasoning efforts on one synthetic engine JSON; reads no database, deploys nothing |
| `cnpj_length_check.yml` | on dispatch, and PRs that change the file | one-off, read-only count of CNPJ digit lengths in public source files; no secrets, no database |
| `codex.yml` | issues and comments that mention `@codex`; Wednesdays 10:00 UTC-3 (13:00 UTC) when `CODEX_BUILDER_ENABLED` is `true`; on dispatch | the Codex issue responder and Builder: it answers the mention or works the eligible issue queue (dispatch defaults to `dry_run`) |
| `conventions.yml` | issues opened, comments, PR reviews | the shared agent conventions: triages a new issue, and an `@claude` mention by the owner, a member or a collaborator starts the agent |
| `dependabot_automerge.yml` | every PR opened, reopened or updated | turns on auto-merge for a Dependabot pip or Actions patch or minor bump; the required pytest check still gates the merge |
| `gate_files.yml` | every PR opened, reopened or updated, and when its auto-merge is turned on or off | fails while a PR that changes a gate file (`.github/`, `.claude/`, `CLAUDE.md`, `AGENTS.md`, `docs/planning/AGENTS.md`, `scripts/verify_pipeline.py`; the list is `scripts/gate_files.py`) has auto-merge on, so the owner merges it by hand; runs from `main` and never runs the PR's code |

Secrets: `POSTGRES_URL` (Supabase, `sslmode=require`); `VERCEL_DEPLOY_HOOK_URL` (deploy hook of the Vercel project `silo-bz` on `main`, team `deloslabs`; it is the only thing that publishes the site); `APIFY_TOKEN` (optional). Day-to-day upkeep (checks, audit-log triage, partition rollover, symptom to fix): [docs/reference/DATABASE_MAINTENANCE.md](docs/reference/DATABASE_MAINTENANCE.md). Operator tooling: [scripts/README.md](scripts/README.md).

OTC debenture capture (#662) has an initial implementation with retrieval
vintages and long observations, separate from fixed income ETFs. It is opt-in
and passed two real one-day exports; coverage/storage checks and rollout remain.
It adds no public API or
research-ready bond→equity dataset. Commands and limitations:
[capture contract](docs/reference/research/debenture-secondary-market-capture.md).

```bash
python -m src.pipeline.run_daily                       # incremental
python -m src.pipeline.run_backfill --start-year 2019  # historical
python -m src.pipeline.run_backfill --cvm-only --entity fidc --start-year 2024 --end-year 2024  # one entity
python scripts/verify_pipeline.py                      # quality gate against live Supabase
```

Failed fetches raise and write `cvm_ingest_log`; they are not auto-retried. Re-run the same command.

## Working on the code

### Special Situations source runs

Generate a certificate-debtor watchlist without connecting to Postgres.

```bash
python -m src.pipeline.ingest_credit_entities --asset cri --as-of 2026-09-30 --watchlist > debtor_roots.txt
```

Validate one official archive before an authorized ingest. Choose `fgts`, `sida`
or `divida`. A fiscal comparison uses adjacent snapshots for the same root and
includes the source release evidence.

```bash
python -m src.pipeline.ingest_pgfn --year 2026 --quarter 3 --system fgts --watchlist debtor_roots.txt --dry-run
python -m src.pipeline.ingest_qsa --snapshot 2026-11 --watchlist debtor_roots.txt --shards 0 --dry-run
```

Remove `--shards` to read all ten shareholder files. A QSA edge records the
filed shareholder relationship and preserves both corporate identifiers.
The source supplies neither ownership percentages nor proof of control.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt   # the ingest's requirements.txt plus what only the tests import
bash scripts/install_hooks.sh      # pre-commit: secrets, syntax
cp .env.example .env               # set POSTGRES_URL
python scripts/apply_schema.py     # schema + migrations
bash scripts/apply_analytical.sh   # analytical layer, after data exists
pytest tests/ -v                   # all offline (DB and HTTP mocked)
```

- **Rules and commands:** `AGENTS.md` is the source of truth; `CLAUDE.md` only adds Claude Code's hooks.
- **Schema changes:** edit `src/store/schema.sql` and add a new `src/store/migrations/NNN_*.sql`; never edit a historical migration.
- **New dataset or API endpoint:** the steps are in `AGENTS.md` ("Adding a dataset", "Adding an API endpoint").
- **Every branch carries its own docs:** add its changelog row as a file in [docs/planning/changelog.d/](docs/planning/changelog.d/) (folded into [CHANGELOG.md](docs/planning/CHANGELOG.md) by `scripts/roll_changelog.py`), keep every existing row word for word, and update this README, the planning index and `OPEN_ITEMS.md` where the branch made them stale.

## What is intentionally not here

- **No ingest API.** The pipeline writes via GitHub Actions and the CLI; callers read schema `api`. The old localhost ingest Flask (`app.py`, `src/api/`) is deleted.
- **No fabricated quotes.** The old `b3_calc_api` stays deleted. Quotes come from B3's public COTAHIST zips; an unknown ticker returns an empty result, never a guessed close.
- **No local Postgres, Docker or Alembic.** Supabase Postgres is the single source of truth.
- **No Solana oracle.** The Delos Oracle experiment is out of scope.

## What's next

Open work, known defects and pending operator actions are in [docs/planning/OPEN_ITEMS.md](docs/planning/OPEN_ITEMS.md) (index: [docs/planning/README.md](docs/planning/README.md)).
Build-out history is in [docs/planning/CHANGELOG.md](docs/planning/CHANGELOG.md).
The serving roadmap is [docs/planning/SERVING.md](docs/planning/SERVING.md).

The v2 operation reference provides explicit routes such as `/macro/series?series=CDI`. The Python SDK adds `silo.v2` results with local pandas/Polars conversion and explicit bounded pagination. The existing SDK methods keep their signatures; a function call goes through the v2 gateway, and its tier limits, whenever a v2 operation answers it unchanged, and the rest go to PostgREST and need a signed-in token (`sdk/README.md`, #1398, #1065).

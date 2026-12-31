# Dataset notes

What is true about each dataset, for agents. The rules are in the root
`AGENTS.md`; this file holds the detail that was too long to keep there. Every
agent reads it before touching these tables, through the root instruction and
the `silo` skill. It is not imported into every unrelated session.

Storage layout: ~30 tables named `cvm_<entity>_<doctype>` or `bacen_<series>` (plus the
`cia_*` and ETF tables and the `cvm_ingest_log` audit table). Trust `src/store/schema.sql`,
`migrations/` and `src/pipeline/` (`CVMIngestor.daily_update` / `backfill`) as the source
of truth, not the README's CSV table.
Wired ingest datasets include `cvm_fidc_tranche`, `cvm_fidc_tranche_flows`, `cvm_fidc_aging`
(tabs X_2/X_3/X_6, X_4, VI, from 2013-01: the HIST archives carry them, and
`cvm_fidc_mensal.vl_inadimpl` is tab VI's filed total in both eras, issue #556; its
`vl_patrim_liq` is tab IV's filed PL in both eras since #1120, never tab II minus tab III; a fund-month with no valid
filed PL is set to NULL by #1266's one-shot, `scripts/null_fidc_unfiled_pl.py`; `fetched_at` is not refreshed on conflict, so never select rewritten rows by it), `cvm_fidc_cedente` /
`cvm_fidc_sacado` / `cvm_fidc_setor` / `cvm_fidc_scr` (FIDC informe tabs I, VIII, II, X —
named originators, anonymized top-25 debtors, sector, SCR ladder; migration 38, with
per-tab first months in `_FIDC_TAB_FIRST_PERIOD`; served by `api.fidc_cedentes` /
`fidc_sacados` / `fidc_portfolio` and the panel metrics `receivables`, `sacado_top1`,
`sacado_top25`), `cvm_fidc_garantia` (tab `X_7`, guarantees on the credit rights as a
value and a %, as filed — the denominator is undocumented, so never call it
"coverage"; migration 45, key `(cnpj, period)`, first month 2019-11), `cvm_securit_serie`,
`cvm_securit_fluxo`, `cvm_fi_balancete_resumo` (the FI balancete; the account-level
`cvm_fi_balancete` is retired and empty, migration 62), `cvm_cia_*`, `cvm_etf_registry`,
`cvm_fi_cda_acoes`, `cvm_fi_cda_cotas` and `cvm_fi_cda_debentures` (fund holdings —
CDA blocks 4, 2 and 6, members of the archive `cda` already downloads. Block 4
carries `cd_ativo`, the B3 ticker, so it is the join between the fund universe and
the quote tape; block 2 carries the held fund's CNPJ and CVM's published
`emissor_ligado` flag. Block 6 is CVM's private-credit block (debentures, private credit
and agribusiness titles), and it carries `cpf_cnpj_emissor`, the issuer's own CNPJ, which
joins to `cia_*` with no bridge. It is not where most fund debentures are: block 4 files them
under `tp_aplic = 'Debêntures'` (R$788.9bn on 2026-05, against R$34.4bn in block 6), keyed by
`cd_ativo` and the ISIN, with no issuer CNPJ. Block 6 has no `CD_ATIVO`, so its
key ends in `row_hash` after (fund, month, issuer, maturity) — see migration 35 for
the audit. A monthly CDA read replaces, per fund in the file, that fund's rows of the month
in all four blocks (`pg_client.replace_scoped_rows`, count in `cvm_ingest_log.rows_deleted`),
so a re-filed block-6 row does not land beside the old one; a fund missing from the file keeps
its rows, and a yearly HIST read only upserts. Blocks 3, 5, 7 and 8 are not ingested; the filing fund's name, DENOM_SOCIAL, is
`cvm_fi_cda_fund_name`, once per fund and month, not in each row's `raw`, migration 60),
`anbima_class_monthly` (every ANBIMA class/type; `anbima_etf_class_monthly`
survives as an ETF-only compat view), `etf_market_snapshot` (scraped ETF NAV/cotistas — wired
into the daily run but **gated on the `APIFY_TOKEN` secret**; it self-skips when the
token is unset. See `docs/reference/ETF_AND_PERFORMANCE.md`. Its `taxa_adm_pct` is the only ETF fee SILO holds:
CVM's Extrato, lâmina and cad_fi have none for the 178 active ETFs, checked 2026-10-03. `api.portfolio_fees` serves
it as `etf_site_*`, a third-party value, never as a disclosed fee, catalog v56; its `cotistas` and `nav` (R$, the
site's R$ MM x 1e6) are likewise the only cotistas and PL for a registry ETF, no 2026 `cvm_fi_diario` row, served from
the fee's row as `etf_site_nr_cotistas` / `etf_site_pl`, catalog v57, never summed), and `b3_cotahist` (B3 COTAHIST
quotes; daily run fetches the last 7 calendar days, yearly backfill is opt-in.
Serve cash quotes from `vw_b3_quote_vista` (`tpmerc = '010'`), not the option-heavy parent),
and the **B3 BDI** group — `b3_lending_open_position`, `b3_lending_rate`,
`b3_investor_participation`, `b3_investor_participation_monthly`,
`b3_index_portfolio`, `b3_instrument_registry`, `b3_lending_trade` (securities lending
including the trade-by-trade tape with the brokerage on each leg, investor-type
flow, index free float and the cash instrument registry; `src/fetchers/b3_bdi_fetcher.py`
carries the verified endpoint contract).

**B3 BDI ratchet — the BDI group is a ratchet, and the only part of this warehouse that is.** B3 keeps
~21 business days of those tables and publishes no archive, and an over-wide request
returns HTTP 200 with a silently clamped window — so a missed session is lost at any
price, `run_backfill` deliberately offers no lending option, and every ingest reconciles
the sessions it received against the ones it asked for. Read `b3_lending_open_position`
through `is_total` (B3 publishes both the per-market rows and its own `Total` sum; adding
them double-counts), and read `% of float` together with `float_basis`
(`index_free_float` and `shares_outstanding` are different denominators). In
`b3_lending_trade`, `doador`/`tomador` are BROKERAGES, not beneficial owners —
~75% of trades carry the same code on both legs, so a large borrow through a
broker is its client book, not its own position.

**Index levels** (`b3_index_level`, migration 55; `src/fetchers/b3_index_fetcher.py` →
`ingest_b3_index.py`, audit `b3` / `index_levels`) hold B3's published daily level for twelve
indices: IBOV (1968), IBXX, IBXL, SMLL, IDIV, UTIL, ICON, IMOB, IFIX, IMAT, IFNC (from 2008)
and IEEX (from 2000). They are levels as
published and not adjusted, and B3 labels each a total-return index (Manual, Feb 2023,
section 1.2), so compare them with `close_total_return`, never `close_adj`. `divisor_step` marks a
re-scaling session (IBOV has eleven); the ingest refuses any other one-session move beyond a
factor of two. `run_b3_events` refetches every year of every code each night, so a new code is
backfilled by the next run and there is no backfill mode. A null `results` is retried, and a
persistent one raises. IFNC starts in 2008 (its base-date level is 858.40, not B3's stated 1,000) and IEEX in 2000
(an unexplained 1999-03 move is never stored), #1145. Served by
`api.index_history`, index codes only; IBOV11 and BOVA11 are not the index.

**FIDC tranche percentages are stored as filed** (migration 70): `cvm_fidc_tranche.vl_rentab_mes`,
`pr_desemp_esperado` and `pr_desemp_real` are unconstrained `numeric` because CVM files implausible
magnitudes there (1e14 and more in 2019-08, 2020-01, 2020-07, 2022-04 and 2023-12, #556). Never
rescale, clip or null them; a reader filters by magnitude in its own query and says so.

**Fixed income ETFs are not in COTAHIST** (migration 57). B3 lists them in segment
FORWARD, market FIXED INCOME, which the COTAHIST files do not carry, so they have no
`b3_cotahist` row and no CODBDI. Their prints are `b3_trade_consolidated`, from B3's
TradeInformationConsolidatedFile (`src/fetchers/b3_trade_consolidated_fetcher.py`), keyed
on (ticker, session) and on B3's segment, not on `cvm_etf_registry`. The source has no
opening price, and its volume is not comparable with COTAHIST's. Only a file marked
`Final` is stored; an empty file (no session, or before B3's retention edge, 2025-06-10
when checked on 2026-09-30) is logged `skipped`.

**The FI balancete has a summary** (migration 59): `cvm_fi_balancete_resumo` holds one row per
fund and month with the COFI group totals, as filed. `vl_receitas` and `vl_despesas` accumulate
from each fund's own fiscal-year start, which is not January for every fund, so a month's flow is
this month minus last month except in the reset month; derive it, never store it.
`vl_patrimonio_sem_resultado` (group 6) excludes the open result: it + revenue + expenses is the
NAV, so never compare it alone with `cvm_fi_diario.vl_patrim_liq`. The 3xxx/9xxx codes are
memorandum accounts (equal on both sides), never assets. A group a fund did not file is NULL.
The fee columns (`vl_taxa_administracao` and its parts, `vl_taxa_performance`, ...) are COFI
8.1.7 accounts, accumulated and negative like group 8. Many funds file the whole administration
fee in 81781001/81781056 and nothing in the management (`vl_taxa_gestao`) or distribution
split, so a NULL part is not a zero fee.

**Stopped 2026-10-18 (#877):** nothing reads the level tables, `cvm_fidc_garantia`, `cvm_fii_periodic`,
`cvm_securit_mensal`, `rj_case` or `rj_document`, so the daily run and the backfill no longer write them;
rows are kept, and `cvm_fund_registry` is still fed from the registry ZIP. Notes below describe the code as it stands.

**The CVM 175 levels** (migration 67, #543): `cvm_registro_fundo`, `cvm_registro_classe` and
`cvm_registro_subclasse` are the three members of `registro_fundo_classe.zip`, one table each,
keyed on CVM's own ids (TEXT, as filed). Walk class → fund by `cvm_registro_classe.id_registro_fundo`
and subclass → class by `id_registro_classe`, never by CNPJ. `cvm_fund_registry` cannot do it: a
class that reuses its fund's CNPJ lands on the fund's `(cnpj, entity_type)` row and replaces its
`raw` (132 of 36,770 class rows found their fund there on 2026-10-03). A subclass has no CNPJ
(the file publishes none) and none is stamped on it; `id_subclasse` is the `ID_SUBCLASSE` of the
informe diário, lâmina and CDA. `classe_cotas` is `Classe_Cotas` S/N as TRUE/FALSE (NULL outside
FIF classes; another value fails the slice). Each member is one `cvm_ingest_log` row
(`fi` / `registro_*`).

**The legacy registry history** (migration 92, #1287): `cvm_fi_cad_hist` holds 11 members of
`cad_fi_hist.zip` (classe, sit, fic, exclusivo, condom, rentab, publico_alvo, denom_social, gestor,
taxa_adm, taxa_perfm) as one long table: `attribute`, the published `value` and `detail` (gestor
CPF or CNPJ, `INF_TAXA_ADM`, `DS_TAXA_PERFM`, all text), and the validity dates `dt_ini` / `dt_fim`
(NULL while open; the fee members publish no end date, so a fee is valid until the next `dt_ini`).
Read a past month as of its date, never with today's `cvm_fund_registry`. The key includes `dt_reg`
and `dt_fim`: some funds carry two rows that differ only in `dt_fim`, both as filed. Values are not
cleaned: `taxa_adm.value` holds junk up to 12,000 next to 0.05, so a reader parses and caps it. The
file never quotes a field but names hold a literal `"`, so these datasets parse with
`quote_none` (default quoting lost 12,662 name and 6,870 fee rows on 2026-12-02). The history stops
when a fund moved to the CVM 175 registry. Loads upsert only and never delete, so a truncated or
damaged file can add rows but never remove history. When CVM closes an interval, the closed row is
stored beside the old open one: a reader drops an open row (`dt_fim` NULL) that has a closed row
with the same `cnpj`, `attribute`, `dt_ini` and `value`. A row CVM removes from the file stays
stored. A damaged CNPJ, a non-empty date that does not parse, a blank start or a line with the wrong
field count drops the row (never an open interval); a date must be exactly YYYY-MM-DD, so a cut cell
such as `2010-01-2` is dropped too. An empty member, a missing mapped column and a 404 on the
archive fail the slice.
Each member is one `cvm_ingest_log` row (`fi` / `cad_hist_*`).

**FI month-ends before 2019** (migration 94, #1286): `cvm_fi_month_end_hist` holds one row per
fund and month for 2005 to 2018, reduced from the HIST daily archives: the last report of the month
with a quota above zero (its own `dt_comptc_last`, quota, net assets, total, holders) and the month's
summed flows over `n_reports` priced reports. `cvm_fi_diario` keeps daily rows from 2019 only (owner,
2026-12-02). Load it with the FI backfill, `fi_doc_type=inf_diario_month_end`, years 2005-2018; one
`cvm_ingest_log` row per month. Checked against `fundlib.month_end` on 2005-12, 2012-06 and 2018-06:
same funds, quotas and dates.

**SGS revisions** (migration 96, #1304): `bacen_sgs` keeps one active observation per
series and date (`ativo`) and retains superseded values. Current-value readers filter on
`ativo`. `fetched_at` preserves the original timestamp of existing rows. An unchanged
refresh with observations records a successful check with zero rows written, so it still
advances the outage catch-up window.

The first schema apply retains the old unique key, so SGS can load new observations
and confirm unchanged values. A load containing a revision fails and rolls back
until the analytical apply removes the key. Rerun a failed historical backfill
after activation. Daily runs fetch from the last successful load. Let jobs using
older SQL finish before rollout, and keep the active-only reader definitions when
rolling back after the first revision.

**NEFIN factors** (#1286 step 2): the market ingest reads NEFIN-USP's monthly value-weighted factor
file into `mkt_series` (source `nefin`, series `NEFIN_VW_M_MKT`, `_SMB`, `_HML`, `_WML`, `_IML`,
`_RF`, unit `fraction`, `observation_date` = first day of the month). Internal only (owner,
2026-12-02): no client grant, and the API will serve fund alphas and betas, never these series.
Docs cite NEFIN. The daily run re-reads the last 13 months; a backfill uses source `nefin_factors`
from 2001. A changed header or a ragged row fails the slice.

**Fund performance results** (migration 95, #1286 step 4): `src/fund_performance/job.py`
(workflow `fund_performance.yml`, monthly) runs the notebooks' method (`fundlib.py`, moved
to `src/fund_performance/`) over SILO tables only: month-end quotas (the month-end table to
2018, `cvm_fi_diario` from 2019), `cvm_fi_cad_hist` with the reader rule, the CVM 175 snapshot
as a flagged fallback, `bacen_sgs`, `b3_index_level`, NEFIN in `mkt_series` and
`tesouro_direto_daily`. It writes `fund_perf_member`, `_panel`, `_scorecard`, `_trailing` (returns and category ranks per horizon, so the API ranks nothing), `_alpha` and
`_alpha_summary` under one `run_id`, then sets `fund_perf_run.status = 'complete'`; read only a
complete run, the latest by `end_month`, `computed_at`. Reruns add runs and delete nothing. A
model whose factors cover fewer than 36 months (the rate factors need the Tesouro Direto
history backfill) is skipped and named in `fund_perf_run.notes`. Results are calculated, not
source data; `METHOD_VERSION` in `build.py` marks a method change. `api.fund_performance` and
`api.fund_scorecard` (v96, `49_api_fund_performance.sql`) serve the newest complete run;
`_panel` and `_alpha_summary` are not served.

**The disclosed fee in the registry** (migration 64): `cvm_fund_registry.taxa_adm`,
`taxa_perfm`, `inf_taxa_adm`, `inf_taxa_perfm`, `dt_ini_exerc`, `dt_fim_exerc` are
`cad_fi.csv`'s columns as filed; CVM's meta states no unit (values read as percent). Only
the legacy file publishes them, so they cover legacy funds: 7 of the 25,178 funds reporting
NAV on 2026-09-15 carry one. A NULL fee is "not filed there", never a zero fee.

**The lâmina** (`cvm_fi_lamina`, migration 65, audit `fi` / `lamina`) is the summary sheet each
fund files: `taxa_adm` (+ min/max/obs), `taxa_perfm` (TEXT in the source, never parsed), entry and exit
fees, `pr_pl_despesa`, minimums and the redemption terms (`qt_dia_conversao_cota_resgate`,
`qt_dia_pagto_resgate` + `tp_dia_pagto_resgate`). Only the main member of `lamina_fi_YYYYMM.zip` is read.
Key `(cnpj, dt_comptc, id_subclasse)`, `id_subclasse` NULL on almost every row (`NULLS NOT DISTINCT`).
Each month's file holds the lâminas filed that month, so read the current one through
`vw_fi_lamina_latest` (newest `dt_comptc` per fund and subclass, with `age_months`). Fees are as filed,
unit not stated by CVM; a NULL fee is "not filed", never zero. Not every active fund has a row.

**The Extrato das Informacoes** (`cvm_fi_extrato`, migration 66, audit `fi` / `extrato` for the current
file and `fi` / `extrato_ano` for a year) is the terms-and-fees sheet each fund or class files, and the
primary disclosed-fee source (owner decision, issue #515; measured in #524: a `TAXA_ADM` for 84.3% of the
26,046 active FI funds, against 15.9% for the lâmina). Two plain CSVs, latin-1, `;`, 117 columns:
`extrato_fi.csv` is the current file, one row per fund or class CNPJ (38,796 rows, refreshed daily, read by
the daily run), and `extrato_fi_YYYY.csv` holds every version filed that year (several rows per CNPJ,
refreshed weekly; `backfill.yml` `fi_doc_type=extrato` reads 2021 onward, and only the job that reaches the
current year also reads the current file; a month repair is refused). Key `(cnpj, dt_comptc)`; whether the
pair repeats inside a yearly file was not measured, so the ingest keeps the last row and logs the count.
Read the current version through `vw_fi_extrato_latest` (newest `dt_comptc` per CNPJ, with `age_days`).
`taxa_adm` is stored exactly as filed, and the unit is not stated by CVM (percent a year, by CVM's XML
standard and the balancete estimate): 16.7% of the values are exactly 0 and 115 are above 5 (maximum
14,638.38). Neither is rewritten in the table. `api.portfolio_fees` reads a 0 as "not informed"
(`filed_zero`) and withholds a value above 5 (`implausible_filed`, the value in `taxa_adm_filed_raw`); when
such an Extrato is older than a lâmina with a single fee in (0, 5], the newer lâmina is the source
(`fee_resolution = 'lamina_newer'`, catalog v55, #552), and either way the other document's fee is returned
beside it as filed, never rescaled. There
is no subclass column: a CVM 175 row is the class. `taxa_perfm` is numeric here (text in the lâmina), with
`param_taxa_perfm`, `calc_taxa_perfm` and `inf_taxa_perfm`; `taxa_saida_pagto_resgate` is an S/N flag, not a
rate. The 70 `PR_*_MIN` / `PR_*_MAX` exposure limits stay in `raw`. `DT_COMPTC` is the date of the filed
version, not how old the information is (median 597 days, and older rows agree with the balancete estimate
better than recent ones). 4,084 active funds (5.9% of PL) never filed one.

**FII filings keep every version** (migration 43): `versao` is part of the key of
`cvm_fii_mensal` and `cvm_fii_periodic` (`UNIQUE NULLS NOT DISTINCT`), so a restatement
lands beside the original instead of overwriting it. Read the current filing through
`vw_fii_mensal_latest` / `vw_fii_periodic_latest`, never by picking a version yourself.

**The FNET register** (`fnet_document`, `fnet_document_filter`; migration 42,
`src/fetchers/fnet_fetcher.py` → `src/pipeline/fnet_pipeline.py`, audit entity `fnet`) is
B3 Fundos.NET's document list: metadata only, one row per FNET id, and every version is a
new id with `versao` and `modalidade` (AP original, RE voluntary restatement, RC
CVM-required). It is the only public record of FIDC restatements — CVM's FIDC CSVs carry
no version. FNET rows carry **no CNPJ**: a document's fund is a `cnpjFundo` row in
`fnet_document_filter` (the CNPJ we queried with) or it is unknown — never inferred from
`fund_name`. The daily run crawls the last 3 delivery days (day windows; a month-wide
query times out) and sweeps a rotating 1/150 of the FII/FIDC registry (about 70 funds
a night; a fund search averages ~25 s, so 1/14 overran the 60-minute step); history is
`backfill.yml` with `fnet_start` / `fnet_end` (one year per dispatch) and `fnet_sweep`.
Served by `api.fund_documents` / `api.fund_restatements` (analytical file 24).

**Restatement diffs** (migration 46, backlog B4, `docs/planning/DOCUMENTS.md`) say what a
re-filed FIDC informe mensal changed. The register keeps each version. The queue,
list, detail, tracker and direct dashboard queries rely on the private resolver
in analytical 24. It requires one exact fund per document, matching category,
type, species and raw reference, and a strictly earlier lower version. Ambiguity
leaves the event visible without asserting a pair. Preserve the original rule
on usable legacy receipts. Withhold stale legacy results pending review.

`src/pipeline/fnet_diff.py` downloads eligible bodies outside the transaction.
It locks both document IDs in order and rechecks selection and hashes before
writing `fnet_document_body` (hashes and headers only), `fnet_document_pair`
(current receipt or wait) and `fnet_document_diff` (one row per differing
field) together. Only a validated comparison can confirm zero changes. An
unchanged wait keeps its observation date. Historical replay needs separate
approval and cannot reconstruct earlier overwritten results.

**Distribution notices** (migration 107, #1433; design and owner decisions on #1420)
land the structured "Rendimentos e Amortizações" notices. `src/pipeline/fnet_distribution.py`
downloads each body once and keeps it as served in `fnet_distribution_body` (the raw
XML, by owner decision; it holds the filer's contact, so the table is private), and
`src/parsers/fnet_distribution.py` writes one `fnet_distribution` row per event, every
version kept. The CNPJ comes from the body (`CNPJFundo`, exactly 14 digits, never padded)
and must match any `cnpjFundo` link; the ISIN is printed, never derived from the ticker.
Read the current version through `effective_events`' rule: chain key
`(cnpj, isin, tipo_documento, reference_raw)`, highest `versao`, greatest fnet_id on a tie,
CC dropped, never `status = 'AC'`. No notice means no row, never a zero; FIDC notices and
subscription receipts land too and stay out of total return. A parser bump re-parses the
stored bodies without a download, and so does a change of fund link: an `ok` body whose
`cnpjFundo` link names another CNPJ becomes `declared_mismatch`, and a `declared_mismatch`
body whose declared CNPJ is linked later lands its events (#1445). Daily: the last 7
delivery days, today included (audit `fnet` / `distribution`; staleness reports it as
`heal_fnet_distribution`, with no watchdog recovery step); history: `backfill.yml` `fnet_distribution` over `fnet_start..fnet_end`.

**Lineage.** `cvm_ingest_log` carries `git_sha` (from `GITHUB_SHA`, NULL when unset —
never guessed) and `parser_version` (`PARSER_VERSION` in `src/pipeline/ingest_log.py`;
bump it only when a parser or field map changes what a stored value means).
`api.coverage()` exposes `landed_git_sha`, the commit of the run that set `landed_at`.

**Listed-company share counts have no unit** (`cia_share_count`, #1284). The ITR / DFP
composição do capital has no scale column: companies file it in shares or in thousands
of shares, and the unit belongs to the filing, not the company (19 companies switched
between two 2026 quarters). Stored and served as filed, never rescaled.
`api.share_counts` (v94) adds `unit_evidence` (`shares` | `thousands` | NULL) and
`unit_basis`, an inference per ITR / DFP row: the same-year FRE Capital Integralizado
total decides (0.5–2× or 0.0005–0.002×), net income ÷ filed EPS may only veto. `cvm_fre`
rows stay NULL. Rule and measurement: #1284.

**Listed-company statement values** (`cia_account.vl_conta`, #1115): a money line is
stored in absolute reais, the published value times its `escala_moeda` factor (MIL =
1,000). The per-share accounts, `cd_conta` `3.99` and everything under `3.99.` (earnings
per share), are stored **in reais per share, unscaled**: read them as they are and never
divide or multiply by `escala_moeda`, which stays as published (usually `MIL`) on those
rows too. The column is unconstrained `NUMERIC` since migration 89, so a per-share value
keeps every published decimal. `raw` holds no copy of the published value.
`PARSER_VERSION` 4 marks the ingest that stopped scaling them (3 was a reverted attempt
that stored no row); the rows stored before it are divided once by
`scripts/fix_cia_eps_scale.py`, which records each corrected year in
`cia_account_eps_scale_fix` and refuses a second run.

The **analytical layer** (`src/store/analytical/`, applied by `scripts/apply_analytical.sh`
after ingest) is the read side the dashboards query: `dim_fund` (a **materialized view**,
rebuilt by the apply; the pg*cron jobs in `08_cron_schedules.sql` do not run, because the
live database has no pg_cron, checked 2026-09-29) plus `dim_fund_category` / `dim_administrator`
/ `dim_gestor`; the `fact_fund_monthly` / `fact_security_monthly` matviews; the
`fraud_screen*_`suspicious-deal screens (15; served to API callers only as the`api.screen\__`wrappers in 23 — the public functions hold no client grant); and the`fund*performance*_`/`etf\__`ranking
functions (16–17). ETFs are carved out of the fund universe and ranked separately —`etf_daily`is empty for post-CVM-175 share classes (see the ETF doc).`mv_savings_flow_monthly`/`api.mv_savings_flow_monthly`(18) is reproduced as-found so
CASCADE recreates of`fact_fund_monthly`cannot destroy it; nothing in this repo reads it.`mv_fund_holdings_monthly`(30) is what funds hold per month from CDA blocks 4 and 2: stocks
by ticker, debentures by the issuer code in the ISIN (block 4 carries the debentures funds hold,
R$789bn on 2026-05 against R$34bn in block 6), and fund-quota totals with the same-group part.`mv_b3_isin_subtype`and`mv_b3_monthly_activity`are created in`schema.sql`, not here,
and `22_b3_tape_matviews.sql`refreshes them in the same apply.
Schema`api`is 19 (the contract,`catalog()`/`coverage()`, `api.assert_row_cap`),
20–21 (short interest, lending participants), 23 (screens) and 24 (FNET). The row cap
and what a new endpoint needs are in `AGENTS.md`, "Adding an API endpoint".

**RJ case documents** (`rj_case`, `rj_document`, migration 75, epic #841) hold
LINKS, never files, to the documents that administrador judicial (AJ) websites
publish for recuperação judicial cases. `src/pipeline/ingest_rj.py` reads the
sites in `src/fetchers/rj/sites.py`, which must be `html` with robots allowed in
the #844 inventory `src/fetchers/rj/aj_sites.csv`. The key is the 20-digit CNJ
number as the page prints it, with `source` (`aj_site:<domain>`) in `rj_case`'s
key, so a case listed by two sources keeps both rows. A case page with no CNJ
number yields no case. A site with no page per case sets `inline_blocks_xpath`:
each block of its list page is read as a case, and the list page is the
case's `aj_case_url` and the documents' `found_on`. `first_seen_at` is set once by the DEFAULT, and
`public.rj_document_new` is the new-document signal. `tipo` is a title rule
(`parse.classify_tipo`); `titulo` is as published. `http_status` comes from a
budgeted HEAD (`RJ_HEAD_BUDGET` per site per run), so NULL means not checked
yet. A site that lists no case after it had cases fails the run. Never parse
the documents for personal data: creditor lists carry CPFs.
DJEN (#846, `src/pipeline/ingest_rj_djen.py`) is the discovery source: the
same tables with `source = 'djen'`, classes 129 / 128 only, `devedor_nome` NULL
(DJEN's polo ativo mixes the debtor with partners, rural producers and lawyers,
so party names are not read), `aj_name` only when the acts name exactly one AJ
of the inventory by domain or name (`src/fetchers/rj/aj_index.py`, the inventory's
spelling; `src/pipeline/resolve_rj.py` then searches that AJ's own site for the case
and keeps a page only when it prints the case number), one `rj_document` per act with its own
`link` (`found_on` is the act's certidão). DJEN refuses non-Brazilian egress,
so the client calls it through the Edge Function `djen-relay` invoked in
`sa-east-1` (`DJEN_RELAY_URL` + the shared token `DJEN_RELAY_TOKEN`, set both in
the function's secrets and in GitHub), or through `BR_PROXY_URL`; with neither it
refuses to start. The act links' HEAD checks go direct, without the token. A day whose
`count` reaches 10,000 raises instead of paging past the cap.
`public.rj_coverage` gives, per tribunal (read from the CNJ number) and source,
the share of cases with at least one administrador judicial document link.
`public.rj_source_observation` gives, per website, the last good read, since when it
fails and what is held from it. `python -m src.pipeline.rj_lifecycle [--as-of DATE]`
names the state on a date from the receipts. Only a dated entry in `DECISIONS`
(`src/fetchers/rj/sites.py`) suspends a site: `docs/planning/RJ_SOURCE_LIFECYCLE.md` (#1404).
SILO web reads indexed links by exact CNJ number through
`silo_web.rj_case_documents`, a private server-side lookup. It returns document
type, source, and dates with cursor pagination. The web app caches the results.

The DJEN watchlist reads TJSP, TJRJ, TJMG, TRF3 and TRT2 by full case number or
exact CNPJ. Configure comma-separated `DJEN_WATCHLIST_PROCESSES` and
`DJEN_WATCHLIST_CNPJS` in the scheduled workflow secrets or shell. The watchlist
table keeps the publication hash, certificate link and projected source
metadata. A CNPJ in the body is recorded as a mention, without a party role.
An absent Brazilian route leaves a `djen:credentials` skipped audit. A
configured route that fails raises.

`legal_process_enriched` is private and unused by the analytical API. Run
`python -m src.pipeline.ingest_datajud --process <CNJ-number>` only for a
specifically authorized noncommercial use with `CNJ_DATAJUD_RESEARCH_AUTHORIZED=1`
and the current `CNJ_DATAJUD_API_KEY`. It accepts only DJEN-discovered cases.
The DataJud API terms restrict distribution and commercial use, including
derived information. [CNJ Portaria 374/2026](https://atos.cnj.jus.br/atos/detalhar/6972)

**Gap-aware daily window.** The daily run probes a **gap-aware trailing window** for monthly datasets
(`CVM_DAILY_LOOKBACK_MONTHS`, default 4): it always refreshes the current + previous month
and additionally re-fetches any month in the window with no successful `cvm_ingest_log`
row, so a slice CVM publishes late (its 1–2 month lag) is healed on the next run instead of
missed forever. A not-yet-published month 404s and is logged `skipped`, not `error`. Deep
history is still `run_backfill`'s job, not the daily window's.

**IPCA group codes.** BACEN's IPCA group codes 1640–1643 are Comunicação / Saúde / Despesas
pessoais / Educação — measured against SIDRA, not IBGE's order; never reorder them
by intuition.

## FRE debt terms (model-read, #1212)

`cvm_fre_debt_terms_extracted` holds the debenture rate and indexer that a
language model (LangExtract, default `gpt-6-luna`) read from
`cvm_fre_outro_valor_mobiliario.caracteristicas_divida`, newest FRE version per
company. They are readings of company text, not CVM fields:

- A row exists only when `src/parsers/fre_debt_terms.gate` accepted the span:
  grounded offsets, the rate value printed in its span, the indexer named in its
  span, no cap / swap / late-payment clause nearby. `span_text` is the source
  slice, never the model's copy.
- `conflict = true`: two indexers in one series. Do not pick one.
- `rate_kind` is the model's label and is not checked. Since prompt v2 it is null
  when the text names no indexer for the same series, or when its base is a bond
  yield (NTN-B). `indexer` is null when the
  text names none; never infer it from "Valor Nominal Atualizado".
- `cvm_fre_debt_terms_run` lists every row read (also with zero accepted spans).
  A new `PROMPT_VERSION` writes new rows beside the old ones. `--force` replaces a
  row's reading under the same version.
- Coverage (2026-11-26 sample): about 61% of FRE debenture rows state a rate;
  FRE issuers hold about 46% of active series. No ISIN: the link to B3 codes is
  by issuer CNPJ and issue, also free text.
- `vw_fre_debt_terms_ticker` (analytical 46, internal) gives the B3 code of a
  series: issuer letters (a code printed in the row, else the stock ticker
  prefix or the B3 issuer name) + series + last digit of the issue number, from
  codes that traded on or after the issue date. Only one candidate sets
  `instrument_code`; read `match_status`. Issues 1 and 11 share a code digit, so
  when a company filed both, only a code printed in the row sets it
  (`issue_digit_clash`). 2026-12-01: 342 of 1,389 series rows matched, 58
  ambiguous. B3 can trade a code under the issuer's older letters
  (VERO11 filed, ANET11 traded).

## Escritura debt terms (model-read, #1228)

`cia_escritura_debt_terms_extracted` holds the same kind of spans as the FRE
table, read from the escritura PDFs filed on IPE (`cia_event`, category
`Escrituras e aditamentos de debêntures`), keyed on `(protocolo, versao)`:

- Text layer only (pypdf, no OCR). `cia_escritura_debt_terms_run.status` says
  what happened to each filing: `read`, `no_text` (a scan; skipped, never
  guessed), `no_clause` (no rate clause found; no model call) or `not_pdf`. A
  failed or cut download is not recorded, so the next run retries it.
  `--force` replaces a reading only with a new `read`. A filing's writes are one
  transaction under an advisory lock, so it holds one reading per prompt version.
  Downloads are https on the RAD host only. `--protocolo` takes the link's
  `numProtocolo`. Explicitly empty `--protocolo` or `--cnpj` filters fail before
  any filing is selected or downloaded.
- The model sees only windows around "atualização monetária", "juros
  remuneratórios" and "remuneração" that hold a `%` or an index name (at most
  24,000 characters per filing). The FRE gates use the whole text for span context
  and associate an unnamed rate with index evidence from the same window. Offsets
  index the whole text, and `text_sha256` pins it.
- `emissao` is the number printed before "emissão" in `assunto`, else null
  (also null for "3ª e 4ª Emissões"). No link to a series is made.
- `prompt_version` is the FRE version plus `-escritura.N`. The suffix advances when
  window selection or escritura-specific gates change a reading. A new version
  can read a filing again and preserves earlier versions.

## VLMO insider positions and trades (#1457)

`cvm_vlmo_filing` and `cvm_vlmo_movement` come from the two members of the yearly
VLMO ZIP (2018 on). Values are stored as filed:

- The movement file has no row id. `ordinal` is the row's 1-based position within
  its filing `(cnpj, data_referencia, versao)` in source order, counted before any
  dropped row. Exact repeats are real trades and are kept. A re-read filing is
  replaced whole, so a shorter filing keeps no stale ordinal. A stored filing
  whose every re-read row fails validation, or that has no row at all in the
  re-read year file, keeps its rows, and its slice fails
  with an `error` audit row naming the filing. A partial read also holds
  changed filings. If a key is malformed, only validated fields can rule
  out a match. With no usable key fields, compare all stored filings in
  the slice. Never reconstruct a missing key. An unchanged replay succeeds.
  A first read keeps accepted movements with their original ordinals.
- Each member takes a table-level writer lock in its own transaction.
  Readers still see committed rows. Even writes for different years of
  the same member wait for one another. For movements, the stored-key
  check, pruning and all upsert batches commit together. A write failure
  rolls back that member, so retry the whole slice.
- The filing upsert and the `is_current` refresh commit in one transaction.
- Every mapped column must be in the CSV header, or the slice fails. A missing
  or renamed column never reads as NULL. A present but empty cell is NULL. A
  placeholder (`-`, `N/A`, `NA`, `NULL`, `NÃO INFORMADO`) in a date or number
  column is invalid: its row is dropped and counted.
- A file with a reference month outside its slice year is refused before any
  write, and the stale-filing check reads the slice year only.
- The source repeats a few filing keys. The last row is kept, and
  `protocolos_entrega` lists every distinct protocol.
- `is_current` marks the newest stored `versao` of each company and month. It is
  set again from the table after each upsert, so a version that a later file no
  longer holds still counts. Every version of a month is in that year's file.
  Older versions stay. Restatements arrive for
  years: the daily run reads the current and the previous year, so an older
  month's new version lands only with a backfill: `backfill.yml` with
  `entity=cia_aberta` and `cia_vlmo_only=true` reads the two VLMO members only.
- `quantidade` can be negative (lent or sold options). Balance rows have no date,
  price or volume. These are NULL, not zero.
- There is no CPF or birth-date column. Two free-text columns,
  `motivo_reapresentacao` and `descricao_movimentacao`, can name a person and are
  stored as published, a CPF included (owner decision 2026-12-18, #1474).

## FRE governance: shareholders, pay, related parties, directors (#1458)

`cvm_fre_posicao_acionaria`, `cvm_fre_remuneracao_orgao`,
`cvm_fre_transacao_parte_relacionada` and `cvm_fre_administrador` come from four
members of the yearly FRE ZIP (2010 on), one slice each. Values are stored as filed:

- The key is the document `(cnpj_companhia, id_documento, versao)` plus a row key:
  `id_acionista` for shareholders, `ordinal` (1-based position in the document,
  source order, counted before any drop) for the other three, which have no row id.
- Each version of a form has its own `id_documento`; `versao` counts per company
  and `data_referencia`. The ZIP holds only the newest version, so older stored
  versions stay as history. A stored document that a read neither carries (rows
  all invalid count as absent) nor supersedes with a higher `versao` for the same
  company and reference date keeps its rows, and the slice fails with an `error`
  audit row naming it. A row whose document key does not parse stops every prune
  of that read, and refuses the read outright in the three ordinal tables.
- A document whose every row is valid replaces its stored rows. A document with
  any dropped row is only upserted, so a stored row whose new version was
  rejected is never deleted. Upsert and delete commit in one transaction.
- Every mapped column must be in the header. A placeholder in a number or date
  column drops the row. Pay, related-party and director files use literal
  quotes (`quote_none`, #1486). A leading quote used to consume later rows
  and could shift ordinals. Shareholder parsing is unchanged. The fetcher
  flags rows whose width differs from the header. The ingest counts and
  drops them and refuses a file with reference dates in another year.
  For a replay, compare complete document versions and their ordinals.
  A partial read cannot repair an existing ordinal document.
- CPF is stored, by owner decision (2026-12-18, #1470); birth date is not: the
  directors' `Data_Nascimento` is not mapped and no table has a column for it.
  The directors' `CPF` goes to `cpf`. A shareholder, related-party or
  representative document is split by person type: a `PJ` cell with 14 digits
  and valid check digits goes to its `cnpj_*` column, a `PF` cell with 11 digits
  and valid check digits (only `.`, `-` and spaces stripped) to its `cpf_*`
  column (migration 111, `text`, never padded). Anything else is NULL and
  counted: 900 to 1,200 PJ cells a year in 2023-2025 hold placeholder or foreign
  numbers such as `00.000.000/0000-00`. Measured 2026-12-18 on the PF and
  director cells: 2025 stores 8,742 director, 9,840 shareholder, 30
  related-shareholder and 1,185 representative CPFs and drops 36 (all
  `00.000.000/0000-00` filed under PF); 2020 drops 42 placeholders
  (`000.000.000-00`) and 48 related-party cells, 47 of them 11 digits with bad
  check digits (27 distinct values, 17 companies), and stores 182 related-party
  CPFs; 2012 drops 55 placeholders. The 2012 and 2025 related-party files carry
  no person type or document. Free text is stored as published. Rows stored before #1470 get
  their CPFs only when their year is read again; the daily run reads the current
  and the previous year.
- `saldo_existente`, `montante_interesse_parte_relacionada` and `taxa_juros` are
  free text in the source ("R$ 1.234,56", "100% CDI") and stay text. Pay rows
  repeat the company total in `total_remuneracao`; exact repeat rows are kept.

### Committees, pay detail and management ties (#1471)

Seven more members of the same ZIP, same ingest and same rules, migration 112, all
keyed on the document plus `ordinal` (none has a row id): `cvm_fre_membro_comite`,
`cvm_fre_remuneracao_maxima_minima_media`, `cvm_fre_relacao_familiar` and
`cvm_fre_relacao_subordinacao` from 2010; `cvm_fre_remuneracao_variavel`,
`cvm_fre_remuneracao_acao` and `cvm_fre_acao_entregue` from 2023 (`FIRST_YEAR` in
the field map: earlier archives do not have the member, so no slice is planned).
Checked 2026-12-24 on every archive, 2010 to 2026:

- They are read with `quote_none`. The source does not quote its cells, and under
  default CSV quoting a cell that opens with a lone quote swallows the rows after
  it: `relacao_familiar` 2020-2022 lost 1,071 of 3,851 rows that way, `membro_comite`
  2025 lost 15. With it, all 306,189 rows have the header's field count and none is
  dropped. Quotes stay in the text as filed.
- CPF is stored, birth date is not (`membro_comite` has `Data_Nascimento`, not
  mapped). A CPF cell that is no CPF (passport and foreign numbers, 14 digits, bad
  check digits) is NULL and counted. The two `cnpj_emissor*` columns of
  `relacao_familiar` have no person type and take a valid CNPJ only.
- Pay member counts are annual averages with decimals, so `NUMERIC`.

### Stakes, share classes, foreign issues and holders (#1472)

Eight more members of the same ZIP, same ingest and same rules, migration 113.
`cvm_fre_participacao_sociedade` is keyed on the document plus `id_sociedade`, which
never repeats; the others end in `ordinal`. From 2010: that one,
`cvm_fre_posicao_acionaria_classe_acao`, `cvm_fre_capital_social_classe_acao`,
`cvm_fre_capital_social_titulo_conversivel` and
`cvm_fre_distribuicao_capital_classe_acao`; `cvm_fre_titulo_exterior` from 2016,
`cvm_fre_titular_valor_mobiliario` from 2018 (one row that year) and
`cvm_fre_mercado_estrangeiro` from 2019. Checked 2026-12-24 on every archive:

- Read with `quote_none`, all 148,675 rows have the header's field count and none is
  dropped. Default quoting loses 72 stakes of 2019.
- `cnpj_sociedade` takes a valid CNPJ only: 3,077 cells of zeros, 83 with bad check
  digits and 22 of another shape ("NA", 11 digits) are NULL and counted. From 2023 only
  the name, the CNPJ and the stake are filed, but for 42 rows of 2023.
- `id_acionista` (classes) names a row of `cvm_fre_posicao_acionaria`; 2,700 of 54,070
  have none in the source. `id_capital_social` always matches `cia_fre_capital`, where
  the id is text: cast it to join.
- `cvm_fre_titulo_exterior` has no currency column; the filer chooses the currency, so
  never sum `valor_nominal` or `saldo_devedor`. `percentual` in
  `cvm_fre_mercado_estrangeiro` holds a quantity in some rows.
- `cvm_fre_titular_valor_mobiliario` holds counts, no names. `qt_investidor` has no
  description in the source dictionary and is not the sum of the other two.

### Filing index, auditors and signatories (#1473)

Migration 114, same ZIP, ingest and rules: `cvm_fre_documento` (the unsuffixed
member `fre_cia_aberta_<year>.csv`, config key `fre_documento`), keyed on the
document; `cvm_fre_auditor`, on the document plus `id_auditor`;
`cvm_fre_responsavel`, on the document plus `ordinal`. All from 2010, read with
`quote_none`. Auditor CPFs go to `cpf_auditor`.

- `data_referencia` is the date the form refers to; `data_recebimento`
  (`DT_RECEB`) is the day CVM received that version. NULL means unknown.
- The index lists every version. The other members hold only the newest one.
  For a past date, pick the version from the index (`filings_as_of` in
  `src/pipeline/fre_filings.py`), then read the member rows of that exact
  `(cnpj, id_documento, versao)`. If a version and receipt day tie across IDs,
  keep all tied IDs and withhold selection. No rows means the content is unknown: never
  use the newest version in its place. History of superseded content starts
  with what SILO's own reads stored.
- Reconciled 2026-12-25 on the 2010-2026 archives (`python -m
  src.pipeline.fre_filings --year Y` does one year): 73,942 filings, none
  without a receipt date; 5 missing version numbers in 4 company-dates; 9
  versions filed twice under two ids; 19,897 auditor and 19,982 signatory rows,
  none dropped, every document joined to the index. 34 newest versions have no
  auditor row and 5 no signatory row. 62,545 superseded versions have no rows
  in either member.

## ITR / DFP parecer: auditor's report and statements (#1512)

`cia_parecer` (migration 115, landing table), member `parecer` of the DFP ZIP
(2010 on) and the ITR ZIP (2011 on). Slices `dfp_parecer` / `itr_parecer`
(`src/pipeline/ingest_parecer.py`): the current and previous year daily, older
years by backfill (owner step).

- Read with `quote_none`. The source never quotes a field, and default quoting
  keeps the record count while it removes literal quotes from 111 records.
- No row id, and (document, `tp_relat`, `tp_parecer_decl`, `num_item`) repeats
  (individual and consolidated texts under one item). The key ends in
  `ordinal`, the row's position within `(cnpj_cia, doc_type, dt_refer, versao)`.
- One text item holds at most 8,000 characters and no line breaks. Join a long
  report in `ordinal` order, not by `num_item` alone.
- Measured 2026-12-27 on all 33 archives: 149,282 rows, none dropped, 264 MB
  loaded into a local PostgreSQL 16 with its indexes.

## FRE workforce and management diversity (#1512, group B)

Migration 122, eleven landing tables `cvm_fre_<member>` (2023 on), one slice each
(`src/pipeline/ingest_fre_workforce.py`): `administrador_declaracao_genero`,
`administrador_declaracao_raca` and `administrador_pcd` per management body;
`empregado_local_*` per region; `empregado_posicao_*` and `empregado_pcd` per
leadership position. Same keys and rules as the governance members, plus: a row
with a negative count is dropped and counted.

- An empty count is NULL, not zero (PCD members). `nao_aplicavel` is the
  source's `S` / `N`.
- Source files spell the PCD members `administrador_PCD` and `empregado_PCD`.
- `python -m src.pipeline.fre_filings` does not reconcile these members.
- Measured 2026-12-29 on the 2023 to 2026 archives: 91,407 rows, parsed rows
  equal to source lines in every member and year, none dropped, no quote
  character, about 21 MB in a local PostgreSQL 16 with indexes.

## FRE historical members (#1512, group A)

Migration 126, 25 landing tables `cvm_fre_<member>` for the members of the yearly
FRE ZIP that ended before the current archives. Members, columns and keys are one
table: `src/parsers/field_maps/cia_fre_historical.py`; the load is
`src/pipeline/ingest_fre_historical.py`.

- Years: 2010 to 2023 for 20 members. `grupo_economico_reestruturacao` and
  `valor_mobiliario_tesouraria_ultimo_exercicio` end in 2016;
  `capital_social_{aumento,desdobramento,reducao}_classe_acao` end in 2022. 2023
  holds only the few forms filed in the old layout (1,435 rows in all).
- Backfill only (`entity=cia_aberta`, `cia_fre_only`, 2010 to 2023: an owner
  step). A year after a member's last one has no slice, and the backfill logs it.
  The daily run has no slice for them.
- Row keys: a natural key where the source has one (checked on every row of every
  archive), else `ordinal`. Rows that share or miss a natural key are all refused,
  and the slice ends in `error` with the count.
- Repeated lines are source rows and are kept in the `ordinal` tables (for example
  12,493 in `ativo_imobilizado`, 6,514 in `ativo_intangivel`): deduplicate before
  you count assets.
- Values are as filed, with impossible dates (9999-12-31, 2917-04-28) and negative
  amounts among them. Quote characters are text of the cell.
- `cvm_fre_auditor_responsavel` stores the name and the CPF (`text`, valid check
  digits only) of the technical partner. Address, phone, fax and e-mail are not stored.
- `python -m src.pipeline.fre_filings` does not reconcile these members.
- Measured 2026-12-29 on the 2010 to 2023 archives: 944,732 rows, parsed rows equal
  to source lines in all 333 slices, none dropped, five invalid CPFs set to NULL,
  395 MB in a local PostgreSQL 16 with indexes (161 MB of it `ativo_intangivel`).

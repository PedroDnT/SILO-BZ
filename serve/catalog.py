"""Machine-readable map of the Silo read API for agents.

The primitive is a panel: (id, date, metric, value). An agent should:
  1. POST /rest/v1/rpc/catalog (once, cache it)
  2. POST /rest/v1/rpc/lookup to resolve ids
  3. POST /rest/v1/rpc/panel with those ids and a subset of catalog metrics
  4. reduce in the notebook (corr, rank, OLS, …) — not over HTTP

reduce_panel / pearson stay in this module for tests and notebooks.
They are not routes.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from serve.cotahist_reference import cotahist_reference

__all__ = [
    "CATALOG_VERSION",
    "CONSTRAINTS",
    "LIMITS",
    "METRICS",
    "RESEARCH",
    "SCREENS",
    "catalog_payload",
    "tool_specs",
]

# v43: the research universe (docs/planning/RESEARCH_SEAM.md §4, #411), in
# 28_api_research.sql. api.research_universe — one row per ticker+ISIN pair of
# listed shares and units traded on the B3 cash market since 2019-01-02;
# membership by the ISIN's own instrument code (ACN; CDA / UNT with a ticker
# ending 11), so subscription receipts are out. The ISIN is the identity, a
# rename is a new row, and cnpj_basis says how the company link was made.
# Served from a view rebuilt daily, so last_observed lags by up to a day.
# Raise-only; capped count forty-three -> forty-four.
# v42: the Brazilian rate curve (INSTRUMENTS.md phases B and C, OPEN_ITEMS
# B8), in 27_api_rates.sql over migration 48's landing tables.
# api.future_curve — every outright DI1 contract on one B3 session, nearest
# maturity first (B3 Price Report, from 2018-01-02); api.future_series — one
# contract through time. DI1 is quoted in rate, so the quote columns are
# % a.a.; contract_month (from B3's month letters) is the one derived column.
# api.curve — one B3 reference curve (PRE, DOC, DPL; TaxaSwap, from
# 2008-01-02) on one session, every vertex, rate_basis on every row (DOC is
# linear 360); api.curve_history — one of B3's FIXED vertices through time,
# never an interpolation. The long end of every curve is B3's extrapolation,
# and the comments say so. coverage() gains di_futures and reference_curves.
# All four raise-only; capped count thirty-nine -> forty-three.
# v41: api.fund_holdings / api.fund_debentures stop trimming. Until v40 they
# were tiered 500 anonymous / 5000 signed in and cut the result SILENTLY at
# that ceiling with a 200 — the last two functions that did, and the MCP
# (always anonymous) passed the short answer on as whole. They are raise-only
# on the 1000-row page now, like the FIDC trio since v34: p_limit is an
# explicit newest-first head (1..1000; NULL or above one page = the whole
# window, served whole or refused; < 1 = 22023). Their *_rows tier ceilings
# leave limits.tiers. Capped count thirty-seven -> thirty-nine.
# v40: what a restatement changed (backlog B4, docs/planning/DOCUMENTS.md),
# in 24_api_fnet.sql over the diff tables of migration 46. New
# api.fund_restatement_diff — one row per field a re-filed document changed,
# for the documents SILO has diffed (the FIDC informe mensal, delivered from
# 2026 on): field_path (repeated blocks by declared key, else by position,
# match_basis says which), old / new text as printed, old_num / new_num /
# delta on numeric leaves only, both versions' source_url; needs p_cnpj or
# p_fnet_id; raise-only. api.fund_restatements gains n_fields_changed and
# diff_status, for THIS pair only (NULL = not diffed). Capped count
# thirty-six -> thirty-seven.
# v39: three more held datasets reach the API, in 19_api_contract.sql (#295).
# api.financial_statement_history — raw CIA account lines across every stored
# filing version for one required statement and company id (financials stays
# latest-version only). api.fii_property_history — one FII's property rows
# (cvm_fii_imovel) by exact CNPJ and reference-date window; row_hash names a
# source row, not a durable asset. api.focus_expectations — the weekly Focus
# path (bacen_expectativas) for one endpoint and required horizon. All three
# refuse above one page; capped count thirty-three -> thirty-six.
# v38: three held-but-unserved datasets reach the API (DATA_INVENTORY.md §3,
# wave 3), in 26_api_events_macro.sql. api.company_events — a listed
# company's IPE filings (cia_event), one row per protocol at its newest
# version, text as filed, source_url = CVM's RAD link, the company resolved by
# api.company_ref exactly as api.financials resolves p_id (FCA map / CNPJ /
# CVM code, never a name); history from 2015 and incomplete, because filings
# CVM published without a protocol number are not held. api.macro_series —
# the nine non-inflation SGS series (SELIC target and daily, CDI, IGP-M, INPC,
# old-rule poupança, SGS BRL/USD and BRL/EUR, monthly GDP), registry mirrored
# from SGS_SERIES minus INFLATION_SERIES, unit and frequency on every row, the
# IPCA codes refused with a pointer to api.inflation. api.ptax — PTAX compra /
# venda per currency and day as published (the Fechamento bulletin for a
# completed day, measured). Nothing derived. coverage() gains company_events,
# macro_series and ptax rows; capped count thirty -> thirty-three.
# v37: three FILING-BEHAVIOUR screens (25_api_filing_screens.sql), signals
# not verdicts like the seven in 23, but native functions rather than wrappers
# because no dashboard page runs them. api.screen_restatements — funds whose
# FNET re-filings (versao > 1; RE voluntary vs RC CVM-required) in a trailing
# delivery window cross a count AND a rate threshold, fund identity by
# cnpjFundo link only. api.screen_late_filers — FII / FIDC monthly informes
# whose first FNET delivery came p_min_days_late or more days after the
# deadline RESOLUÇÃO CVM 175 states (Anexo Normativo II art. 27, III for FIDC;
# Anexo Normativo III art. 36, I for FII: 15 days after month end), measured
# only from the first full month after each family's adaptation deadline
# (2024-12 FIDC, 2025-07 FII); lag and days past the cited deadline are served,
# the citation rides on every row. api.screen_silent_filers — funds the CVM
# registry still lists as active whose last periodic informe in CVM's own
# tables (dim_fund) is N complete months behind latest_complete_period, with
# the newest FNET delivery as context. Late and silent are two screens, not
# one: different sources (FNET vs CVM's deep history), grains and failure
# modes. Capped count twenty-seven -> thirty.
# v36: company_financials.net_income is keyed on the FILED LABEL, like
# income_statements (register item 2, option 2, owner's call 2026-09-25). A
# behaviour change: 282 bank-B statements that read NULL (no 3.11) now carry
# net income from 3.09's net-income label, and insurers get 3.13 (net income)
# instead of 3.11 (continuing operations). No code fallback is added.
# v35: api.balance_sheets and api.cash_flow_statements — the other two
# statements as PERIODS, on the income_statements design (FINANCIALS_API.md §8
# step 2). Fields keyed on the as-filed label, measured first (FY2024, con,
# annual): equity sits on 2.03 / 2.07 / 2.08 across the industrial [450], bank A
# [10] and bank B [7] charts. Where one label is filed twice in a filing —
# `Empréstimos e Financiamentos` under both current and non-current liabilities —
# the parent's LABEL disambiguates; no code is consulted. Banks file no
# current/non-current split and no debt line, so those fields are NULL for them.
# Cash flows map only the section totals and the cash reconciliation (6.01 –
# 6.05.02, uniform across charts); capex and dividends are free text per filer
# (20+ spellings of capex alone) and are deliberately NOT fields. `method` says
# direct (DFC_MD) or indirect (DFC_MI).
# v34: two owner-approved changes (plans 2e and 1c). (a) fidc_cedentes,
# fidc_sacados and fidc_portfolio stop TRIMMING SILENTLY at the tier ceiling
# (500 anonymous / 5,000 signed in) and become raise-only on the one 1000-row
# page like fidc_tranches: their `*_rows` tier ceilings leave limits.tiers,
# they join limits.page.raise_only, and the capped count goes twenty-two ->
# twenty-five. p_limit stays, as an EXPLICIT newest-first head (1..1000). The
# 22023 from api.assert_row_cap now says WHY (one 1000-row page; SILO never
# returns a silently truncated result) and HOW for that function, in the
# message and again as DETAIL / HINT. (b) Lineage: cvm_ingest_log gains
# git_sha (GITHUB_SHA, NULL when unset — never invented) and parser_version
# (src.pipeline.ingest_log.PARSER_VERSION), migration 44; coverage() gains a
# typed landed_git_sha column — the commit of the very run that set landed_at,
# i.e. which code produced this data.
# v33: the FNET document register reaches the API (backlog B1, plan item 1b).
# Two functions in 24_api_fnet.sql over fnet_document / fnet_document_filter
# (migration 42): api.fund_documents — every B3 Fundos.NET document LINKED to
# one fund (FNET rows carry no CNPJ; the link is "FNET returned this id for
# cnpjFundo = X" from the fortnightly sweep, never the fund name), newest
# delivery first, with FNET's own download link as source_url; and
# api.fund_restatements — every document with versao > 1 (modalidade RE / RC as
# published), one event per fund link. Select a predecessor by a stated
# group key (cnpj link, categoria, tipo_documento, especie, reference_raw),
# because FNET links no versions. See v104 for the current strict order.
# Unlinked documents are served
# with cnpj NULL and never paired. Both raise_only. coverage() gains an
# fnet_documents row keyed on the delivery day.
# v31: the forensic screens reach the API (COMPETITIVE_GAPS.md §7 B3). Seven
# api.screen_* functions (23_api_screens.sql) wrap the public screens the
# dashboard already reads (15_fraud_screens.sql) — zombie_growth,
# captive_vehicles, evergreen_aging, overdue_securit, dormant_funds,
# dormant_trend, delinquency_drivers — one definition, called, never restated.
# SIGNALS, NOT VERDICTS: every row carries `screen` and `params` (the arguments
# it was evaluated with), `screens` below says what each one measures and what
# else produces the same pattern, and nothing is scored or rated. Defaults are
# the dashboard's own calls; out-of-range thresholds raise 22023; more than
# one page raises 22023 (raise_only). The public screens lost their
# GRANT EXECUTE to anon/authenticated in the same change — the wrappers are
# the only client door.
# v32: the FIDC structure tabs reach the API (backlog B3). Two functions over
# tables /fidc has read since the start and no caller could reach:
# api.fidc_tranches — one row per (fund, month, tranche) from informe tabs
# X_2/X_3/X_6, quotas, quota value, the month's return and PROMISED vs
# REALISED performance as filed, with the tranche's tab X_4 operations as a
# `flows` array keyed by CVM's own TP_OPER label (free text whose vocabulary
# has drifted, so it is never bucketed into subscription / redemption
# columns that could silently drop a label); and api.fidc_aging — tab VI
# long, to_maturity and overdue ladders in ten day-bands plus CVM's FILED
# overdue total, which is not a sum of the bands. Both refuse over one page
# (limits.page.raise_only), derive nothing, and carry the honest limit on
# their coverage() rows: HISTORY BEGINS IN 2025, because CVM's HIST archive
# publishes no equivalent member — an upstream limit, not a backfill gap.
# v30: inflation. Two functions, two sources, one derived number each.
# api.inflation serves BACEN's SGS long — IPCA, IPCA-15, BACEN's own 12-month
# accumulation (13522), the five BCB cores (MS, MA, EX0, EX2, DP), the
# monitorados / livres, comercializáveis / não, duráveis / semi / não / serviços
# splits, the diffusion index and IBGE's nine expenditure groups — as monthly
# changes in percent AS PUBLISHED, plus acc_12m: the trailing twelve chained,
# NULL unless all twelve are present and consecutive (measured: it reproduces
# 13522 exactly, 4.22 for 2026-08). api.inflation_items serves IBGE SIDRA's
# item tree (1419 from 2012-01, 7060 from 2020-01): weight, monthly / YTD /
# 12-month change per node as published, plus contribution = weight × change
# / 100 in percentage points. THE SGS GROUP CODES ARE NOT IN IBGE'S ORDER
# (1640 Comunicação, 1641 Saúde, 1642 Despesas pessoais, 1643 Educação),
# matched value for value against SIDRA on three months; the EX1/EX3/P55
# cores are absent because BACEN's catalogue does not name their codes. No
# panel arm: these rows carry no id.
# v29: api.income_statements — the income statement as a PERIOD (one row, named
# fields) rather than as lines, the shape docs.financialdatasets.ai uses. The
# fields are keyed on the AS-FILED LABEL, not on cd_conta and not on setor,
# because CVM ships FOUR DRE charts and the same code is a different concept
# across them. Measured (FY2024, con, annual): net income sits on 3.11 for the
# industrial [448] and bank A [10] charts, on 3.09 for bank B [7] which files no
# 3.11 at all, and on 3.13 for the insurer chart [2] whose 3.11 is the
# continuing-operations line. Three codes, one pair of labels. So label-keying is
# not merely safer than code-keying, it is strictly MORE COMPLETE: it resolves
# net income for the 282 statements company_financials must return NULL for.
# `de` vs `da` Intermediação is NOT normalised — it separates two charts with
# different layouts. A concept a chart does not file reads NULL (operating_income
# is industrial-only). `chart` names the layout; net_income_controlling /
# _noncontrolling carry the attribution split that per-share figures are built on.
# v28: two changes to the listed-company financials, one of them a BEHAVIOUR
# change. (1) `setor` and `segmento` now ship on every financials and
# company_financials row, appended so nothing positional moves. They are a
# PARTITION KEY, not a label: CVM's chart of accounts is sector-specific, so
# 3.01 is sales for an industrial filer and intermediation income for a bank,
# and any median, rank or percentile computed across sectors on one account
# code ranks two different quantities. (2) company_financials.net_income is
# conta 3.11 ONLY — the COALESCE to 3.09 behind it is GONE. 3.09 is profit
# BEFORE statutory profit-sharing (3.10), so it was never net income; measured
# across the whole table, 282 of 50,439 DRE statements (0.56%) have no 3.11 and
# those now read NULL instead of silently reporting a pre-participations
# figure. Callers who want that figure read 3.09/3.10/3.11 from financials.
# Not exposed, deliberately: escala_moeda. cia_account.vl_conta is already
# multiplied to absolute reais at ingest, so publishing the filed scale would
# invite a caller to apply it twice. Every value in these functions is reais.
# 15: api.universe dropped at the owner's request — removed from the contract,
# the /v1 route, the SDK and the tool specs, and DROPped in production by
# migration 31. Cash and fund ids are still discoverable through lookup and the
# funds/quotes views. Option and termo codnegs are NOT: option_chain needs a
# 3-character prefix, so there is no longer any way to browse that namespace
# cold. That is a deliberate reduction in surface, not an oversight.
# 14: the documented row cap was unreachable and the real one was silent.
# PostgREST caps EVERY response at 1000 rows (db-max-rows) and keeps the OLDEST,
# so a panel for PETR4 from 2019 returned 1000 rows ending 2023-01-09 with a 200
# — a truncated series that reads as a complete one. The cap+1 sentinel this
# catalog told agents to check (100001/5001) can never fire behind that ceiling.
# Content-Range is the only real signal, and Range paging does NOT work on RPC
# (page 2 returns page 1); both are now stated. Found by an independent audit of
# the live deployment, reproduced 2026-08-28.
# 13: price is the default and the catalog now says so, machine-readably —
# panel already defaulted to close+nav, but an agent that cannot see a default
# asks for every metric instead.
# 12: instrument typing v3 — index / right / bonus split out of the residual
# cash_security bucket (measured: its top members by volume were subscription
# rights and bonus rights, not debt), and an ETF keeps its subtype across the
# board-code change B3 made in late 2019.
# 11: the catalog described only the local /v1 adapter while the deployed
# surface is PostgREST — an agent following it issued the wrong verb and, worse,
# believed an over-cap panel answers 400 when PostgREST returns cap+1 rows with
# a 200. Both surfaces are now named, the cap constraint explains the sentinel,
# and the postgrest section carries the core contract (panel/lookup/coverage/
# funds/quotes), not just the typed-cash extras. (universe was part of that
# set until v15 dropped it.)
# 10: close_unit — close divided by the published quotation factor, so price
# levels are comparable across papers quoted per lot; raw close untouched.
# 9: lookup company rows carry `tickers` — CVM's published FCA
# valores-mobiliários CNPJ↔ticker map (cia_ticker / vw_company_ticker),
# replacing the old "not joined here" stance: the join is published, not
# inferred.
# 8: honest default windows — with no explicit `to`, fund metrics clamp to
# each family's latest COMPLETE period (mv_period_completeness) instead of
# serving a partially-filed trailing month; coverage() adds complete_through
# and per-family rows; close_return gains session-adjacency and
# quotation-factor guards; postgrest endpoints split into their own section.
# 7: option rows resolve underlying_ticker via the published ISIN mapping;
# fund_quotas carry fund_type (etf/fii/fidc/fiagro from CODBDI); equities carry
# share_class/governance_segment from ESPECI; exercise (tpmerc 012/013) and
# auction (017) events get their own endpoints.
# 6: one endpoint per cash instrument type, each carrying both lot sizes.
# 5: main's typed cash asset classes (4) merged with the option/termo id_types
# and list-valued id_type this branch introduced (3).
# 22: GitHub is the only sign-in provider. The catalog said "GitHub or Google";
# Google was never enabled in Supabase Auth, so the sign-in page offered a
# button that failed on click and the machine-readable how_to_sign_in sent
# agents to a provider that does not exist. Prose corrected, button removed.
# Also: api.fund_holdings had been missing from the postgrest endpoint map since
# v17 (only its tier row was listed), so an agent caching the catalog could not
# discover holdings. Added.
# 21: api.fund_debentures — CDA block 6, the fund → corporate-credit edge.
# Not a third p_kind of fund_holdings: a debenture has no CD_ATIVO and its
# identity is (issuer, maturity, rate structure), so it gets a shape that
# carries them. The issuer is reached by its own filed CPF/CNPJ, or — for a
# listed company — by ticker/CVM code through the published FCA map;
# issuer_tickers carries the listed codes back. Tiered 500 / 5000 like
# fund_holdings.
# 20: api.anbima_classes — the ANBIMA Boletim de Fundos class series (AUM, net
# flows, returns, fund counts per class / type / industry total) reach the API
# as the industry aggregates they are: no id, no panel arm, no fund↔class join
# (CVM's `classe` is not ANBIMA's taxonomy). coverage() gains an
# `anbima_classes` row with as_of = complete_through — a published edition is
# complete by construction.
# 19: `limits` — every ceiling in one machine-readable block. The numbers were
# already in the contract, but scattered across prose constraints, the agents
# page and the SDK README, and an agent that has to parse "3 ids anonymous,
# 50 signed in" out of a sentence will get one of them wrong. rows_per_response
# (server-wide 1000, with how to detect and what pages), the functions' own
# unreachable LIMIT sentinels (named so nobody waits for them), and the per-tier
# ceilings — read from the same SQL a lockstep test pins them to.
# 18: listed-company financial statements reach the API. api.financials
# serves the statement lines long (one row per account, carrying doc_type,
# statement, scope, the ÚLTIMO/restatement choice as `version`, and the
# dt_ini_exerc span as `period_months`); api.company_financials serves the
# headline lines wide with margin and ROE. Both resolve a B3 ticker to the
# company through CVM's published FCA map, so `panel('PETR4', close)` and
# `financials('PETR4')` take the same id. coverage() gains a `financials`
# row. No panel arm yet: an ITR files a 3-month AND a year-to-date figure
# under one date and the panel is 1-D per (id, date, metric), so choosing a
# span silently is exactly the fabricated number this contract forbids.
# v23: honest nulls per family, and the one regime break in the fund
# series. `applicability` says which fund_nav / panel columns each family
# actually files into fact_fund_monthly, so a null OUTSIDE that list reads
# as not-applicable (the fact table sets it NULL by construction) rather
# than as missing data; the `quotaholders` metric drops fidc/fip/fiagro,
# where it was never served. `regime_breaks` records that FIDC
# `delinquency` is null on every row through 2024-12 (CVM's pre-2025 tab
# II/III monthly file carried no delinquency field) and filed on every row
# from 2025-01 (tab IV + VI): a series that changes meaning mid-stream must
# not be chain-linked through the boundary. coverage() gains a `notes`
# column carrying the same boundary on the funds_fidc row.
# v26: the REST of the contract refuses instead of trimming. The seven series
# and statement functions (quote_history, fund_nav, option_history,
# termo_history, financials, company_financials, anbima_classes) join the panel
# on one 1000-row page and raise 22023 above it; quote_history and fund_nav
# also take a p_after date cursor, and fund_nav's paging REQUIRES p_entity_type
# because its cursor is a bare period and a CNPJ can file under two families in
# one month. The unreachable 5001 sentinel leaves the contract with
# limits.sql_sentinel. coverage() gains newest_period and landed_at and bounds
# as_of by today (funds.as_of read 2026-12-31 in production on 2026-09-16,
# because FIP is keyed to 31-December). New api.metric_coverage() publishes the
# filed span of every (family, metric) pair, measured rather than declared.
# v25: the FIDC concentration tabs reach the API. Three functions —
# fidc_cedentes (tab I, the fund → named-originator edge, by fund or by
# cedente CPF/CNPJ/ticker, cedente_tickers from the FCA map like
# fund_debentures.issuer_tickers), fidc_sacados (tab VIII, the 25 largest
# debtors as anonymized ranks, as filed), fidc_portfolio (tab II sector
# hierarchy and tab X SCR grade ladders, long: kind/code/parent/item/value) —
# and three fidc panel metrics: receivables (tab II portfolio total),
# sacado_top1 and sacado_top25 (the rank-1 exposure and the sum of the filed
# ranks). A concentration ratio is a notebook division of two of them, not a
# served number. `applicability` gains a fidc_concentration block so the
# per-metric family list stays pinned to a source; coverage() gains
# fidc_cedentes / fidc_sacados / fidc_sectors / fidc_scr rows whose notes
# carry the start months (cedente slots from 2019-11, tab X from 2023-10).
# v27: the B3 securities-lending and investor-flow group reaches the catalog.
# Five views were GRANTed to anon/authenticated by the #235/#240-#245 work and
# have been answering on the publishable key ever since, but they were in no
# catalog, no docs page and no SDK method — so an agent following this
# contract's own catalog-first instruction could not discover them, and the
# only way to find them was to already know their names. Registered in
# `postgrest` (short_interest, short_interest_by_sector, investor_flow,
# lending_trades, lending_participants) with coverage() rows so freshness
# reports them like every other dataset. Three constraints come with them,
# because each one is a way to be confidently wrong: the RATCHET (B3 keeps ~21
# business days and publishes no archive, so history starts at first capture
# and cannot be bought), FLOAT_BASIS (pct_float is two different metrics and
# they are never comparable), and BROKERAGES (doador/tomador are the
# intermediary, not the owner — ~75% of trades are a broker crossing its own
# clients). investor_flow's first-difference semantics join the same list.
# Also: the `examples` were written as GET /v1/panel — the local Flask adapter
# that this same catalog's `agent` string calls "not necessarily deployed" —
# so an agent copying them verbatim against the hosted surface got a 404 from
# the one section meant to be copyable. They are POST /rest/v1/rpc/panel now.
# v24: the panel REFUSES instead of trimming. More than 1000 rows now raises
# 22023 unless the caller pages with p_after ('' = first page, then the last
# row's 'date|id|metric|asset_class'); the unreachable 100001 sentinel leaves
# the contract (limits.page replaces limits.sql_sentinel.panel). The grain is
# stated as (id, asset_class, date, metric) and p_entity_type narrows the fund
# arms to one family. Universe mode (p_ids empty + p_entity_type, optional
# p_min_nav / p_min_months) walks a whole family for signed-in callers.
# v44: quote_history gains close_price_adjusted (continuous across splits,
# groupings and bonus shares, anchored to the latest session, NULL with a
# reason until the issuer's events are proven swept) and close_total_return
# (NULL with a reason until the cash history is backfilled), #417 / #413.
# v45: the benchmark index (docs/planning/RESEARCH_SEAM.md §5, #412 / #415), in
# 29_api_index.sql over migration 55's b3_index_level. api.index_history serves
# the daily levels of a B3-published index AS PUBLISHED (IBOV from 1968), by
# index code only: a ticker, BOVA11 and IBOV11 included, raises 22023. The
# series is not adjusted and divisor_step marks the eleven sessions on which B3
# re-scaled it. Pages with p_after like quote_history; paged count three -> four,
# capped count forty-four -> forty-five. api.coverage() gains an index_history
# row with the depth of each index in its notes.
# v46: quote_history's close_total_return is served (#418). It is the
# price-adjusted close divided by the product of (1 + cash / ex-session close)
# over the distributions that went ex after the session, from migration 56's
# mv_b3_cash_event: DIVIDENDO, JRS CAP PROPRIO (gross), RENDIMENTO and REST CAP
# DIN from B3's full cash history, resolved to an ISIN only where the published
# pre-ex close agrees with the tape. NULL with a reason where a distribution
# cannot be valued (no proven ISIN for that issuer's class, listed by B3's
# supplement and missing from the history, no ex-date close within 7 days) or
# the ISIN has no resolved distribution at all. No new function and no new
# column: the version moves because the published meaning of a column did.
# v47: the five latest-version fundamentals functions (financials,
# company_financials, income_statements, balance_sheets, cash_flow_statements)
# gain a trailing p_as_of DATE DEFAULT NULL (#414). NULL keeps today's meaning,
# now labelled not point-in-time. A date T reads only documents CVM had
# received before T (cia_filing.dt_receb < T), keeps the highest remaining
# version of each, and drops a document with no header. The shared internal
# api.cia_statement_rows carries it. No new function and no new column.
# v48: the research price contract (#410). quote_history returns one JSON
# object per session holding only the selected fields (p_fields); the default
# is ticker, trade_date, close_adj, and the raw close, OHLC and volume are an
# explicit selection. close_price_adjusted becomes close_adj and is never NULL
# in disguise: a window it cannot adjust (outside shares/units, issuer events
# not proven swept, an unsupported, unreadable or ambiguous event) is refused
# with ticker, period and cause. close_total_return (v46) becomes a selectable
# field with its reason, same meaning. The series follows the ISIN across boards (ETER3 had lost 1,396
# sessions to the latest-board default); an unknown ticker, a window outside
# the coverage, a second ISIN in the window or two rows on one session refuse.
# data_revision identifies the data behind a response. The panel defaults to
# close_adj for shares and units (new metric), close for other tickers.
# v49: the benchmark-index constraint no longer says IBOV11 "prints on expiry days
# only". It did through 2024 (12 prints a year), printed weekly in 2025 and has
# printed on nearly every session since December 2025 (181 of 187 sessions of
# 2026). None of those prints equals the official close (mean difference 0.18%,
# up to 1.07%), so the rule stands: index_history takes an index code and
# refuses IBOV11, which is a settlement index, not the benchmark. A description
# fixed, no behaviour changed.
# v50: panel's close_return is NULL on a session whose price comparison crosses a
# share-count event (DESDOBRAMENTO, GRUPAMENTO, BONIFICACAO), #396 step 1: the
# raw close read a split as a return (BBAS3's 2:1 split, 56.46 -> 27.91, served
# -50.57%). It is the raw-close return with that session nulled, not an adjusted
# return. Behaviour and descriptions change; no signature or column does.
# v51: the portfolio-diagnosis reads (map #510, docs/reference/research/
# portfolio-diagnosis-phase0.md), in 31_api_portfolio.sql. api.portfolio_resolve
# turns statement lines (name, optional CNPJ, optional quota and its date) into
# scored candidate funds over the WHOLE name history (CDA DENOM_SOCIAL since
# 2005 plus the registry), tie-broken by the quota on its date and flagged
# ambiguous rather than picked; api.portfolio_fees puts the DISCLOSED fee
# (lamina, else cad_fi, one source and date per fund, NULL is not zero) beside a
# separate balancete ESTIMATE with the fiscal-year reset handled;
# api.portfolio_lookthrough follows CDA block 2 recursively (CYCLE guard, depth
# cap) down to the assets of blocks 1, 4 and 6 with weights over the root's NAV.
# All three raise-only, anon-callable; capped count forty-five -> forty-eight.
# v52: api.portfolio_fees reads the disclosed fee from the CVM Extrato das
# Informacoes FIRST (cvm_fi_extrato, migration 66: a fee for 84.3% of the active FI
# funds against 15.9% for the lamina), then the lamina, then cad_fi, one source and
# date per fund, named in the new disclosed_origin (extrato | lamina | cad_fi). The
# owner's reading rules on the single administration fee: a filed 0 comes back as 0
# with filed_zero TRUE, a value above 5 is withheld (disclosed_taxa_adm NULL,
# implausible_filed TRUE, the value in taxa_adm_filed_raw). 25 columns are appended
# after estimate_label (the Extrato's performance, entry, exit and custody fees as
# filed, the class note, the lamina's declared expense ratio with its period); the
# existing 21 columns keep their names, order and types. The return type changed,
# so the function is dropped and created again. No new endpoint: capped count stays
# forty-eight.
# v53: the benchmark-index text says what B3 says: IBOV and every other code
# index_history holds are TOTAL-RETURN indices (#416; v45 to v52 called the series
# "a price index, not total return", which B3's own pages and Manual contradict).
# Eight codes join IBOV (IBXX, IBXL, IFIX, SMLL, IDIV, ICON, IMOB, UTIL), each
# served from its own first session; coverage() already reads the depth of each
# from the table. A description and a data set change; no signature, column or
# endpoint does, so the capped count stays forty-eight.
# v54: api.portfolio_movement (31_api_portfolio.sql, map #510, owner decisions of
# 2026-10-03): is a fund's month unusual for its own class (movimento incomum).
# Per CNPJ and month, the fund's monthly QUOTA RETURN (month-end vl_quota over the
# previous month's, fact_fund_monthly) against the same return over the FI funds of
# its ANBIMA class as filed in the CVM Extrato; the class mean and sample sd are
# taken on values winsorized at the class's 1st and 99th percentile, z = (own -
# mean) / sd, level atencao beyond |z| 2 and forte beyond |z| 3 (strictly), and
# nao_avaliado with a reason (fewer than 30 peers, no class, no return, an ETF or
# FIDC/FII/FIP/FIAGRO, an incomplete month). Raise-only, anon-callable; capped
# count forty-eight -> forty-nine. No existing signature or column changes.
# v55: api.portfolio_fees when the Extrato and the lamina disagree (issue #552,
# measured 2026-10-03: 180 funds with an Extrato fee of 0 and 15 above 5 have a
# lamina fee in (0, 5], 115 and 14 of them newer than the Extrato). The Extrato
# stays the source as filed, except when it filed exactly 0 or above 5 AND the
# lamina's single fee is in (0, 5] AND the lamina is NEWER: then the newer lamina
# is the source. Nothing is rescaled. Ten columns are appended after
# lamina_expense_note: fee_resolution (extrato | extrato_lamina_beside |
# extrato_to_check | lamina_newer | lamina | cad_fi), the lamina's own fee for
# every fund (lamina_taxa_adm, _min, _max, lamina_n_classes, lamina_age_months),
# the Extrato's as filed (extrato_taxa_adm_filed, extrato_as_of), their ratio and
# extrato_scale_factor (10 or 100 within two-decimal rounding: a flag, never a
# correction). The existing 46 columns keep their names, order and types; the
# return type changed, so the function is dropped and created again. No new
# endpoint: capped count stays forty-nine.
# v56: ETFs carry a fee, and a newer lamina's fee is summed (owner, 2026-10-03,
# follow-up of #552 on map #510). api.portfolio_resolve gains match_kind
# etf_ticker: a name that is exactly a ticker of the curated ETF registry gives
# that ETF's CNPJ (api.lookup returns no CNPJ for a ticker; a fixed income ETF is
# not in COTAHIST). api.portfolio_fees appends five columns after
# extrato_scale_factor: etf_ticker and etf_site_taxa_adm / _as_of / _source /
# _note, the etfsbrasil.com.br fee (etf_market_snapshot), because CVM's Extrato,
# lamina and cad_fi hold no fee for any of the 178 active registry ETFs
# (measured 2026-10-03). A third-party value, never in disclosed_*. The text now
# says a lamina_newer fee is the cost to sum. No new endpoint: capped count
# stays forty-nine.
# v57: an ETF's cotistas and PL (owner, 2026-10-03, map #510). CVM has no 2026
# diario row (no cotistas, no PL) for any of the 178 active registry ETFs, so
# api.portfolio_fees appends two columns after etf_site_note: etf_site_nr_cotistas
# and etf_site_pl (R$), etfsbrasil.com.br's 'Numero de cotistas' and 'Patrimonio
# liquido' from the same etf_market_snapshot row as the fee (etf_site_as_of,
# etf_site_source). Descriptive third-party facts, never summed. The existing
# columns keep their names, order and types. No new endpoint: capped count stays
# forty-nine.
# v58: FIDC history text (#556). Tranches (tabs X_2/X_3/X_6 + X_4), the aging
# ladder (tab VI) and fund-level delinquency are loaded from CVM's yearly HIST
# archive back to 2013-01 (#569), so the notes that said they begin in 2025
# because CVM publishes no archive are rewritten. The delinquency regime break
# moves from 2025-01-31 to 2020-11-30: the same filed field on both sides,
# null for funds with no tab VI row before, on every row from. delinquency's
# `since` becomes 2013-01-31. Text only: no column, no endpoint, no behaviour
# change (fidc_delinquency_drivers still refuses a window before 2025-01).
# v59: panel's close_return is ADJUSTED across a share-count event (#396 step 2,
# owner decision 2026-10-04) instead of NULL: the previous close is divided by
# the event's share ratio (B3's rule, the one api.close_adj_ratio uses) before
# the return is taken, so a 1:4 split from 100.00 to 26.00 is +4% and BBAS3's
# 2:1 split is -1.13%. An unreadable factor or one label on one date with two
# factors still nulls it. Behaviour and descriptions change; no signature or
# column does.
# v60: quote_history follows a ticker's lineage across an ISIN change (#381
# follow-up, owner decision 2026-10-04, docs/adr/0002-ticker-activity-and-lineage.md):
# api.ticker_lineage splices an older (ticker, ISIN) only for the same company
# (same ticker or one FCA CNPJ), the same share class, adjacent sessions with no
# overlap, no stock event at the seam and one candidate. Rows keep their own
# ticker and ISIN; close_adj is continuous across the seam; close_total_return is
# NULL before it. coverage_start/coverage_end and isin_change say so. No
# signature or column change.
# v61: the panel's futures arm (OPEN_ITEMS item 14, B8 phase B): id_type
# 'future', B3 contract codes such as DI1F27 from b3_futures_settlement (the
# B3 Price Report, DI1 from 2018-01-02), asset_class derivative, source
# b3_price_report. Three metrics: settlement_rate (the default for a future),
# settlement_price and open_interest. DI1 publishes the settlement twice, as a
# rate and as a PU, so INSTRUMENTS.md's one `settlement` became two named
# metrics. Only a settlement B3 marks final (F) is served. No signature or
# column change.
# v62: two portfolio reads for the engine's instrument and fund-terms sections
# (31_api_portfolio.sql). api.portfolio_instruments(p_codes) looks a statement's
# CRA / CRI up by CETIP code in cvm_securit_serie (match_kind securit_cetip, the
# code's newest informe, one row per series and class at its highest versao),
# else a debenture by its ticker in CDA block 4 (cda_ticker: the most common
# ISIN, issuer_code, the number of holding funds and their own mark, sum of value
# over sum of quantity, at the newest month the code appears in), else a row
# with match_kind NULL and a reason. api.portfolio_fund_terms(p_cnpjs) gives the
# manager and administrator as filed in cvm_fund_registry (one row picked per
# CNPJ, the rule stated) and the redemption terms of the CVM Extrato, else of the
# lamina, as filed, NULL when not filed. Both refuse above 200 inputs and above
# one page; capped count forty-nine -> fifty-one. Migration 73 indexes
# cvm_securit_serie (codigo_cetip, data_referencia DESC). No existing signature
# or column changes.
# v63: fee peers by filed class, FUNDO_COTAS and document scope; >=30 usable,
# dated fees, explicit non-comparison reasons, no source correction.
# v64: api.fund_nav's description said period is CVM's filed month-END date for
# every family. Only fidc rows are (fi, fii and fiagro are dated the first of
# the month, fip 31 December), measured live on 2026-10-05 (research #606). The
# description now states each family's convention. No data, signature or column
# change.
# v65: B3's consolidated trade file, segment FORWARD (research #606), in
# 32_api_trade_consolidated.sql over migration 57's b3_trade_consolidated.
# api.trade_consolidated_history serves the daily prints of one FORWARD
# ticker AS PUBLISHED: the 46 fixed-income ETFs COTAHIST does not carry
# (IMAB11, B5P211, IRFM11, LFTS11, ...) and 21 other FORWARD tickers. The
# close is last_price; ref_price is a reference, never a close; there is no
# opening price; notional_brl is not comparable with COTAHIST; prices are
# not adjusted for distributions; history starts at the source's retention
# edge (2025-06-10). A ticker not held raises 22023 pointing at
# quote_history. Pages with p_after; paged count four -> five, capped count
# fifty-two -> fifty-three. api.coverage() gains a trade_consolidated_history
# row. No existing signature or column changes.
# v66: #609, ETFs in the fee peers and the class return distribution (owner's
# resolution of 2026-10-05). api.portfolio_fee_peers adds ETF peers: an active
# ETF whose cvm_etf_registry.underlying_index is mapped to the fund's ANBIMA
# class in src/portfolio/rules/equivalents/class_index.yaml (owner-reviewed,
# generated into public.portfolio_class_index) joins every cell of that class
# with its third-party etfsbrasil fee. Seven columns appended (n_fund_peers,
# n_etf_peers, n_etf_excluded, etf_peer_tickers, etf_peer_fee_oldest,
# etf_peer_fee_newest, etf_peer_fee_source); n_peers is now funds plus ETFs and
# the statistics are over both. New api.class_return_distribution(p_classe_anbima,
# p_fundo_cotas, p_month): p25 / median / p75 of the funds' 12- and 6-month net
# quota return, >= 30 funds or nao_avaliado. Capped count fifty-three -> fifty-four.
# v67: api.portfolio_instruments serves cd_isin on securit_cetip rows too: the
# matched series' cvm_securit_serie.codigo_isin as filed, not validated, NULL
# when not filed (until v66 it was NULL for every CRA / CRI). B3 Fundos.NET
# finds a CRA / CRI document by ISIN only, never by CETIP code. issuer_code
# stays debenture-only. No signature or column changes.
# v68: #609 and #606 Q36 (owner, 2026-10-05). New api.portfolio_equivalents(p_classes,
# p_as_of): the active ETFs on the indices the reviewed class -> index list maps to
# each ANBIMA class, with their third-party PL and fee (etfsbrasil), the largest by
# PL flagged is_equivalent; sem_par / sem_etf / sem_pl rows otherwise. Three columns
# appended to api.portfolio_fees: benchmark_extrato (PARAM_TAXA_PERFM whatever the
# fee source), benchmark_lamina (INDICE_REFER when every class filed the same one)
# and benchmark_lamina_n. Capped count fifty-four -> fifty-five.
# v69: preserved COTAHIST fields on existing routes and dated code metadata;
# unknown reference descriptions stay null, without changing classification.
# v71: #766 (owner, 2026-10-08). New api.portfolio_credit_returns(p_codes,
# p_end_month, p_series, p_classes): a CRA or CRI's 13 month-ends on the
# securitizer's curve (cvm_securit_serie), with the month factor and the flag
# that makes a month unknown. Capped count fifty-five -> fifty-six.
# v72: #783 (owner, 2026-10-09). api.portfolio_resolve, same signature and columns.
# A FIAGRO, which files no daily quota, is compared on a month-end date with its
# cvm_fiagro_mensal quota (two decimals, so a half-cent tolerance); and a fund
# whose name scores below the floor only because the line abbreviates its type
# (FIRF, CrPr) is added as a name hint, ranked behind the candidates that scored
# on their own unless its quota matches and theirs does not, and ambiguous unless
# its quota matches.
# v73: #766. Add method B's set-based median fund mark series for debentures.
# C's contracted result is displayed in the same report table by owner choice,
# while staying outside measured coverage and all aggregates.
# v75: #842 (epic #841). New api.rj_listed_documents(p_id, p_from, p_to,
# p_doc_type): listed companies' recuperação judicial / extrajudicial documents
# from CVM IPE (cia_event), the RJ category plus Fatos Relevantes whose subject
# names the recovery, with the CVM cadastro situation as a second signal.
# Capped count +1.
# v76: #1000. api.future_curve and api.future_series serve the dollar futures
# DOL and WDO beside DI1 (27_api_rates.sql; the ingest is #999). Same columns;
# DI1 output is unchanged. DOL and WDO are quoted in price (BRL per USD 1,000),
# so their quote columns and settlement_price are prices as published and
# settlement_rate is NULL where B3 prints none. A root outside the three still
# raises 22023, listing them. coverage()'s di_futures row is bounded to DI1.
# No function added; capped count unchanged.
# v77: three GET views that were created in the database before the repo held
# them: api.di_settlement (DI1 settlement rates, 27_api_rates.sql),
# api.reference_rate (B3 reference curves, 27) and api.ptax_daily (PTAX, a view
# on the closed bacen_ptax, 26_api_events_macro.sql). No function added.
# v78: #1029. api.macro_series serves three BACEN fiscal series in % of GDP:
# DBGG_PIB (13762), NFSP_PRIMARIO_12M (5793) and NFSP_NOMINAL_12M (5727).
# New unit pct_gdp. Same signature and columns; no function added.
# v79: #1007. New api.credit_implied_rate(p_code, p_from, p_to): the CALCULATED
# yield of each B3 traded debenture average PU (38_api_credit_implied.sql), with
# confidence, outlier and thin_trade tags; ANBIMA's own rate and the gap stay
# private. Capped count +1.
# v80: fixes from the 2026-10-29 assessment. api.lookup matches every word of
# the query (accents and case ignored), orders exact ids, then companies (an
# active listing first), then funds, returns the company row for a ticker of its
# FCA map, and gains a trailing truncated column (the cut at 20 was silent).
# api.fund_holdings gains trailing fund_name and position_kind (owned, lent,
# borrowed, derivative from tp_aplic; NULL for an unknown label).
# api.company_financials gains p_period_kind and a trailing period_kind
# (quarter, ytd, annual). api.curve's comment warns that DOC's shortest
# vertices are not a rate level. No new function: count unchanged.
# v81: owner decision 2026-10-30, one row-limit rule (the 22023 refusal).
# api.search_funds no longer clamps p_limit to the tier ceiling: p_limit NULL
# (the new default, was 50) returns every match and refuses above 25 anonymous
# or 200 signed in (api.assert_tier_cap); 1..ceiling is an explicit head.
# option_chain and option_exercises still clamp (their default is a timeout
# budget, measured); the GET views keep PostgREST's Content-Range signal.
# v82: #1064. Two gateway functions for API v2 (39_api_tiers.sql):
# api.my_tier() (anonymous, signed_in or pro, from the private api_user_tier)
# and api.rate_hit(p_bucket) (one hit in the caller's per-minute bucket). Not
# data and not MCP tools; no cap, no cursor.
# v83: #1094. api.macro_series serves DLSP_PIB (4513), consolidated public
# sector net debt in % of GDP. Same signature and columns; no function added.
# v84: #1158. New api.future_nth_series(p_root, p_rank, p_from, p_to): the Nth
# nearest DI1, DOL or WDO contract through time, each row the contract's
# published row with its ticker; nothing adjusted or spliced. Capped count +1.
# v85: #1157. New api.dividends(p_ticker, p_from, p_to) (40_api_dividends.sql):
# one ticker's cash distributions from B3's full cash history (1995 on, no
# payment date) plus the events only B3's ~12-month supplement lists, with the
# ex-date from the tape and the supplement's payment date. Capped count +1.
# v86: #1161. New api.share_counts(p_id, p_from, p_to) and
# api.free_float(p_id, p_from, p_to) (41_api_share_counts.sql, migration 87):
# a company's issued and treasury shares (CVM ITR / DFP from 2020, FRE from
# 2010) and its FRE free float. Capped count +2.
# v87: #1163. New api.treasury_direct(p_title, p_maturity, p_from, p_to): the
# Tesouro Direto posted rates and prices per title (Tesouro Nacional, ODbL;
# every row carries source and licence). Capped count +1.
# v88: #1164. New api.debt_issues(p_id, p_from, p_to) (43_api_debt_issues.sql,
# migration 86): the debt issues a listed company describes in its FRE
# (outros valores mobiliários, 2010 on), rate only as unparsed text. Capped
# count +1.
# v89: #1145. api.index_history holds three more B3 indices: IMAT from its first
# session (2005-12-29), IFNC from 2008-01-02 and IEEX from 2000-01-03. IFNC's level
# on its base date is 858.40, not the 1,000 B3 states, so its back-calculation is
# not served; IEEX's unexplained March 1999 moves are never stored (owner decision
# 2026-11-13). A description and a data set change; no signature, column or
# endpoint does.
# v90: New api.risk_decompose(p_ticker, p_from, p_to, p_sector)
# (44_api_risk_decompose.sql): one row splitting a B3 share's daily return
# variance into IBOV, a B3 sector index orthogonal to IBOV, and the residual,
# with betas, hedge ratios and an ex-shock rerun. One row, so not capped. An
# owner-approved exception to "no reducers over HTTP" (DECISIONS.md).
# v91: #1119. api.option_chain and api.option_exercises refuse (22023) instead
# of cutting at their tier ceilings: p_limit NULL (option_chain's new default,
# was 100) is the whole match, refused above the ceiling; 1..ceiling is an
# explicit head; above it, or below 1, refuses. The signed-in ceilings drop to
# 1000 (were 2000 and 5000), the most one PostgREST response carries.
# v92: #1090. New api.fund_investors(p_cnpj, p_from, p_to)
# (47_api_fund_investors.sql): one FI fund's monthly investor profile from
# cvm_fi_perfil, the 16 investor-type headcounts and shares of PL and the
# largest holder's share, as filed (typed column first, validated raw for older
# months). Capped count +1.
# v93: #1283 (2026-12-02). api.macro_series serves the IC-Br commodity index:
# ICBR (27574), ICBR_AGRO (27575), ICBR_METAL (27576), ICBR_ENERGIA (27577),
# monthly, unit index_level, the published level, never rebased. Seventeen
# series. Same signature and columns; no function added.
# v94: #1284 (2026-12-03). api.share_counts gains two nullable columns,
# unit_evidence (shares | thousands | NULL) and unit_basis (fre_match |
# fre_match;eps_agrees | NULL): the ITR / DFP counts carry no unit, so this is
# our per-filing inference from the same-year FRE count, with the filed EPS as
# a veto only. The filed counts are never rescaled; cvm_fre rows are NULL.
# v95: #1292 (2026-12-03). api.free_float's holders_corporate is BIGINT (was
# INT): migration 93 widens cia_fre_free_float.n_acionistas_pj because three
# 2010 FRE rows file values above INT. Served as filed, never clamped. Same
# signature and column names; one column's type widens.
# v96: #1286 step 5. New api.fund_performance(p_cnpj) and
# api.fund_scorecard(p_category) (49_api_fund_performance.sql): the newest
# complete run of the monthly fund performance job (fund_perf_* tables,
# migration 95). Trailing returns, category ranks and factor alpha per fund
# class; the active-versus-benchmark scorecard per category. Capped count +2.
# v99: FIDC subordination tracker (46_api_fidc_subordination_tracker.sql) —
# api.get_fidc_subordination_tracker joins public.cvm_fidc_tranche with
# public.cvm_fidc_mensal and optional FNET restatement metadata, computes
# implied tranche PL and subordination ratios without silent zero-imputation,
# supports point-in-time cutoff via p_as_of_date, and enforces a 1000-row cap.
# v100: #1455 (F1 of #1413). New catalog section `research`: frequency,
# survivorship_bias_free, point_in_time and gotchas for every dataset name of
# api.coverage(). Metadata only; no served data changes.
# v101: #1459 (F5 of #1413). New api.bank_financials(p_id, p_report, p_from,
# p_to), api.insider_trades(p_id, p_from, p_to) and
# api.company_governance(p_id, p_section, p_from, p_to)
# (56_api_banks_insiders_governance.sql) over BCB IF.data (migration 108),
# CVM VLMO (109) and the FRE governance tables (110, 111). No CPF, birth date
# or narrative free-text column is served. Three coverage rows and their
# research entries. Capped count +3.
# v102: #1478. api.company_governance serves the FRE names (owner decision
# 2026-12-21): three new output columns, name (shareholder, related party or
# board member), related_name and legal_representative_name, as filed, except
# that a cell holding 11 or more digits in total is NULL. Free text stays out.
# v103 (#1523) adds bank_credit leaves from monthly CDA block 5 to portfolio_lookthrough.
# v104 (#1541) revalidates chronological filing pairs and comparison evidence.
# v105: An exact issuer filing match can corroborate a late cash history.
CATALOG_VERSION = 105

B3_CASH_ASSET_CLASSES = [
    "equity",
    "unit",
    "bdr",
    "fund_quota",
    # v12: measured in the tape, these three were being swallowed by the
    # residual bucket. `index` is an index line (IBOV11, ESPECI IBO + an IND
    # ISIN segment) — emphatically NOT an ETF, whatever its ticker looks like.
    # `right` is a subscription right (ESPECI DIR) and `bonus` a bonus right
    # (BNS); both are claims, not the security itself.
    "index",
    "right",
    "bonus",
    # Now a genuine residual: an ESPECI none of the above names.
    "cash_security",
]

# Grain + metric map. Agents must not invent metrics.
# id_type is a list (since version 3): one metric name can apply to several
# id namespaces — e.g. close serves equity tickers and option/termo codnegs.
METRICS: Dict[str, Dict[str, Any]] = {
    "close": {
        "id_type": ["ticker", "option", "termo"],
        "asset_class": [*B3_CASH_ASSET_CLASSES, "derivative"],
        "grain": ["day", "month"],
        "source": "b3_cotahist",
        "meaning": (
            "Unadjusted close, as traded. Cash tickers: every BDI board "
            "(the instrument's own series), classified from published "
            "TPMERC/ESPECI. Option/termo codnegs: that derivative segment's "
            "session close. Month = last session. The default for tickers "
            "outside shares and units, and for options and termo."
        ),
    },
    "close_adj": {
        # Owned by SILO, never the caller (RESEARCH_SEAM.md §3). The same
        # value quote_history serves: api.close_adj_ratio / assert_close_adj.
        "id_type": ["ticker"],
        "asset_class": ["equity", "unit"],
        "grain": ["day", "month"],
        "source": "b3_cotahist",
        "meaning": (
            "Close per single share, backward-adjusted for splits, groupings "
            "and bonus shares by B3's rule and anchored to the instrument's "
            "latest session; 6 decimal places. No dividend, JCP or subscription-right adjustment. "
            "Shares (ISIN code ACN) and units (CDA/UNT, ticker ending 11) "
            "only. A window it cannot adjust REFUSES (22023) naming ticker, "
            "period and cause; it is never the raw close under this name. The "
            "panel default for shares and units. Month = last session."
        ),
        "derived": True,
    },
    "volume": {
        "id_type": ["ticker", "option", "termo"],
        "asset_class": [*B3_CASH_ASSET_CLASSES, "derivative"],
        "grain": ["day", "month"],
        "source": "b3_cotahist",
        "meaning": (
            "Session traded volume (BRL). Cash: every BDI board (the "
            "instrument's own series); option/termo: that derivative segment. "
            "Month = last session."
        ),
    },
    "close_unit": {
        # Not an adjustment: division by a published COTAHIST field. FATCOT is
        # the number of shares the quoted price refers to (1, or 1000 for papers
        # quoted per lot), so close alone is not comparable across papers or
        # across a factor change. close and quotation_factor are still served
        # raw beside it. Splits/groupings/bonuses are NOT handled here.
        "id_type": ["ticker"],
        "asset_class": B3_CASH_ASSET_CLASSES,
        "grain": ["day", "month"],
        "source": "b3_cotahist",
        "meaning": (
            "Close per single quoted unit: close / quotation_factor, both "
            "published. Use this to compare price levels across papers; "
            "a paper quoted per lot (factor 1000) otherwise reads 1000x its "
            "unit price. Still unadjusted for corporate actions."
        ),
        "derived": True,
    },
    "close_return": {
        # Cash only. Derivatives carry strike/expiry/term effects that make a
        # naive close-to-close ratio misleading in a way the cash series is not.
        "id_type": ["ticker"],
        "asset_class": B3_CASH_ASSET_CLASSES,
        "grain": ["day", "month"],
        "source": "b3_cotahist",
        "meaning": (
            "p_t/p'_{t-1}-1, where p' is the previous stored close divided by "
            "the share ratio of every split, grouping or bonus (DESDOBRAMENTO, "
            "GRUPAMENTO, BONIFICACAO) between the two prints: 1 + factor/100 "
            "for DESDOBRAMENTO and BONIFICACAO, factor for GRUPAMENTO. A share-"
            "count change never reads as a return: 100.00 before a 1:4 split is "
            "25.00, so a 26.00 close is +4%, not -74%. On the monthly grain the "
            "event may sit anywhere between the two month-end prints. NULL (no "
            "row) across an event whose factor is unreadable or published twice "
            "with two factors. Price only: dividends and JCP still move it, so it "
            "is not a total return. "
            "Daily: previous session. Monthly: previous calendar month else null."
        ),
        "derived": True,
    },
    # v61: B3 futures (b3_futures_settlement, the B3 Price Report). Ids are
    # B3's contract codes, never decomposed. Only a settlement B3 marks final.
    "settlement_rate": {
        "id_type": ["future"],
        "asset_class": ["derivative"],
        "grain": ["day", "month"],
        "source": "b3_price_report",
        "meaning": (
            "Futures settlement as a rate, as B3 publishes it: for DI1, % a.a. "
            "on 252 business days; DOL and WDO print none, so they yield no "
            "rows. Ids are B3 contract codes (DI1F27: root, B3 "
            "month letter, two-digit year; future_curve lists a session's). "
            "Only a settlement B3 marks final (F) is served; future_series "
            "carries the status. Nothing is rolled or made continuous: a "
            "contract stops at maturity. Month = last session. The default for "
            "a future."
        ),
    },
    "settlement_price": {
        "id_type": ["future"],
        "asset_class": ["derivative"],
        "grain": ["day", "month"],
        "source": "b3_price_report",
        "meaning": (
            "Futures settlement price as B3 publishes it: for DI1 the PU "
            "(preço unitário), for DOL and WDO BRL per USD 1,000. Final (F) "
            "settlements only. Month = last session."
        ),
    },
    "open_interest": {
        "id_type": ["future"],
        "asset_class": ["derivative"],
        "grain": ["day", "month"],
        "source": "b3_price_report",
        "meaning": (
            "Open contracts at the session's close, as B3 publishes them, on "
            "sessions with a final (F) settlement. Month = last session, not "
            "a sum or an average."
        ),
    },
    "nav": {
        "id_type": ["cnpj"],
        "asset_class": ["fi", "fidc", "fii", "fip", "fiagro"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": "Fund net assets (vl_patrim_liq).",
        "coverage": "api.metric_coverage()",
    },
    "quota": {
        "id_type": ["cnpj"],
        "asset_class": ["fi"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": "FI unit quota. Comparable subclass only.",
        "coverage": "api.metric_coverage()",
    },
    "delinquency": {
        "id_type": ["cnpj"],
        "asset_class": ["fidc", "fiagro"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": "Delinquent portfolio value (not a rate unless you divide by nav).",
        # The one `since` this catalog states as a constant: the first month of
        # CVM's FIDC HIST archive, where the series starts (the 2020-11 coverage
        # boundary is in `regime_breaks`), and a lockstep test pins it. Every
        # other span is MEASURED — call api.metric_coverage() rather than
        # trusting a date written here once.
        "since": {"fidc": "2013-01-31"},
        "coverage": "api.metric_coverage()",
    },
    "yield": {
        "id_type": ["cnpj"],
        "asset_class": ["fii"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": "Monthly yield % as published (FII complemento).",
        "coverage": "api.metric_coverage()",
    },
    "inflows": {
        "id_type": ["cnpj"],
        "asset_class": ["fi"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": "Gross monthly subscriptions.",
        "coverage": "api.metric_coverage()",
    },
    "redemptions": {
        "id_type": ["cnpj"],
        "asset_class": ["fi"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": "Gross monthly redemptions.",
        "coverage": "api.metric_coverage()",
    },
    "quotaholders": {
        "id_type": ["cnpj"],
        # fi and fii only: fact_fund_monthly's fidc, fiagro and fip arms set
        # nr_cotst NULL by construction (see `applicability`), so the panel
        # emits no quotaholders row for those families — not a gap, not served.
        "asset_class": ["fi", "fii"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": "Number of unit-holders (fi, fii). Not served for fidc, fiagro, fip.",
        "coverage": "api.metric_coverage()",
    },
    # FIDC concentration (migration 38). These read the informe's own tabs,
    # not fact_fund_monthly, so their family list is pinned by
    # applicability.fidc_concentration rather than by fund_nav's arms.
    "receivables": {
        "id_type": ["cnpj"],
        "asset_class": ["fidc"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": (
            "Receivables portfolio total (tab II TAB_II_VL_CARTEIRA), the "
            "denominator for any concentration ratio. Sector lines are in "
            "fidc_portfolio."
        ),
    },
    "sacado_top1": {
        "id_type": ["cnpj"],
        "asset_class": ["fidc"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": (
            "Exposure to the single largest sacado (tab VIII rank 1), as "
            "filed. The debtor is anonymized in the source; divide by "
            "receivables in the notebook for a concentration ratio."
        ),
    },
    "sacado_top25": {
        "id_type": ["cnpj"],
        "asset_class": ["fidc"],
        "grain": ["month"],
        "source": "cvm",
        "meaning": (
            "Sum of the exposures to the largest sacados the fund filed "
            "(tab VIII ranks 1..n, n at most 25). A fund that files fewer "
            "than 25 ranks sums fewer; nothing is imputed for the missing "
            "ranks. Divide by receivables in the notebook."
        ),
        "derived": True,
    },
}

# Suggested notebook reductions. Not HTTP.
NOTEBOOK_REDUCERS: Dict[str, str] = {
    "describe": "Per-column n, null_rate, min, max, last. No model.",
    "corr": "Pairwise Pearson on complete pairs of the wide matrix. One relation among many.",
    "rank": "Latest non-null value per id for the first metric, descending.",
    "spread": "First column minus second column of the wide matrix, dates aligned.",
}

# The row-cap INTENT of every set-returning function in schema `api`: which
# ones refuse above one 1000-row page (api.assert_row_cap, 22023) and, of
# those, which hand back a p_after cursor. Declared here, by hand, on purpose:
# limits.page and the counts in the row-cap constraint are derived from these
# two, and tests/test_endpoint_manifest.py pins them against what the SQL does
# (serve/endpoint_manifest.py), so the published contract cannot drift from it.
#
# Walking the whole series is the normal case for these, so they take a
# cursor, keyed as below (limits.page.functions.paged).
_PAGED_CURSORS: Dict[str, str] = {
    "panel": (
        "'<date>|<id>|<metric>|<asset_class>' copied from the last "
        "row; order is date, id, metric, asset_class"
    ),
    "quote_history": (
        "the last row's trade_date as 'YYYY-MM-DD'; order is "
        "trade_date. Keep the same p_fields on every page, and "
        "restart when data_revision changes between pages"
    ),
    # v45: the index levels (29_api_index.sql) — IBOV from 1968 is
    # 14,489 rows, so walking it is the normal case.
    "index_history": (
        "the last row's trade_date as 'YYYY-MM-DD'; order is "
        "trade_date"
    ),
    # v65: the FORWARD segment of B3's consolidated trade file
    # (32_api_trade_consolidated.sql), one ticker per call.
    "trade_consolidated_history": (
        "the last row's trade_date as 'YYYY-MM-DD'; order is "
        "trade_date"
    ),
    "fund_nav": (
        "the last row's period as 'YYYY-MM-DD'; order is period, "
        "entity_type. PAGING REQUIRES p_entity_type — the cursor "
        "is a bare period, which is unique only within one family, "
        "and 385 CNPJs file under two (fi + fidc) in the same "
        "month. Without it you get 22023, not a wrong answer. "
        "Whole-result mode needs no p_entity_type and labels every "
        "row with its family"
    ),
}

# Every function that refuses above one page, in publication order
# (limits.page.all). The ones not in _PAGED_CURSORS are raise-only
# (limits.page.functions.raise_only): a window over one page there is a
# mistake, not a walk (an option series lives months; a statement has tens of
# rows), so they refuse and ask you to narrow instead of handing you a cursor.
_CAPPED_FUNCTIONS: List[str] = [
    "panel", "quote_history", "fund_nav", "option_history",
    "termo_history", "financials", "company_financials", "income_statements",
    "balance_sheets", "cash_flow_statements",
    "anbima_classes", "inflation", "inflation_items",
    "financial_statement_history", "fii_property_history",
    "focus_expectations",
    # v34: the FIDC concentration tabs, which until v33 trimmed silently at
    # the tier ceiling. p_limit (1..1000) is an explicit newest-first head,
    # not a cursor.
    "fidc_cedentes", "fidc_sacados", "fidc_portfolio",
    # v32: the FIDC structure tabs.
    "fidc_tranches", "fidc_aging",
    # v41: fund holdings (CDA blocks 4, 2, 6), which until v40 trimmed
    # silently at the tier ceiling. p_limit (1..1000) is an explicit
    # newest-first head, not a cursor.
    "fund_holdings", "fund_debentures",
    # v33: the FNET register — a year of one fund's documents, or a month of
    # restatements, is a window to narrow.
    "fund_documents", "fund_restatements",
    # v40: what a restatement changed — one document, or one fund's window,
    # is small; narrow it, never walk it.
    "fund_restatement_diff",
    # v31: a screen is a short list or the wrong screen — raise its
    # thresholds or pin its output filter, never walk it.
    "screen_zombie_growth", "screen_captive_vehicles",
    "screen_evergreen_aging", "screen_overdue_securit",
    "screen_dormant_funds", "screen_dormant_trend",
    "screen_delinquency_drivers",
    # v37: the filing-behaviour screens (25_api_filing_screens.sql).
    "screen_restatements", "screen_late_filers", "screen_silent_filers",
    # v38: held-but-unserved datasets (26_api_events_macro.sql) — a window to
    # narrow, never a series to walk.
    "company_events", "macro_series", "ptax",
    # v42: the rate curve (27_api_rates.sql) — one session is tens to
    # hundreds of rows, and a history is a window.
    "future_curve", "future_series", "curve", "curve_history",
    # v84: the Nth nearest contract through time, a window too.
    "future_nth_series",
    # v86: Tesouro Direto, about 60 titles a session, a window too.
    "treasury_direct",
    # v43: the research universe (28_api_research.sql) — no parameter narrows
    # it; it is one page today (639 pairs).
    "research_universe",
    # v45 and v65: these two page (see _PAGED_CURSORS).
    "index_history", "trade_consolidated_history",
    # v51: the portfolio reads (31_api_portfolio.sql) — a set of funds or
    # lines is split by the caller, never walked.
    "portfolio_resolve", "portfolio_fees", "portfolio_lookthrough", "portfolio_movement",
    # v62: statement codes and fund terms, split by the caller too.
    "portfolio_instruments", "portfolio_fund_terms", "portfolio_fee_peers",
    # v66: two rows for one class; nothing to walk.
    "class_return_distribution",
    # v68: a set of classes, split by the caller.
    "portfolio_equivalents",
    # v71: a set of CRA / CRI codes, 13 rows each, split by the caller.
    "portfolio_credit_returns",
    # v73: a set of debenture tickers, 13 rows each, one portfolio call.
    "portfolio_debenture_returns",
    "credit_market_history",
    "credit_market_session_status",
    # v79: the calculated yield of a debenture's traded PU — a window to narrow.
    "credit_implied_rate",
    # v75: RJ documents of listed companies — a window to narrow.
    "rj_listed_documents",
    # v85: one ticker's cash distributions — a window to narrow.
    "dividends",
    # v86: a company's share counts and free float — a window to narrow.
    "share_counts",
    "free_float",
    # v88: a company's FRE debt issues — a window to narrow.
    "debt_issues",
    # v92: one FI fund's monthly investor profile — a window to narrow.
    "fund_investors",
    # v96: one fund class's trailing performance; the category scorecard.
    "fund_performance",
    "fund_scorecard",
    # v97: market signals, narrowed by asset type, focus, window or thresholds.
    "signal_forced_sellers", "signal_mark_dispersion", "signal_carveout_events",
    # v101: a bank's IF.data reports, a company's VLMO form and FRE governance.
    "bank_financials", "insider_trades", "company_governance",
]

_NUMBER_WORDS = (
    "zero one two three four five six seven eight nine ten eleven twelve "
    "thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS_WORDS = {
    2: "twenty", 3: "thirty", 4: "forty", 5: "fifty",
    6: "sixty", 7: "seventy", 8: "eighty", 9: "ninety",
}


def _number_word(n: int) -> str:
    """0..99 in words, hyphenated as the prose writes them ("fifty-five"); >=100 as digits."""
    if n < 20:
        return _NUMBER_WORDS[n]
    if n >= 100:
        return str(n)
    tens, ones = divmod(n, 10)
    return _TENS_WORDS[tens] + (f"-{_NUMBER_WORDS[ones]}" if ones else "")


_N_SCREENS = sum(1 for n in _CAPPED_FUNCTIONS if n.startswith("screen_"))

CONSTRAINTS = [
    "PORTFOLIO FEE PEERS ARE A CURRENT EXTRATO SNAPSHOT, NOT A HISTORY OR SAVING ESTIMATE. portfolio_fee_peers compares positive administration fees up to 5 percent/year filed within 36 months, within the same ANBIMA class, FUNDO_COTAS S/N and FI versus CLASSES-FIF document scope. Active means a non-null quota in the current or previous two reference months. ETFs enter the group (v66, #609) only through the owner-reviewed ANBIMA class to index map, because CVM files no ANBIMA class for an ETF: an active ETF whose underlying index is mapped to the class is a peer in each of the class's cells, with the third-party etfsbrasil fee (etf_market_snapshot), never a CVM-disclosed one, and is counted apart (n_etf_peers beside n_fund_peers, etf_peer_tickers, etf_peer_fee_source). At least 30 usable FUND fees (including the target when eligible) are required; ETFs never make a group qualify, they only join one that already has 30 funds (owner, #609 Q18); no wider fallback. Percentile uses midrank ties; difference is percentage points from the median. Future/latest-only documents, zero or invalid fees and insufficient groups are explicitly not compared. Performance fees, total expense and replacement recommendations are outside scope.",
    "A CLASS RETURN DISTRIBUTION IS A STATISTIC OF FUNDS, NOT A BENCHMARK OR A RECOMMENDATION. class_return_distribution (v66, #609) gives, for one ANBIMA class exactly as filed in the Extrato and one FUNDO_COTAS flag, the p25, median and p75 of the FI funds' net quota return (fact_fund_monthly's stable quota subclass, the quota fund_nav serves) over 12 and 6 months ending at the close of one month. Active funds as in portfolio_fee_peers; a fund with no positive quota at either end, or with a quota subclass change, is excluded and counted. Fewer than 30 funds with a return, or an incomplete month: nao_avaliado with a reason, never a wider class. ETFs are not in the universe; an equivalent ETF's own return is set against these numbers by the caller.",
    "A CRA OR CRI RETURN IS THE SECURITIZER'S VALUE ON THE CURVE, NOT A MARKET PRICE. portfolio_credit_returns (v71, #766) gives, per CETIP code, the 13 month-ends p_end_month - 12 .. p_end_month from cvm_securit_serie (the series p_series / p_classes name, from portfolio_instruments, else the code's only series in the window; the highest versao of each month): pu = valor_certificados / quantidade_certificados, paid_per_unit = (rendimentos + amortizacoes) / quantidade, and factor = (pu + paid) / previous pu. Compound the 12 factors for the 12-month return. A month_flag makes the month, and every window that contains it, unknown: serie_ambigua, mes_ausente, valor_invalido, quantidade_mudou, pu_repetido (the month before's value carried over), queda_sem_evento_arquivado (the pu falls and no payment is filed: an unfiled coupon, never a loss), pagamento_acima_do_pu, pagamento_incompativel (a payment month whose return is outside 0.5 .. 1.5 times the line's median month with no payment, or with fewer than 3 such months). Measured 2026-10-08: with complete filings MRV's CRI 24I1980390 returns 109.9% to 110.1% of the CDI over 12 months against a contract of 110%; its 2026-04 coupon was never filed. rentabilidade is never read. No credit event the filing does not show is visible here.",
    "A CRA OR CRI RETURN IS THE SECURITIZER'S VALUE ON THE CURVE, NOT A MARKET PRICE. portfolio_credit_returns (v71, #766) gives, per CETIP code, the 13 month-ends p_end_month - 12 .. p_end_month from cvm_securit_serie (the series p_series / p_classes name, from portfolio_instruments, else the code's only series in the window; the highest versao of each month): pu = valor_certificados / quantidade_certificados, paid_per_unit = (rendimentos + amortizacoes) / quantidade, and factor = (pu + paid) / previous pu. Compound the 12 factors for the 12-month return. A month_flag makes the month, and every window that contains it, unknown: serie_ambigua, mes_ausente, valor_invalido, quantidade_mudou, pu_repetido (the month before's value carried over), queda_sem_evento_arquivado (the pu falls and no payment is filed: an unfiled coupon, never a loss), pagamento_acima_do_pu, pagamento_incompativel (a payment month whose return is outside 0.5 .. 1.5 times the line's median month with no payment, or with fewer than 3 such months). Measured 2026-10-08: the MRV 24I1980390 check still has an unfiled April 2026 coupon and is unknown. rentabilidade is never read. No credit event the filing does not show is visible here.",
    "DEBENTURE RETURNS ARE MEDIAN FUND MARKS, NOT TRADE PRICES. portfolio_debenture_returns (v73) uses only exact ticker matches in cvm_fi_cda_acoes block 4 with tp_aplic='Debêntures': each fund's PU is sum(vl_merc_pos_final)/sum(qt_pos_final), then the monthly PU is the median across funds. At least 3 funds are required. This source has no coupon or amortization flow, so it never invents either. Missing months, invalid positions, fewer than 3 funds, or a decline whose event cannot be screened leave the window unknown. The owner deferred the monthly fall limit; NULL therefore marks every PU decrease as limite_pendente until that decision is recorded. The marketed flag cvm_fi_cda_debentures.titulo_cetip is not an instrument code and is not used.",
    "A MARKET EQUIVALENT NAMES AN ETF WITH THE SAME OBJECTIVE, NOT A RECOMMENDATION. portfolio_equivalents (v68, #609) lists, for each ANBIMA class exactly as filed in the Extrato, the active ETFs (cvm_etf_registry.is_active, one row per CNPJ) that track an index the owner-reviewed class-to-index list maps to the class (only approved pairs, read in reverse), with each ETF's third-party PL and fee from etfsbrasil.com.br (etf_market_snapshot, dated, never a CVM filing). is_equivalent marks the largest by PL across all the class's indices (ties by ticker); an ETF with no PL is never ranked. segment says where its prices are: fixed_income_br in trade_consolidated_history (last_price), the others in quote_history (close, without distributions). A class with no approved pair, no active ETF or no PL comes back with status sem_par, sem_etf or sem_pl and a reason. The index is never inferred from a fund's name. Since v68 portfolio_fees also serves the filed benchmark whatever the fee source: benchmark_extrato (the Extrato's PARAM_TAXA_PERFM, its only benchmark column) and benchmark_lamina (the lâmina's INDICE_REFER when every class filed the same one, benchmark_lamina_n distinct values); as filed, never inferred from a name or a class.",
    "A NULL OUTSIDE A FAMILY'S COLUMN SET IS NOT APPLICABLE, NOT MISSING. fund_nav returns the same eleven columns for every family, but each family files only some of them (`applicability` in this catalog, read off fact_fund_monthly's per-family arms): fi files quota, quotaholders, inflows and redemptions; fidc and fiagro file delinquency; fii files quotaholders, monthly_yield and assets; fip files nav alone. A null outside that list is set by construction and carries no information; a null inside it is a blank in that month's filing.",
    "A FIDC CEDENTE SHARE IS A PERCENT OF ITS BLOCK, NOT OF THE FUND. fidc_cedentes serves tab I''s nine slots per block: bloco A is the receivables acquired WITH substantial retention of risks and benefits by the originator, B WITHOUT, and share_pct is the cedente''s share of that block. The block totals are not served (tab I''s asset lines are not ingested), so a share cannot be turned into reais here. cedente_id is the originator''s own filed CPF/CNPJ, kept only when its check digits verify — placeholders (all-zero, all-nine) and unrecoverable identifiers were dropped at ingest, never coerced — and cedente_tickers is the FCA map''s active listings for it, NULL when not listed. share_pct is AS FILED and dirty in the way CVM''s percentage fields are: 9% of slots carry a value above 100 (max 19,771 in 2026-07); validate the range in the notebook, never read it as a fraction. Slots exist from 2019-11; nothing is matched by name.".replace("''", "'"),
    "FIDC SACADOS ARE ANONYMIZED RANKS. fidc_sacados and the sacado_top1 / sacado_top25 metrics come from tab VIII, which publishes the 25 largest debtors as (rank, value) with no identity — CVM''s dictionary describes neither column. seq is CVM''s rank as filed and is never recomputed from valor (65 of 3,043 funds filed a non-descending series in 2026-07; they are served as filed). sacado_top25 sums the ranks the fund filed, which may be fewer than 25. Concentration = sacado_top1 / receivables (or top25 / receivables) is a notebook division, not a served number — and it can exceed 1: tab VIII and tab II do not share a base for every fund (2026-07: the top-25 sum exceeds the receivables total for 1.9% of funds, rank 1 alone for 0.5%), served as filed and never capped.".replace("''", "'"),
    "FIDC PORTFOLIO ROWS ARE A HIERARCHY. fidc_portfolio kind=sector serves tab II as one row per code: TOTAL is the whole receivables book, a lettered code (A..K) a sector, and a code with a digit (C1, F3) a member of its lettered parent (`parent`). Sum leaves or sum parents, never both. kind=scr_debtor and kind=scr_operation are the BACEN SCR grade ladders AA..H for the same receivables, graded by debtor and by operation respectively — two views of one book, not two books. tab X exists from 2023-10 only; earlier months have no scr rows, not zero-graded ones.",
    "WHICH CODE PRODUCED THIS DATA. coverage().landed_git_sha is the git commit of the very ingest run that set landed_at — the code that parsed and stored the newest data for that dataset — read from GITHUB_SHA on the run. It is NULL when that run recorded none (a run from before lineage existed, 2026-09-24, or one started outside GitHub Actions), and it is never borrowed from an older run, because an older run's code did not produce the newest rows. The audit log behind it also records parser_version, bumped only when a parser or field map changes what a stored value means; neither is a property of the SOURCE, so neither says anything about how much CVM, B3 or BACEN have published (that is complete_through).",
    "FIDC TRANCHES AND AGING BEGIN IN 2013-01, AND ARE SERVED AS FILED. fidc_tranches (informe tabs X_2/X_3/X_6 + X_4) and fidc_aging (tab VI) are loaded from 2013-01: CVM's yearly HIST archive through 2024-12, the monthly informe from 2025-01. The value columns have the same names in both; only the fund identifier column changes (coverage() measures the span). fidc_tranches is one row per (fund, month, classe_serie): quotas, quota_value, return_month, and performance_expected vs performance_realised (what the series promised vs delivered, percent), dirty the way CVM's percentage fields are (CVM files magnitudes of 1e14 and more) — never rescaled, never clipped, range-check in the notebook. Its `flows` array carries tab X_4's operations with CVM's TP_OPER label verbatim (e.g. Captações no Mês, Resgates no Mês, Amortizações); the vocabulary has drifted, so match labels yourself and never read a label you did not find as zero. tranche_filed = FALSE marks a series with flows but no X_2 row. fidc_aging is long: kind=to_maturity (not yet due, by days to maturity) and kind=overdue (by days past due), ten day-bands each, plus kind=overdue_total — CVM's FILED total, not a sum of the bands, and the two can disagree. Nothing is derived by either function: no performance gap, no subordination ratio, no band sums.",
    "THE FNET REGISTER KNOWS A DOCUMENT'S FUND ONLY BY LINK, AND LINKS NO VERSIONS. fund_documents and fund_restatements serve B3 Fundos.NET's document register as published, metadata only: each version is its own fnet_id, versao counts the filings, modalidade is AP (original), RE (voluntary restatement) or RC (a restatement CVM required), and status is AC / IC (superseded) / CC (cancelled) AS OF fetched_at, not live. FNET rows carry NO CNPJ: a document belongs to a fund because FNET returned it when SILO queried cnpjFundo = that CNPJ, in a sweep that reaches every FII/FIDC once a fortnight — so a document delivered since the fund's last sweep is not in fund_documents yet, and fund_restatements serves it with cnpj NULL rather than dropping it. fund_name is FNET's label and is never joined on. Each re-filing remains an event. A version alone cannot establish a correction or an error. In (cnpj link, categoria, tipo_documento, especie, reference_raw), require one fund on each side, the same nonblank reference and a strictly earlier delivery. Prefer the highest eligible lower version, then the latest eligible time. Gaps are allowed. Ambiguous links, overlapping times or missing precision can leave previous_fnet_id and lag_days NULL. IDs never break ties. lag_days counts calendar days. source_url is FNET's own download link for the id. History starts at SILO's first crawl or backfill, not at FNET's; coverage() reports the fnet_documents span.",
    "A RESTATEMENT DIFF COMPARES FNET'S TWO VERSIONS OF ONE DOCUMENT, FIELD BY FIELD, AND ONLY WHERE SILO HAS DIFFED THEM. fund_restatement_diff returns one row per field that differs between a re-filed document and the version fund_restatements pairs it with (previous_fnet_id): for now the FIDC informe mensal only, restatements delivered from 2026 on. field_path is the XML path; a repeated block (a tranche, a cedente) is addressed by its declared key, CLASSE_SENIOR[SERIE=Série 1], and one with no usable key by position, [#2] — match_basis says which, and position rows are approximate by construction (a dropped duplicate block reads as removed fields). old_value / new_value are the text exactly as printed, comma decimals included; NULL is nil or absent and change_kind says which (changed, added, removed, nil_to_value, value_to_nil). old_num / new_num / delta exist only on numeric leaves (amounts, quantities, percentages, rates): an identifier such as a CNPJ is compared as text, and nothing is coerced. cvm_column stays NULL until an XML-to-CVM-column crosswalk exists, so do not assume a path maps onto a SILO column. Only a validated receipt for the selected pair supports diff_status and n_fields_changed. A compared count of zero means no changed fields. A missing receipt, a refusal and a rejected comparison are different outcomes. An empty detail response alone cannot distinguish them. Delivery windows do not reconstruct overwritten comparison history. The diff is of FNET's documents, not of CVM's CSVs (republished in place), and tab VIII (debtors) is not in the XML, so its restatements are invisible here.",
    "FIDC DELINQUENCY STARTS IN 2013-01 AND IS ON EVERY ROW FROM 2020-11. `delinquency` is tab VI's total of overdue credits (TAB_VI_B_VL_DIRCRED_INAD) as filed: from CVM's yearly HIST archive through 2024-12, from the monthly informe from 2025-01, the same field on both. Through 2020-10-31 a fund with no tab VI row that month, or a blank cell, is null (about 70% to 93% of fidc rows carry a value); from 2020-11-30 it is filed on every row, and a fund with no delinquent receivables files 0. A null is not zero and not clean books: never read it as zero or fill it, and never compare a count of reporting funds across 2020-10 → 2020-11. Machine-readable in `regime_breaks`, and on the funds_fidc coverage row's `notes`.",
    "A FUND'S DEBENTURE HOLDINGS ARE A DIFFERENT SHAPE FROM ITS EQUITY HOLDINGS. api.fund_debentures (CDA block 6) is one row per (fund, month, issuer, maturity, rate structure, application type), as filed and never summed — two series of one issuer maturing the same day at different coupons are different securities. The issuer is its own filed CPF/CNPJ (issuer_id); p_issuer also takes a listed company's ticker or CVM code, resolved only through CVM's published FCA map, and issuer_tickers carries the issuer's active listed codes back (NULL when not listed — most debenture issuers are not). Nothing is matched by name.",
    "ANBIMA CLASS ROWS ARE INDUSTRY AGGREGATES, NOT FUNDS. api.anbima_classes serves the Boletim de Fundos de Investimento as published — R$ milhões (unit brl_mm) and percentage points (unit pct) — per class, ANBIMA type or industry total (`level`; class aggregates by default). No fund in this warehouse is mapped to an ANBIMA class: CVM's `classe` is CVM's taxonomy, so never join a fund to a class by name, and there is no panel arm because these rows carry no id. An unknown category, metric or level raises 22023 listing what exists rather than returning an empty array.",
    "INFLATION IS SERVED AS PUBLISHED, IN PERCENT, WITH ONE DERIVED COLUMN PER FUNCTION. api.inflation is BACEN's SGS, long: value is the change in the month (unit pct_month) except IPCA_12M — BACEN's own 12-month accumulation, code 13522 (pct_12m) — and IPCA_DIFUSAO, the share of items that rose (pct_items). acc_12m is DERIVED: the trailing twelve monthly changes chained, ((Π(1+v/100))−1)×100, NULL unless all twelve months are present and consecutive — never a shorter chain, never filled; it reproduces IPCA_12M exactly for the headline, which is served beside it so you can check. IPCA15 is the mid-month preview, not a revision of IPCA. Group rows (family = group) are VARIATIONS, not contributions: the weights live only in api.inflation_items, whose contribution column is weight × change_month / 100 in percentage points of the headline — sum contributions within ONE level only (a group and its subgroups are the same money twice). BACEN's group codes are NOT in IBGE's order (1640 is Comunicação, 1641 Saúde, 1642 Despesas pessoais, 1643 Educação; measured against IBGE SIDRA, do not reorder by intuition). SIDRA's item codes changed with the 2020-01 structure; item_number is the continuity and sidra_table says which. Neither function has a panel arm — the rows carry no id — and an unknown series, family, level or item raises 22023 rather than returning an empty array.",
    "THE SCREENS ARE SIGNALS, NOT VERDICTS. api.screen_zombie_growth, screen_captive_vehicles, screen_evergreen_aging, screen_overdue_securit, screen_dormant_funds, screen_dormant_trend, screen_delinquency_drivers, screen_restatements, screen_late_filers and screen_silent_filers return the funds or series that crossed a stated threshold in public filings — never a score, a rating, a rank of suspicion or a finding. Every row carries `screen` (which one produced it) and `params` (the exact arguments, keyed by argument name, so the call can be replayed); `screens` in this catalog says what each measures and what else produces the same pattern (an exclusive FII is legal and looks captive; a distressed-credit mandate looks like zombie growth; an extended CRA looks overdue until it is re-filed). Defaults reproduce the dashboard pages (/suspicious, /dormant, /fidc) for the seven that have one; the three filing screens have no page and their defaults are stated in `screens`. A threshold out of its range or NULL raises 22023 — it is never clamped, because a screen evaluated at a threshold you did not ask for is a different screen. Confirm any row against the fund's own filings before repeating it.",
    "A LATE FILING IS A TIMESTAMP COMPARED WITH A CITED RULE, AND A SILENT ONE IS READ FROM CVM, NOT FNET. screen_late_filers measures the FIRST FNET delivery of a fund's monthly informe (Informe Mensal Estruturado, versao 1) against the deadline Resolução CVM 175 states — FIDC: Anexo Normativo II, art. 27, III; FII: Anexo Normativo III, art. 36, I; both 15 days after the end of the reference month, counted as calendar days because the text says dias — and every row carries that citation in deadline_rule. It measures only months after each family's adaptation deadline (from 2024-12 for FIDC, 2025-07 for FII) and refuses a window ending earlier, because the predecessor instructions' deadlines are not cited here. No holiday calendar is applied, so p_min_days_late (default 5) absorbs a deadline that rolled over a weekend or holiday; CVM extensions are invisible to it. A month with no informe in the register is NOT counted late — FNET history is partial. screen_silent_filers answers absence from CVM's own deep tables (dim_fund: the informe diário for FI, the monthly informe for FIDC / FII / FIAGRO) against latest_complete_period, for funds whose registry row is active; a merged or liquidated fund whose status CVM has not updated, reporting moved to a new class CNPJ, or a SILO ingest gap produce the same row. screen_restatements counts re-filings (versao > 1) by modalidade — RE voluntary, RC required by CVM — per cnpjFundo link. None of the three ever identifies a fund by fund_name.",
    "RJ DOCUMENTS ARE LISTED COMPANIES' CVM FILINGS ONLY, FOUND BY CATEGORY OR BY SUBJECT. api.rj_listed_documents (v75, #842) serves the recuperação judicial and extrajudicial documents listed companies file with CVM IPE: every row of CVM's category 'Informações de Companhias em Recuperação Judicial ou Extrajudicial' (signal = categoria) plus the Fatos Relevantes whose Assunto names a judicial or extrajudicial recovery or the recuperandas (signal = fato_relevante), one row per protocol at its newest version, source_url the RAD link. The subject match reads the text as filed, so a Fato Relevante that does not say it is missed. cadastro_status is CVM's cadastro situation (SIT_EMISSOR) as filed, and it lags the filings: a company can file for RJ months before the cadastro says so. The window is the delivery date; reference_date is not a filing date (CVM prints future ones). Private companies and falência documents are not here.",
    "DIVIDENDS ARE B3'S, PER TICKER, AND A PAYMENT DATE IS NEVER GUESSED. api.dividends (v85, #1157) serves one ticker's cash distributions (DIVIDENDO, JRS CAP PROPRIO gross of withholding tax, RENDIMENTO, ...), newest last_date_with first. source b3_cash_history is B3's full history (1995 on) for the company and the ticker's share class: value_per_share, approved_on, last_date_with (B3's last session with the right), close_prior_ex and yield_pct as B3 publishes them, but NO payment date. source b3_supplement is an event only B3's ~12-month supplement lists (a recent declaration, or an issuer the history does not carry, such as most FIIs). ex_date is the first B3 cash session after last_date_with on the tape, so NULL before 2019. payment_date comes from the supplement (kept since 2025) on an exact match of ISIN, action, date and amount; it is NULL before that, and NULL when the installments cannot be matched one to one. Installments of one distribution are separate rows (installment 1, 2, ...): add them for the total.",
    "SHARE COUNTS AND THE FREE FLOAT ARE CVM'S, PER COMPANY, NEWEST VERSION, NOTHING FILLED. api.share_counts (v86, #1161) serves a company's issued shares ON / PN / total through time: source cvm_itr / cvm_dfp is the ITR / DFP composição do capital, quarterly, from 2020, with treasury shares; source cvm_fre is the FRE capital social (its Capital Integralizado row), yearly, from 2010, with NO treasury count (NULL). CVM's ITR and DFP files before 2020 do not carry share counts, so 2010-2019 is yearly only. api.free_float serves the FRE distribuição do capital, yearly, from 2010: shares in circulation (not held by the controller, its related parties, management or treasury) ON / PN / total, the percent of each class as the company filed it, and the shareholder counts. Both serve the newest version of each period, which is NOT point-in-time. The counts are per company, not per ticker (PETR3 and PETR4 return the same rows); p_id resolves as financials resolves it. No period is filled forward and no count is computed from another or rescaled. UNITS (v94, #1284): the ITR / DFP counts have no scale column and companies file them in shares OR in thousands of shares; the unit belongs to the filing, not the company (some switch between quarters), so a per-share ratio can be off by 1000x. unit_evidence is the ONE inferred field, never a filed value: on an ITR / DFP row it is 'shares' when shares_total is 0.5-2x the company's FRE Capital Integralizado total of the same calendar year, 'thousands' when 0.0005-0.002x, and only when net income / filed basic EPS does not contradict it (EPS may only veto, because some issuers file EPS per thousand shares too); anything else is NULL, never a guess. unit_basis names the evidence: 'fre_match' or 'fre_match;eps_agrees' (NULL when unit_evidence is NULL). Both are NULL on cvm_fre rows and do not change with p_from / p_to. The shares_* and treasury_* columns stay as filed: multiply a 'thousands' row by 1000 yourself.",
    "COMPANY EVENTS ARE IPE FILINGS AS FILED, FROM 2015, AND NOT EVERY FILING IS HELD. api.company_events serves cia_event — CVM's IPE feed: fatos relevantes, comunicados ao mercado, assembly material and the rest — one row per protocol at its NEWEST version (version says which), every text field (category, event_type, species, subject) exactly as filed, and source_url, the document's link on CVM's RAD. The company is resolved exactly as financials resolves p_id: a ticker only through CVM's published FCA map (active listings), a 14-digit CNPJ or a CVM code, never a name. CVM assigned no protocol number to IPE filings before 2015 and still omits it on a minority (12% of 2015); cia_event is keyed on (protocolo, versao) and a key is never synthesized, so those filings are NOT held — an empty window before 2015, or a filing you know exists and cannot find, is that limit, not an absence of events. p_category matches CVM's label exactly; an unknown one raises 22023 listing the categories held.",
    "MACRO SERIES AND PTAX ARE SERVED AS BACEN PUBLISHES THEM, UNIT ON EVERY ROW, NOTHING DERIVED. api.macro_series serves seventeen non-inflation SGS series by label or code: SELIC_META (432, % a.a.; dated per calendar day and published AHEAD to the next Copom date, so a p_to after today can return forward-dated targets), SELIC_DIARIA (11) and CDI (12) in % PER BUSINESS DAY (never annualise one yourself without saying so), IGPM (189) and INPC (188) as % change in the month, POUPANCA (25) — the OLD-RULE deposit return (deposits until 2012-05-03), one value per anniversary day, each the return over the month starting that day, not a calendar-month figure — USDBRL (1) and EURBRL (21619) in BRL per unit, PIB (4380) monthly in R$ millions at current prices, and the fiscal series DBGG_PIB (13762, general-government gross debt), DLSP_PIB (4513, consolidated public sector net debt), NFSP_PRIMARIO_12M (5793) and NFSP_NOMINAL_12M (5727, 12-month public sector borrowing requirement, primary and nominal) in % of GDP, monthly, published about 60 days after the month, where a positive NFSP is a DEFICIT, and the IC-Br commodity index ICBR (27574, total), ICBR_AGRO (27575), ICBR_METAL (27576) and ICBR_ENERGIA (27577), monthly, dated the 1st and published early in the next month, as index_level: the level BACEN publishes, never rebased. The IPCA set is api.inflation's; asking macro_series for it raises 22023 with that pointer. api.ptax serves PTAX compra and venda per currency and business day in BRL per ONE unit of the currency (JPY and ARS included): the last bulletin of the day the ingest received, which for a completed day is the Fechamento PTAX (measured against SGS 1 and Olinda on 2026-09-22/23); the bulletin type is not stored. No mid rate, cross rate, fill or holiday row is invented.",
    "THE RESEARCH UNIVERSE IS A TAPE FACT, NOT A LISTING RECORD, AND ITS COMPANY LINK SAYS HOW IT WAS MADE. api.research_universe returns one row per ticker+ISIN pair of listed shares and units traded on the B3 cash market since 2019-01-02 (the start of the tape). Membership is the ISIN's own instrument code, characters 7-9: ACN (shares), CDA and UNT (units, whose ticker must also end in 11); subscription receipts, BDRs, funds and indices are outside it, so instrument_type = equity on api.quotes is NOT the definition (it lets about 100 receipts in). THE ISIN IS THE IDENTITY: a rename is a NEW row and nothing links it to the old one, and two tickers can share an ISIN (NEOE3 and NEOE3B). first_observed, last_observed and n_sessions are facts about SILO's tape, never listing or delisting dates; n_sessions far below the calendar span is a gap (NATU3: one ISIN, no sessions 2019-12 to 2025-07). cnpj comes from CVM's published FCA ticker map and cnpj_basis says how: fca_ticker (that exact ticker), fca_issuer_stem (the ticker's 4-letter stem, when exactly one CNPJ holds an FCA ticker with it: an inference, so it is labelled), or NULL (no link: cnpj and setor_current are NULL, never guessed from a name). setor_current is CVM's cadastro setor as of TODAY, not the setor on a past date. TO READ THE UNIVERSE AT A DATE T, keep the rows with first_observed <= T <= last_observed; a pair inside a gap still matches that filter. The view is rebuilt daily, so last_observed lags the tape by up to a day (built_at says when). Not trimmed: more than 1000 rows raises 22023.",
    "THE BENCHMARK INDEX IS api.index_history, TAKEN BY INDEX CODE, AND EVERY CODE IT HOLDS IS A TOTAL-RETURN INDEX, AS B3 PUBLISHES IT. It serves the daily level of a B3-published index (IBOV from 1968-01-02, then IBXX, IBXL, IFIX, SMLL, IDIV, ICON, IMOB, UTIL and IMAT, each from its own first session, IFNC from 2008-01-02 and IEEX from 2000-01-03; coverage() lists the depth of each. IFNC is not held before 2008 because B3's back-calculated level on its base date, 858.40 on 2004-12-30, is not the 1,000 B3's methodology states, and IEEX is not held before 2000 because of an unexplained +70% and -29% in March 1999) from B3's own statistics, and accepts an INDEX CODE only: a ticker raises 22023 naming the codes held, so BOVA11 (an ETF) and IBOV11 (the Ibovespa options settlement code: each of its prints is that session's settlement index, never the official close, and since December 2025 it prints on nearly every session, so a dense series is not a sign that it is the index) can never stand in for the index by construction. The levels are NOT adjusted: B3 re-scaled IBOV eleven times (divided by 100 on 1983-10-04 and by 10 on ten other sessions, the last on 1997-03-03) and divisor_step is TRUE on the first session after each, where a level ratio is not a return; from 1997-03-03 on there is none. B3 itself labels IBOV and each of those codes a total-return index (distributions reinvested, Manual de Definicoes e Procedimentos dos Indices da B3, Feb 2023; IDIV's separate Price Return version is not on this endpoint and is not served), so a level already includes dividends: the like-for-like series from quote_history is close_total_return, never close_adj, which is price only. Levels before an index's publication date are B3's own back-calculation and are not marked. There is no return or adjusted column, and no code is labelled anything but what B3 calls it. It pages with p_after like quote_history, because IBOV from 1968 is 14,489 rows.",
    "THE FIXED-INCOME ETFs ARE IN api.trade_consolidated_history, NOT IN quote_history, AND THEIR CLOSE IS last_price. B3 lists the 46 Brazilian fixed-income ETFs (IMAB11, B5P211, IRFM11, LFTS11, ...) in segment FORWARD, which the COTAHIST files do not carry, so quote_history and panel have nothing for them. api.trade_consolidated_history serves B3's TradeInformationConsolidatedFile for that segment only (the 46 ETFs and 21 other FORWARD tickers), one row per ticker and session, as published: ticker, trade_date, isin, segment, min_price, max_price, avg_price, last_price, ref_price, oscillation_pct, trade_count, quantity, notional_brl, file_status, source. A ticker it does not hold raises 22023 saying so and pointing at quote_history; an unknown ticker never comes back as an empty set. The close is last_price. ref_price is B3's reference price, NOT a trade and NEVER a close: a session with no trade carries only ref_price, and last_price (with the other price, count and volume columns) is NULL there. There is NO opening price: the file has none, and none is ever filled from another source. notional_brl is this file's volume and is not comparable with COTAHIST's or B3's BDI (BOVA11 on 2026-09-29: R$587,459,700.14 here against R$588,765,462.41 in COTAHIST). Prices are NOT adjusted for distributions: a return from last_price is a price-only return, which understates the real return of an ETF that distributes income (many fixed-income ETFs pay coupons); for one that reinvests the difference is small. History starts at the source's retention edge, 2025-06-10 when checked on 2026-09-30, and cannot be extended backwards. It pages with p_after like quote_history.",
    "THE PORTFOLIO FUNCTIONS RESOLVE, COST AND LOOK THROUGH A SET OF FUNDS AND COMPARE EACH FUND'S MONTH WITH ITS CLASS, AND EACH SAYS WHAT IT DID NOT DECIDE. api.portfolio_resolve takes statement lines (p_names, with optional parallel p_cnpjs, p_quotas and p_quota_dates) and returns up to 5 candidate funds per line, ranked: a CNPJ the line carries wins (match_kind cnpj); else (v56) a name that is exactly a ticker of SILO's curated ETF registry (cvm_etf_registry) gives that ETF's CNPJ (match_kind etf_ticker, one candidate, never ambiguous: api.lookup returns no CNPJ for a ticker and a fixed income ETF is not in COTAHIST); else an exact match, case and accents ignored, on any name the fund ever filed (exact_current, or exact_history for a former legal name, with matched_period the last CDA month it was filed under); else trigram over the whole name history, similarity 0..1 (an input of up to four words also scores by word_similarity, so an abbreviation like XP Bancos can match; anything below 0.25 is no candidate). A quota the statement prints is compared with the candidate's cvm_fi_diario quota on that exact date and one within 0.5% ranks first, which is how the XP Bancos master and its FIC (same words, different quotas) are told apart. Since v72 a FIAGRO, which files no daily quota, is compared on a month-end date with its cvm_fiagro_mensal quota of that month (filed with two decimals, so the tolerance is half a cent of the quota plus 0.01%; on any other date no quota is read, and FII is not read), and a fund whose name scores below the floor only because the line abbreviates its type (FIRF, CrPr) is added as a name hint: scored 0.5 at most, ranked behind the candidates that scored on their own unless its quota matches and theirs does not, the reason says so, and the line stays ambiguous unless that fund's quota matches. ambiguous is TRUE on every row of a line whose top two candidates are within 0.05 of similarity and the quota does not separate them: the line is UNRESOLVED, the reason says why, and nothing is picked silently. No indexer, sector or economic group is ever inferred from a name. At most 200 lines per call. api.portfolio_fees keeps two kinds of number apart. DISCLOSED (disclosed_*) is the fee the fund published: from the Extrato (cvm_fi_extrato, newest version) first, else the lamina (cvm_fi_lamina, newest reference month), else cad_fi (cvm_fund_registry taxa_adm / taxa_perfm, legacy funds only), ONE source per fund, named in disclosed_origin (extrato, lamina or cad_fi) and disclosed_source with disclosed_as_of (the filing date), disclosed_age_months and disclosed_age_days. The order is the CVM Extrato das Informacoes first (cvm_fi_extrato, one row per fund or class, a fee for 84.3% of active FI funds; for a CVM 175 fund it is the CLASS, there is no subclass column and no subclass fee is assumed), then the lamina, then cad_fi. A filed administration fee of exactly 0 comes back as 0 with filed_zero TRUE (read it as not informed, never as a zero cost); a filed value above 5 is NOT returned as the fee: disclosed_taxa_adm is NULL, implausible_filed is TRUE and the value as filed is in taxa_adm_filed_raw. An Extrato row that exists stays the source even then, unless (v55) it filed exactly 0 or above 5 and the lamina's single fee is in (0, 5] and NEWER: then the newer lamina is the source. fee_resolution names the rule that applied (extrato, extrato_lamina_beside when the Extrato filed 0 or above 5 and a lamina fee is returned beside it, extrato_to_check when there is none, lamina_newer, lamina, cad_fi); lamina_taxa_adm (with _min, _max, lamina_n_classes, lamina_age_months) and extrato_taxa_adm_filed (with extrato_as_of) give the other document's fee as filed for every fund, never rescaled and never a fee to add; extrato_lamina_ratio is the Extrato over the lamina when both are above 0, and extrato_scale_factor is 10 or 100 when an Extrato above 5 equals that factor times the lamina within two-decimal rounding, a flag only. Treat every fund whose fee_resolution is extrato_lamina_beside or extrato_to_check as to be checked and sum neither value. For lamina_newer the newer lamina's fee in disclosed_taxa_adm is a disclosed fee like any other: use it as the cost, sum it and compare it with the estimate (owner's decision of 2026-10-03, v56), keep the fund flagged for review because the two documents disagree, and never sum the Extrato value beside it. The Extrato's performance fee (extrato_taxa_perfm with its benchmark, method and text), entry and exit fees and custody fee are returned as filed, and lamina_pr_pl_despesa is the declared total expense ratio from the lamina with its period, never added to the administration fee. ETFs (v56): CVM's Extrato, lamina and cad_fi carry no fee for an ETF (0 of the 178 active registry ETFs on 2026-10-03), so for a CNPJ in SILO's curated ETF registry etf_ticker names its ticker and etf_site_taxa_adm, etf_site_as_of and etf_site_source give the 'Taxa de administracao total' that etfsbrasil.com.br prints (etf_market_snapshot, the newest snapshot with a fee, joined by ticker): a third-party site, not a CVM filing, never in disclosed_*, returned as published; etf_site_note says so and why a value is NULL. Since v57 etf_site_nr_cotistas and etf_site_pl give the number of quotaholders and the net assets in R$ that the same site prints in the SAME snapshot (etf_site_as_of): third-party descriptive facts, never summed, never a fee base (CVM has no 2026 daily report row for any registry ETF, so they are the only ones SILO holds). A part not filed is NULL, never a zero fee, and lamina classes that disclose different fees give a NULL single value, a min and max and a note. The ESTIMATE (adm_fee_flow, perf_fee_flow, *_pct_annual_est) comes from the balancete accruals: the fee accounts accumulate from each fund's fiscal-year start and are filed negative, so the month's accrual is previous minus current accumulated value, times 12 over NAV (groups 6 + 7 + 8) in percent a year. In the fiscal-year reset month the accumulated fee falls: fiscal_reset_suspect is TRUE and the estimate is NULL, unless cad_fi DT_INI_EXERC confirms the fiscal year starts that month, when the month's accumulated value alone is the accrual. The estimate is labelled an estimate on every row and is never the disclosed fee. At most 200 CNPJs per call. api.portfolio_lookthrough follows the fund quotas of CDA block 2 from each root, recursively (cycle-guarded, p_max_depth 1..6, default 4), for ONE CDA month: p_month, or the last month whose block-2 filing count reaches 90% of the median of the 12 before it (the /holdings rule). Every fund on the way lists its own holdings: block 1 government bonds (repo collateral is NOT a holding of the bond and is served apart as asset_kind repo), block 2 quotas (fund_quota when looked through, else fund_quota_unfiled when the held fund filed no CDA that month, fund_quota_depth_cap, fund_quota_cycle), block 4 stocks and debentures (issuer_code is ISIN characters 3-6, never a CNPJ), block 5 bank_credit (latest observed disclosure, validated issuer establishment when available, no inferred group) and block 6 private credit (issuer_cnpj only when the filing says the issuer is a PJ; indexer as filed). weight_in_root is the value over the holder's NAV (fact_fund_monthly, same month) times the weights down the path; NULL when a NAV on the path is unknown. A fund reached by two paths appears once per path: sum weight_in_root over every row but fund_quota. Blocks 3, 7 and 8 are not ingested, so weights need not sum to 1 and cash is not shown. At most 200 CNPJs per call. api.portfolio_movement says whether a fund's month is unusual for its own class (movimento incomum), for ONE month (p_month, or the last complete FI month): own_value_pct is the fund's monthly QUOTA RETURN, month-end vl_quota over the previous month's (fact_fund_monthly, the one stable quota subclass), in percent; a NAV change is not used, because most of it is flows. The class is the ANBIMA class AS FILED in the CVM Extrato (class_as_filed, its newest filing, not the class on the month's date; class and subclass split that label at its first ' - ' for display, nothing is read from a fund's name); the peers are every FI fund of that class with a return that month (n_peers, the fund included). class_mean_pct and class_sd_pct are the mean and sample standard deviation of the peers' returns winsorized at the class's own 1st and 99th percentile of that month (class_p01_pct, class_p99_pct); the fund's own value is not winsorized. z = (own - mean) / sd. level is forte when |z| > 3 (investigator_trigger TRUE), atencao when |z| > 2, normal otherwise, strictly greater: exactly 2 is normal. A fund is nao_avaliado, with a Portuguese reason, when its class has fewer than min_peers (30) peers with a return or a zero standard deviation, it has no class (outside the Extrato, which covers about 84% of active FI funds, or no classe_anbima), no return (no quota in both months), is an ETF, FIDC, FII, FIP or FIAGRO, or the month is not complete; there is no fallback to a wider class. Measured on production over six months to 2026-09, among the funds evaluated, |z| > 2 flagged 5.2% to 5.7% of fund-months and |z| > 3 2.4% to 2.9%. It states a number, a class, a sample size and a month: it is not a forecast, a verdict or a recommendation. api.portfolio_instruments (v62) takes a statement's instrument codes (p_codes; trimmed, upper-cased, a leading CRA-, CRI- or DEB- stripped, the hyphen required) and, per code: match_kind securit_cetip for a CRA or CRI whose codigo_cetip is the code in cvm_securit_serie, every series at the code's newest data_referencia, one row per (numero_serie, classe) at its highest versao, the series columns as filed (instrument_type cra_mensal or cri_mensal, cnpj_securit, data_vencimento, situacao, taxa_juros as text, classificacao_risco_atual, valor_total_integralizado), and since v67 cd_isin, the series' codigo_isin as filed, not validated (NULL when not filed; issuer_code stays NULL, a CRA or CRI ISIN names the securitizer); else match_kind cda_ticker for a debenture in CDA block 4 (tp_aplic Debêntures) at the newest month the code appears in at all (cda_period; the newest CDA month may still be filling): cd_isin (the most common ISIN), issuer_code (ISIN characters 3-6, never a CNPJ), n_fundos (distinct holding funds) and preco_marcacao_fundos (sum of the funds' market value over the sum of their quantity, 6 places: their own mark, not a trade price); a code held that month as something else is no match and the reason names what it was held as; else one row with match_kind NULL and the reason. Nothing is inferred from a code's letters. At most 200 codes per call. api.portfolio_fund_terms (v62) returns one row per input CNPJ: gestor_id (a CNPJ or a CPF, never padded), gestor_name, admin_cnpj and admin_name as filed in cvm_fund_registry, one registry row per CNPJ picked by is_active, then no dt_cancel, then the newest dt_cancel, then the newest fetched_at, then entity_type (the reason names it); and the redemption terms qt_dia_conversao_cota, qt_dia_pagto_resgate, tp_dia_pagto_resgate and qt_dia_resgate_cotas (lock-up) from the CVM Extrato (terms_source extrato, terms_dt_comptc its filed version's date), or, only when the CNPJ has no Extrato, from the lamina (terms_source lamina; its conversion and lock-up columns mapped by name to the same meanings, the row with no subclass else the newest). Values are as filed, NULL is not filed and never zero; a FII, FIDC, FIP or FIAGRO is in neither document and the reason says so, in Portuguese like every reason of both functions. At most 200 CNPJs per call. All six refuse above one 1000-row page (22023), never trim.",
    "DI AND DOLLAR FUTURES AND B3'S REFERENCE CURVES ARE SERVED AS B3 PUBLISHES THEM, AND THE LONG END OF EVERY CURVE IS B3'S EXTRAPOLATION. api.future_curve lists every outright contract of one root (p_root DI1, DOL or WDO; any other root raises 22023) on one session (B3 Price Report, from 2018-01-02) and api.future_series follows one contract; DI1 is QUOTED IN RATE, so settlement_rate and the open/low/high/avg/close columns are % a.a. on 252 business days (the low rate is the high price) and settlement_price is the PU. DOL (USD 50,000 per contract) and WDO (mini, USD 10,000) are QUOTED IN PRICE, BRL per USD 1,000 (B3 contract specification): their quote columns and settlement_price are that price as published, and settlement_rate is NULL where B3 prints none, so never read a DOL or WDO price column as a rate or a DI1 rate column as a price; COTAHIST has no futures, and its DOL* codes (DOLA11, DOLB11 …) are ETFs, not the future. contract_month, read from the ticker with B3's month letters (F = January … Z = December), is the one derived column; nothing is rolled or spliced into a continuous series. api.future_nth_series (v84) serves the Nth nearest contract of a root through time (p_rank 1 = the nearest contract alive; the contract of the session's own month is left out, because it matures on that month's first business day): each row is that contract's published row WITH ITS TICKER, nothing adjusted, so the price jumps at each roll and a return across a ticker change is not a return. api.curve serves one reference curve on one session, every vertex (TaxaSwap, from 2008-01-02): PRE is DI x pré, DPL the clean IPCA coupon (a real rate; B3's implied inflation is (1 + PRE) / (1 + DPL) − 1 at the same tenor), both compounded on 252 business days, and DOC the clean onshore dollar coupon, LINEAR on 360 calendar days — read rate_basis before comparing two curves. Because DOC is linear, its shortest vertices are not a rate level: a coupon over d days is multiplied by 360/d, so the 1-day vertex ranged from -994% to +766% in the 12 months to 2026-10-30; read DOC from about 30 calendar days out. Past the last maturity of the contract anchoring a curve (DI1, DDI, DAP) B3 EXTENDS the last forward rate (Manual de Curvas v21), so the long vertices are extrapolation, not prices. api.curve_history serves one of B3's FIXED vertices through time by its nominal tenor (p_tenor_days: 30, 90, 360, 720 …); any other tenor raises 22023 with the list, because interpolating is analysis for the notebook.",
    "TESOURO DIRETO RATES ARE THE TREASURY'S POSTED RETAIL QUOTES, NOT TRADES, AND THEY ARE ODbL DATA FROM TESOURO NACIONAL. api.treasury_direct (v87, #1163) serves, per base date, title type and maturity, the morning buy and sell rates (% a year as published, can be negative) and the buy, sell and base PU of every title the Tesouro Direto platform offered, from 2004-12-31. With no argument it returns every title on the newest base date. A NULL price is a side not on sale. Every row carries source = 'Tesouro Nacional' and licence = 'ODbL-1.0': credit Tesouro Nacional when you reuse it, and offer a database you derive from it under the same licence. The file covers only the titles the platform offered, not every federal bond.",
    "THE B3 LENDING AND FLOW GROUP IS A RATCHET, AND IT IS THE ONLY PART OF THIS WAREHOUSE THAT IS. short_interest, short_interest_by_sector, lending_trades, lending_participants and investor_flow read B3 tables that B3 keeps for about 21 BUSINESS DAYS and publishes no archive for. History therefore starts at SILO's first capture and cannot be extended backwards at any price — a missed session is gone, not late, and no backfill exists to ask for. coverage() reports the real span per endpoint; read it before describing any of these series as short, broken or anomalous, and never infer a level change from a window that simply begins where capture began. An over-wide request to the source returns HTTP 200 with a silently clamped window, which is why the ingest reconciles what it asked for against what it received.",
    "RISK DECOMPOSITION IS REALIZED, ONE FIXED METHOD, AND NOT ADVICE. api.risk_decompose (v90) returns one row for one B3 share or unit: the shares of its daily return variance explained by IBOV (market_share), by a B3 sector index made orthogonal to IBOV (sector_share) and by neither (residual_share), which add to 1, with annualized volatilities, beta_market, beta_sector, gamma (the sector index's beta to IBOV) and hedge ratios per R$ 1 long. Method: OLS cascade on daily simple returns from the inner join of the stock's close_total_return and the total-return index levels on trade_date, so a session with no trade never makes one series span two sessions while another spans one. Default window: 252 returns to the last IBOV session; at most 1000 sessions. The sector leg is SILO's map from today's CVM setor (IFNC financials, IMAT materials, IEEX electric, UTIL sanitation, IMOB construction, ICON consumer), not index membership; a setor with no index gets two parts (flag no_sector_index), and p_sector overrides it ('none' or an index code). More than 10% of sessions without a total return switches the whole stock leg to close_adj (stock_series price_only, no dividends). Fewer than 120 returns: status insufficient_sample and no split. Shock sessions (|IBOV return - median| > 4 x 1.4826 x MAD) are listed and the ex_shock_* columns repeat the split without them. illiquid flags stale prices, which bias betas to 0 (beta_dimson is the check). A stock that is a large member of its sector index puts its own risk in sector_share: the residual is then understated.",
    "FUND INVESTOR PROFILES ARE FILED COUNTS AND SHARES, NOT INVESTORS. api.fund_investors (v92, #1090) serves one FI fund's monthly PERFIL_MENSAL from 2019-01, oldest first, one row per stored (cnpj, period), period being the month's last day. For CVM's 16 investor types (pf_pb, pf_varejo, pj_nao_financ_pb, pj_nao_financ_varejo, banco, corretora_distrib, pj_financ, invnr, eapc, efpc, rpps, segur, capitaliz, fi_clube, distrib, outro), holders_<type> is a HEADCOUNT and pl_pct_<type> is that type's share of the fund's PL in PERCENT as filed: one private-banking holder can own more PL than thousands of retail ones, so never read one family for the other. Nothing is merged, totalled or normalised to 100, and no investor is identified. largest_holder_pl_pct is the largest single holder's share of PL as filed; CVM files 0 for most funds (97% of a 2025-06 sample, funds with hundreds of thousands of holders among them), so a 0 is not evidence of dispersion. NULL is a blank or an invalid legacy value, never zero. Months ingested before the typed columns existed are read from the raw source row, validated, else NULL. FI only, not point-in-time.",
    "FUND PERFORMANCE IS ONE JOB'S RESULT, NOT A FILING. api.fund_performance (v96) and api.fund_scorecard (v96) read the newest COMPLETE run of SILO's monthly fund performance job; run_end_month and method_version on every row say which run. All returns are FRACTIONS (0.12 = 12%), compound annual, net of all fees (CVM quotas). fund_performance(p_cnpj) gives one fund class one row per trailing horizon (1, 3, 5, 10, 15 years) with a full window: ret_ann, the category benchmark's bench_ann (IBOV for Ações, CDI for Multimercado and Renda Fixa, USD for Cambial), excess_ann, and rank (1 = best) among n_ranked strategies of the category, precomputed by the job. Clone classes (one manager, one category, returns that move together) form one strategy_id and return the same numbers. Alpha columns repeat on each row: C4+IML (NEFIN factors) for Ações, MM4 for Multimercado, NULL elsewhere or under 36 months; alpha_ann is 12 x the monthly alpha, t_alpha_nw is Newey-West, bh_skilled is Benjamini-Hochberg at q = 10% with positive alpha; raw factors are never served. A class outside the universe or not alive at the run's end returns no rows. fund_scorecard(p_category) is the SPIVA-style table per category, horizon, benchmark_kind (category or declared) and fee_basis (net or gross_mgmt_fee): pct_underperform counts a dead fund as not beating the benchmark, survivorship and style_consistency are fractions, ew_ann / aw_ann / q75 / q50 / q25 are compound annual. A past result is not a forecast.",
    "BANKS, INSIDERS AND GOVERNANCE ARE SERVED AS FILED, AND NO CPF IS SERVED. api.bank_financials (v101, #1459) serves one institution's quarterly BCB IF.data report values from 2014Q1: one row per quarter, institution type, report (1 Resumo .. 16), account and group, with that quarter's labels; value is the published saldo, NULL when IF.data gave none, never 0, and institution types (1 prudential conglomerates and independent institutions, 2 financial conglomerates and independent institutions, 3 individual institutions, 4 institutions with FX operations) are never merged. Its p_id is an IF.data code as published (8 digits for an institution, C + 7 digits for a conglomerate); no CNPJ is mapped to a code. api.insider_trades (v101) serves one listed company's CVM VLMO form from 2018, the positions and trades of its controllers, directors, board, fiscal council and related people CONSOLIDATED BY GROUP (insider_group); quantity can be negative; a balance row has NULL date, price and volume. api.company_governance (v101) serves one FRE section per call (p_section shareholders, pay, related_party or board) yearly from 2010, in one row shape: a column the section does not file is NULL on its rows, and section says which you have. Names are served as filed (v102, #1478): name (the shareholder, related party or board member), related_name and legal_representative_name, except that a name cell holding 11 or more digits in total (a CPF in any punctuation, or a CNPJ) is NULL. No CPF, birth date or free text is served from the FRE: every other text column is a code or a closed vocabulary, and a shareholder's or related party's document is served only when it is a legal entity's CNPJ. VLMO descriptions and re-filing reasons are not served either. Both CVM functions serve the current or newest stored version of each reference date, which is NOT point-in-time.",
    "DEBT ISSUES ARE THE COMPANY'S FRE TEXT, PER ISSUE, LISTED ISSUERS ONLY, RATE NOT PARSED. api.debt_issues (v88, #1164) serves the debt issues (debentures, commercial notes, CRI, CRA, ...) a company describes in its CVM FRE, item outros valores mobiliários, yearly from 2010: issue name as filed, issue date, maturity, quantity, value issued and outstanding balance. One row is one issue as the company wrote it, often several series; CVM publishes no ticker, ISIN or series code, so a row does NOT join to a traded debenture or to credit_market_history. Only companies that file an FRE are covered: a closed company's debentures are not there (about 46% of the active debenture series belong to FRE filers, measured 2026-11-16). Rate and indexer exist ONLY in terms_text, free text served as filed and never parsed: read it, do not treat it as structured. The newest version of each reference date is served, which is NOT point-in-time.",
    "pct_float IS TWO DIFFERENT METRICS AND float_basis SAYS WHICH ONE YOU HAVE. api.short_interest divides the balance on loan by whichever denominator exists for that ticker. float_basis = 'index_free_float' means B3's published free float (theoretical_qty from the broadest index portfolio carrying the ticker) and exists for index constituents only, ~149 tickers; float_basis = 'shares_outstanding' means capital social from the cash instrument registry, a LARGER denominator that yields a SMALLER percentage for the same position. They are not the same measure and are never comparable: ANY ranking, screen or cross-section on pct_float must filter to ONE basis first, or it sorts index members against non-members on an axis they do not share. float_denominator carries the number actually used. pct_float and days_to_cover are NULL — never 0 — when their denominator is missing or the name did not trade; 0 would sort an unknown to exactly the wrong end.",
    "IN THE LENDING TAPE, doador AND tomador ARE BROKERAGES, NOT BENEFICIAL OWNERS. lending_participants' broker_code / broker_name and lending_trades' lender_brokers / borrower_brokers identify the B3 PARTICIPANT intermediating a trade, never who ends up long or short. B3 names ~33 participants in a whole session, and about three quarters of trades carry the SAME code on both legs (measured 2026-09-10: 32,197 of 43,165, 74.6%) — a broker crossing its own client book. So a large borrow through a broker is its clients' position, not the broker's view, and 'the biggest short' read off this tape is a statement about order flow routing. internal_legs / internal_qty (lending_participants) and internal_trades (lending_trades) are what tell the two apart: high internal share is client churn, low internal share is flow that actually crossed the market. They are published beside the totals rather than netted away, because dropping them makes the remainder look like conviction and keeping them silently makes churn look like demand.",
    "investor_flow IS A FIRST DIFFERENCE, NOT A PUBLISHED DAILY SERIES. B3 publishes investor participation as a MONTH-TO-DATE CUMULATIVE snapshot with a T+2 lag; the daily figures are consecutive snapshots subtracted WITHIN one month, and the difference never reaches across a month boundary (that would report a whole month as one day's flow). flow_basis says which kind of row you have: 'delta' is a real one-session difference, 'month_open' is the month's first session where MTD equals the day, and 'unknown_opening_snapshot' is a row whose predecessor SILO does not hold — those carry NULL flows ON PURPOSE and must never be read, filled or summed as zeros. mtd_buy_value_thousands / mtd_sell_value_thousands carry the cumulative figures as published, so the difference can be checked against the source rather than trusted. Values are R$ thousands. Sum a month only over rows whose flow_basis you have inspected.",
    "LISTED-COMPANY FINANCIALS ARE FILED, NOT DERIVED. api.financials returns one row per account line exactly as the company filed it; nothing is summed, annualised or restated. Read period_months before comparing two rows: an ITR publishes the SAME account twice under one reference date, once for the three months and once year-to-date, and they are distinguished only by the period span. Adding a 3-month row to a 6-month row double-counts the quarter. company_financials labels the span on every row (period_kind: quarter for 3 months, ytd for an ITR's 6 or 9 months, annual for 12, NULL for any other) and p_period_kind serves one span; its roe_pct and net_margin_pct are for that span and are not annualised.",
    "FUND HOLDINGS MIX OWNED, LENT, BORROWED AND DERIVATIVE ROWS. api.fund_holdings returns each CDA row as filed with the holding fund's name (fund_name) and position_kind read from tp_aplic: owned, lent (cedidos em empréstimo), borrowed (the fund's obligation for shares it received on loan, usually sold short), derivative (options, futures, forwards), or NULL for a label outside the known list. Never sum a borrowed or derivative row with owned rows: for PETR4 in 2026-09, two of the five largest rows were borrowed.",
    "THE LATEST-VERSION FUNDAMENTALS ARE NOT POINT-IN-TIME UNLESS p_as_of IS GIVEN. financials, company_financials, income_statements, balance_sheets and cash_flow_statements take a trailing p_as_of DATE (default NULL). NULL reads the latest stored version of every document, so a later filing or a restatement appears as if it had been known on an earlier date: fine for a current screen, look-ahead in a backtest. A date T reads only the documents CVM had received before T (cia_filing.dt_receb < T; a document received ON T is excluded), keeps the highest remaining version of each and all its lines, and drops a document with no filing header. ref_date still says which period a row is FOR; the window p_from/p_to is on that, not on the receipt date. CVM's files carry only the newest version of each document and most versions superseded before 2026 are not held, so an as-of read is stale for a company that restated, never early. financial_statement_history already exposes every stored version with its filing_received_date.",
    "FINANCIALS DEFAULT TO CONSOLIDATED (scope=con) AND TO THE PERIOD THE DOCUMENT IS FOR (ordem_exerc ULTIMO). The prior-year comparative printed beside it is never returned. When a company re-files, only the newest version of each statement is served and `version` carries it; in company_financials a balance sheet from a different version than the income statement reads NULL rather than being paired across filings.",
    "CVM'S CHART OF ACCOUNTS IS SECTOR-SPECIFIC, SO `setor` IS A PARTITION KEY, NOT A LABEL. financials and company_financials carry setor and segmento on every row for exactly one reason: the same account code is a different quantity in a different chart. Measured live, 3.01 is `Receita de Venda de Bens e/ou Serviços` for PETR4 and `Receitas de Intermediação Financeira` for Banco do Brasil (cd_cvm 1023), and 3.05 is EBIT for the first and pre-tax profit for the second. So company_financials.revenue and gross_profit are NOT like-for-like across sectors: PARTITION every median, rank, percentile and peer comparison BY setor, and read the as-filed Portuguese account_name rather than assuming a code carries one concept. There is deliberately no canonical English line-item mapping, because keying one on account_code would mislabel at least one sector.",
    "company_financials.net_income IS KEYED ON THE FILED LABEL (since v36), exactly as in api.income_statements, so the two surfaces agree. It matches `Lucro/Prejuízo Consolidado do Período` / `Lucro ou Prejuízo Líquido Consolidado do Período`, which sits on 3.11 for the industrial and bank-A charts, on 3.09 for bank B (which files no 3.11) and on 3.13 for insurers (whose 3.11 is continuing operations). Until v35 it read 3.11 alone, so 282 bank-B statements (Itaú and BTG among them) read NULL and insurers got their continuing-operations line. No code is ever substituted: 3.09 is pre-participations profit on the other charts. revenue and gross_profit remain code-keyed (3.01 / 3.03) and are not like-for-like across sectors — use api.income_statements for label-keyed revenue. Every value in both functions is in absolute reais: the filed ESCALA_MOEDA is applied at ingest, so never scale by thousands again.",
    "api.income_statements IS KEYED ON THE FILED LABEL, NOT THE ACCOUNT CODE. It returns the income statement as one row per filed period with named fields, and it resolves each field by matching the as-filed Portuguese account_name (case-folded, nothing else folded) rather than by cd_conta. This is measured: CVM ships FOUR DRE charts of accounts and net income sits on 3.11 for the industrial and bank-A charts, on 3.09 for the bank-B chart which files no 3.11, and on 3.13 for the insurer chart whose 3.11 is the continuing-operations line. `chart` tells you which layout a filing used. A concept a chart does not file reads NULL rather than borrowing a neighbouring line: operating_income (EBIT) is an industrial line only, and insurers get NULL operating_expenses because their filed line is the narrower `Despesas Administrativas`. Never read a NULL here as zero. net_income_controlling is the figure per-share numbers are built on, not net_income.",
    "api.balance_sheets AND api.cash_flow_statements FOLLOW THE SAME LABEL-KEYED DESIGN. balance_sheets returns one row per filed period with named fields matched on the as-filed account_name (case-folded only); where a filing files one label twice (industrial `Empréstimos e Financiamentos` under both current and non-current liabilities) the PARENT's label disambiguates, and no code is ever consulted. Equity sits on 2.03, 2.07 or 2.08 depending on the chart; `chart` says which. Banks file no current/non-current split and no debt line, so current_assets, current_liabilities, noncurrent_*, short_term_debt and long_term_debt read NULL for them — never zero, and never a deposits line standing in for debt. cash_flow_statements maps ONLY the section totals and the cash reconciliation (operating / investing / financing, fx_effect, net_change_in_cash, cash_start, cash_end), which are uniform across charts; `method` is direct or indirect. There is no capex or dividends field on purpose: those lines are free text per filer (capex alone has 20+ spellings), so read those lines with api.financials, where the filed label is on the row. operating_cash_generated and working_capital_changes are indirect-method lines and read NULL on a direct-method filing.",
    "A TICKER RESOLVES TO A COMPANY ONLY THROUGH CVM'S PUBLISHED FCA MAP, active listings only — the CNPJ and the trading code arrive on the same filed row. financials('PETR4'), financials('33000167000101') and financials('9512') are the same company. A delisted code resolves to nothing rather than to a guess, and no company↔ticker edge is ever inferred from a name.",
    "PANEL GRAIN IS (id, asset_class, date, metric), NOT (id, date, metric). A CNPJ can file under two fund families in one month (385 do, fi + fidc), and the panel returns one row per family for it — pivoting on (id, date, metric) then either raises on the duplicate or silently averages two vehicles. Pass p_entity_type (fi|fidc|fii|fip|fiagro) to keep one family, or keep asset_class in your pivot key.",
    "Never invent a price, NAV, or identifier match.",
    "Missing observations stay null; do not ffill or interpolate.",
    "freq=day is quotes only. Mix equity with fund fundamentals on freq=month.",
    "close_return across a missing month is null, not a multi-month return.",
    "close_return is adjusted for splits, groupings and bonus shares: across one (DESDOBRAMENTO, GRUPAMENTO, BONIFICACAO in B3's corporate-event history; monthly: anywhere between the two month-end prints) the previous close is divided by the event's share ratio, B3's rule (1 + factor/100 for DESDOBRAMENTO and BONIFICACAO, factor for GRUPAMENTO, events multiplied), before the return is taken, so a 1:4 split from 100.00 to a 26.00 close is +4% and BBAS3's 2:1 split (56.46 to 27.91) is -1.13%, not -50.57%. An event with an unreadable factor, or one label on one date published with two factors, makes that return NULL (no row), never a guess. It is a price return, not a total return: dividends and JCP still move it. The adjustment reads the share-count events stored for the ISIN from B3's published history; an event the nightly corporate-event sweep has not stored yet (an issuer without a sweep proof) is not seen and still reads as a return.",
    "close is the price as published, which for a paper quoted per lot refers "
    "to 1000 shares; close_unit divides it by the published quotation_factor so "
    "levels are comparable. Neither is corporate-action adjusted, and `adjusted` "
    "is FALSE on every view row because it describes close. The adjusted price "
    "is close_adj (quote_history's default field, the panel's default metric "
    "for shares and units; see the next constraint).",
    "close_adj IS CONTINUOUS ACROSS SPLITS, GROUPINGS AND BONUS SHARES ONLY, AND "
    "IT IS ANCHORED TO THE INSTRUMENT'S LATEST SESSION. It is the close per "
    "single share divided by the share ratio of every later event, by B3's rule: "
    "1 + factor/100 for DESDOBRAMENTO and BONIFICACAO, factor for GRUPAMENTO, "
    "distinct events on one date multiplied. Past levels change when a new event "
    "lands and returns do not, so never read a past level as the price seen that "
    "day, and never combine pages with different data_revision values. Dividends, "
    "JCP and subscription rights are not adjusted in this version (they move "
    "value to holders and change no share count; total return is separate). A "
    "window close_adj cannot cover is REFUSED (22023, DETAIL "
    "reason=adjustment_unavailable; cause=...) naming ticker, period and cause, "
    "never served as the raw close: outside shares (ISIN code ACN) and units "
    "(CDA/UNT, ticker ending 11); issuer events not proven swept, or the proof "
    "older than the last session; a stretch on or before a stock event this "
    "version does not adjust (spin-off CIS RED CAP, INCORPORACAO, REST CAP "
    "ACOES, RESG TOTAL RV, any new stock label), an unreadable factor, or one "
    "label on one date published with two factors. "
    "The absence of events is never taken as proof: the sweep proof is. Select "
    "close explicitly for the raw close.",
    "quote_history IS KEYED ON THE ISIN AND REFUSES WHAT IT CANNOT SERVE WHOLE. "
    "The series follows the instrument across BDI boards (p_board restricts it). "
    "22023 with DETAIL reason=: unknown_ticker (never printed on the cash tape); "
    "outside_coverage (no session in the window, or the window starts before "
    "the instrument's first session; the tape starts 2019-01-02, see "
    "coverage()); isin_change (the ticker printed under two ISINs in the "
    "window that its lineage does not splice; a reused receipt code is a new "
    "instrument and is never joined); "
    "ambiguous_session (two rows on one session; pass p_board); invalid_field; "
    "adjustment_unavailable. Inside the coverage a missing session is a session "
    "with no trade (COTAHIST lists only papers that traded; "
    "prior_no_trade_sessions counts them), holidays are not sessions, and a "
    "field with no value is a JSON null. A ticker whose company changed its trading code or ISIN runs through its older instrument (ticker lineage, #381): an older (ticker, ISIN) is spliced in front only when it is the same company (the same ticker, or one CNPJ in CVM's FCA map), the same share class (ISIN characters 7-11), its last cash session is the one right before the newer first session with no overlap, no stock event goes ex at the seam, and exactly one candidate qualifies; every row keeps its own ticker and ISIN, close_adj divides older rows by the later instruments' share ratios too, and close_total_return is NULL before a seam (VIIA3 BRVIIAACNOR7 to BHIA3 BRBHIAACNOR1 on 2023-09-20).",
    "close_total_return (SELECT IT IN p_fields) IS close_adj with cash distributions reinvested at the ex-date "
    "close, also anchored to the latest session: the level is divided by the "
    "product of (1 + cash / ex-session close) over every distribution that went "
    "ex after the session, so the latest session equals close_adj "
    "and earlier levels are lower by the cash paid since. Cash includes "
    "DIVIDENDO, JRS CAP PROPRIO gross of withholding tax, RENDIMENTO and REST CAP DIN. "
    "When history is late, a reviewed issuer notice can confirm a distribution only if "
    "every installment matches the listed ISIN, action, entitlement date, payment date "
    "and gross amount, and both the last entitled session and the ex-date close are proven. "
    "Complete history takes precedence. Partial or conflicting installments block the level. "
    "The level is NULL with close_total_return_null_reason when close_adj is unavailable, "
    "the ISIN has no resolved distribution in the full history, a later distribution lacks "
    "a proven ISIN or confirmation, or the ex-date close is missing within 7 days. "
    "A NULL is never the price return in disguise.",
    "Daily close_return is null when the previous session is more than 7 "
    "calendar days back (halts, listing gaps), and null across a quotation-"
    "factor change — a fatcot flip rescales the quote with no market move "
    "behind it. Across a split, grouping or bonus between the two prints both "
    "grains adjust the previous close by the event's share ratio (#396).",
    "Default windows are honest: with no explicit `to`, fund metrics end at "
    "each family's latest COMPLETE period (coverage() reports it as "
    "complete_through) — a partially-filed trailing month is not served. An "
    "explicit `to` serves the window verbatim, partial months included.",
    "lookup MATCHES EVERY WORD AND SAYS WHEN IT CUTS. A name matches when every word of the query is in it, in any order, accents and case ignored; exact ids come first, then companies (one with an active B3 listing first), then funds; a ticker that CVM's FCA map publishes for a company also returns the company row with its CNPJ. At most 20 rows: truncated is TRUE on every row when more matched, so add words rather than read the 20 as all.",
    "Company↔ticker IS joined — via CVM's published FCA valores-mobiliários map only (lookup returns a tickers array on company rows). Nothing is matched by name; a company with no active published listing has tickers null.",
    "Analysis (corr, OLS, copulas, event studies) is a reduction of a panel. Fetch the panel first.",
    "CIA, FII AND FOCUS HELD DATA. api.financial_statement_history returns raw CIA account lines across all stored filing versions for one required statement and company id; `financials` remains latest-version only. Filing header metadata is present only on an exact key match. Values are already scaled at ingest and remain in filed currency. api.fii_property_history filters one exact fund CNPJ and reference-date window; CVM publishes no stable property id, so row_hash identifies a source row, not a durable asset. Nullable measurements remain NULL. api.focus_expectations returns the weekly path across BCB survey dates for one exact endpoint and required forecast horizon, with an optional indicator. The stored key retains each date/horizon; `baseCalculo=0` is the trailing 30-day respondent sample and 12-month inflation is unsmoothed. It is not a vintage archive of corrected old reports, and migration 16-era missing horizons may await re-fetch. All three endpoints refuse above 1,000 rows.",
    "DEBENTURE MARKET OBSERVATIONS: api.credit_market_history preserves instrument code, trade date, settlement date and trade classification, with nine nullable metrics, units, capture/raw/row hashes and actual observation/audit timestamps. Select complete successfully audited captures per trade date BEFORE filtering a code; a removed row stays removed. p_as_of filters both observation and audit completion, not original publication-time PIT. Group min/avg/max prices, quantity/count/volume differ from repeated instrument-wide last/reference prices; reference may be modeled and never substitutes for a trade. No summed repeated prices, inferred issuer CNPJ/stock ticker, yield, spread, outstanding or coupon-adjusted return. Known empty windows stay empty; unknown code at cutoff raises 22023. Narrow the dates above 1000 groups; no date-only paging. Coverage reports a held span, not gap-free trading history. api.credit_market_session_status reports published or not_published_by_source for B3 sessions with explicit proof in the latest audited capture at p_as_of. A later audited capture can clear a gap.",
    "A DEBENTURE'S IMPLIED RATE IS CALCULATED, NOT OBSERVED, AND CHECKED ONLY AGAINST ANBIMA. api.credit_implied_rate (v79, #1007) serves, per B3 trade group, the yield that discounts the bond's published agenda (coupons, amortisation, maturity) to the group's average PU: is_calculated is always true, method_version says how, and rate_basis says what implied_rate_pct is (pre_aa, ipca_real_aa and di_spread_aa in percent a year; pct_di in percent of DI). It is the yield of an AVERAGE PU, read as dirty, not an average of yields, and never a traded or contracted rate: contract_rate_pct is the contracted one. A group the method cannot price has no row, never a guess. confidence is checked, divergent or unchecked against ANBIMA's indicative rate of the same code and day (within 1 pp, more than 1 pp, no comparable rate); unchecked means no check was possible, not that the row is good. outlier is divergent by more than 5 pp; thin_trade is volume under BRL 20 thousand. ANBIMA's own rate and the gap to it are NOT served. First run, 2026-10-01 to 10-26: median absolute gap 0.13 pp. Unknown code raises 22023; more than 1000 rows raises 22023, never trimmed.",
    "Row caps — getting this wrong means silently analysing a TRUNCATED "
    "series, the exact fabrication this API exists to prevent. THE PAGE IS "
    "1000 ROWS, imposed by PostgREST (db-max-rows) on every response. EVERY "
    "set-returning function now REFUSES rather than trims: a window that "
    "would produce more than 1000 rows raises SQLSTATE 22023 naming the "
    "function, so a short result can no longer look complete. The error says "
    "WHY (the response is one 1000-row page and SILO never returns a silently "
    "truncated result) and HOW to fix it for that function, in the message and "
    "again as PostgREST's `details` / `hint`. That is all "
    f"{_number_word(len(_CAPPED_FUNCTIONS))} — panel, quote_history, fund_nav, option_history, termo_history, "
    "financials, financial_statement_history, company_financials, "
    "income_statements, balance_sheets, "
    "cash_flow_statements, anbima_classes, "
    "inflation, inflation_items, fii_property_history, focus_expectations, "
    "fidc_cedentes, fidc_sacados, fidc_portfolio, "
    "fidc_tranches, fidc_aging, fund_holdings, fund_debentures, fund_documents, "
    "fund_restatements, fund_restatement_diff, company_events, macro_series, "
    "ptax, future_curve, future_series, future_nth_series, curve, curve_history, research_universe, index_history, trade_consolidated_history, portfolio_resolve, portfolio_fees, portfolio_lookthrough, portfolio_movement, portfolio_instruments, portfolio_fund_terms, portfolio_fee_peers, class_return_distribution, portfolio_equivalents, portfolio_credit_returns, portfolio_debenture_returns, credit_market_history, credit_market_session_status, credit_implied_rate, rj_listed_documents, dividends, share_counts, free_float, treasury_direct, debt_issues, fund_investors, fund_performance, fund_scorecard, "
    "signal_forced_sellers, signal_mark_dispersion, signal_carveout_events, bank_financials, insider_trades, company_governance and the "
    f"{_number_word(_N_SCREENS)} screen_* functions "
    "(`limits.page.all`). "
    f"{_number_word(len(_PAGED_CURSORS)).upper()} OF THEM PAGE with p_after: panel, quote_history, fund_nav, index_history and trade_consolidated_history. Send "
    "p_after='' for the first page, then the key from the last row — for the "
    "panel 'date|id|metric|asset_class', for quote_history, fund_nav, index_history and trade_consolidated_history just "
    "that row's date as 'YYYY-MM-DD'; every page is exactly 1000 rows until "
    "the last, which is shorter. fund_nav ALSO REQUIRES p_entity_type when "
    "paging, because its cursor is a bare period and one CNPJ can file under "
    "two families in the same month. The rest do not page: narrow "
    "p_from/p_to instead (inflation and inflation_items default to the last "
    "36 months for that reason), for fidc_cedentes / fidc_sacados / "
    "fidc_portfolio narrow the months (a p_cedente lookup spans many funds), "
    "for fund_holdings / fund_debentures narrow the months (a p_ticker or "
    "p_issuer lookup spans many funds), "
    "pin one p_kind on fidc_portfolio, or ask for the "
    "newest N rows with an explicit p_limit (1..1000 — until v34 the FIDC "
    "three, and until v41 fund_holdings and fund_debentures, "
    "trimmed SILENTLY at 500 anonymous / 5,000 signed in; they no longer do), "
    "or for a screen raise its thresholds or pin "
    "its output filter (p_dormancy / p_min_nav, p_driver, p_family, p_modalidade). The old sentinels (5001 on the series functions, "
    "100001 on the panel) are GONE and were never observable anyway — "
    "PostgREST cut the response at 1000 first (measured 2026-08-28: "
    "quote_history from 2019 returned exactly 1000 rows, 200, OLDEST rows "
    "kept). On GET views the Content-Range RESPONSE HEADER is still the "
    "signal: `0-999/*` means cut; send `Prefer: count=exact` to read the true "
    "total. The RPC functions no longer need it — they raise instead. "
    "RANGE PAGING DOES NOT WORK ON RPC (a Range header on /rest/v1/rpc/panel "
    "returns the same first page again); p_after is the RPC cursor, Range/"
    "limit/offset are the view cursor. The local /v1 Flask adapter pages the "
    "SQL itself and answers 400 above its own total; do not carry its rules "
    "over.",
    "An unrecognised metric name is IGNORED, not rejected: the panel comes "
    "back smaller and perfectly plausible. Take metric names from this "
    "catalog's `metrics` map, never from memory.",
    "Option chains require a codneg prefix of at least 3 characters "
    "(api.option_chain); an unfiltered whole-market chain is refused.",
    "CALLER TIERS. Anonymous access is free but deliberately small: panel "
    "accepts at most 3 ids per call, search_funds refuses (22023) when more than 25 funds match, "
    "and option_chain refuses (22023) a chain of more than 200 series and "
    "option_exercises more than 500 exercises. Signing in (GitHub) raises "
    "those to 50 ids, 200 rows, 1000 and 1000 respectively, and the query timeout "
    "from 3s to 8s, and unlocks panel universe mode (p_ids empty + "
    "p_entity_type: a whole family, paged with p_after). Exceeding a "
    "ceiling raises SQLSTATE 22023 naming the limit — nothing is ever "
    "silently truncated to fit. An option chain narrows by a longer prefix "
    "(one expiry month, e.g. PETRL), p_expiry_from or p_trade_date; an "
    "explicit p_limit (1..ceiling) takes a head.",
    "Signing in does NOT raise rows-per-response: the 1000-row cap is a "
    "server-wide PostgREST setting applied identically to every caller. Page "
    "views, and narrow the window on functions, whatever tier you are.",
    "Option rows carry underlying_ticker resolved from the PUBLISHED ISIN "
    "mapping (an option row's ISIN is its underlying's ISIN), never from the "
    "codneg root; it is null when the underlying had no cash print that "
    "session. Termo rows still carry no underlying column.",
    "tpmerc 012/013 are option exercise EVENTS served by option_exercises, "
    "and 017 auction prints by auctions — neither is a quote series; do not "
    "compute returns over them.",
    "fund_quotas rows carry fund_type (etf | fii | fidc | fiagro) from B3's "
    "published CODBDI board code, null when the board has no family signal "
    "(odd lot). equities rows carry share_class (ON/PN/PNA/PNB/PNC/PND) and "
    "governance_segment (NM/N1/N2/MA/M2/MB) parsed from published ESPECI, "
    "never from the ticker suffix.",
    "Each cash instrument type has its own endpoint (equities, bdrs, units, "
    "fund_quotas, cash_securities) — the same rows as quotes, split by the type "
    "derived from published TPMERC/ESPECI. Their grain adds `lot` "
    "(standard = tpmerc 010, odd = 020, block = 021); filter lot=eq.standard for round "
    "lots. quotes itself stays standard-lot only.",
    "Price series stay unified: a codneg has exactly one instrument type, so "
    "quote_history works for any cash ticker without knowing its type first.",
]

# Written against the DEPLOYED surface, which is PostgREST. These were /v1/*
# query strings until v27 — the local Flask adapter's form, which the `agent`
# instructions above themselves describe as "not necessarily deployed", so an
# agent that copied the one section meant to be copyable got a 404 on the
# hosted API. The `format=wide` envelope went with them: it exists only in
# serve/app.py, so the RPC hands back long (id, date, metric, value) rows and
# the pivot is the notebook's job, as `then` now says.
EXAMPLES = [
    {
        "ask": "How does PETR4 relate to delinquency in this FIDC?",
        "call": (
            "POST /rest/v1/rpc/panel "
            '{"p_ids": ["PETR4", "<cnpj>"], '
            '"p_metrics": ["close_return", "delinquency"], "p_freq": "month"}'
        ),
        "then": "Pivot the long rows on (date, id, metric), then a pairwise-complete correlation in the notebook. Do not ffill.",
    },
    {
        "ask": "Rank these funds by latest NAV",
        "call": (
            "POST /rest/v1/rpc/panel "
            '{"p_ids": ["<cnpj>", "<cnpj>"], "p_metrics": ["nav"], '
            '"p_freq": "month"}'
        ),
        "then": "Take the last non-null NAV per id. Keep asset_class in the key: a CNPJ filing under two families returns one row per family.",
    },
    {
        "ask": "Did inflows and quota move together for this FI?",
        "call": (
            "POST /rest/v1/rpc/panel "
            '{"p_ids": ["<cnpj>"], "p_metrics": ["inflows", "quota"], '
            '"p_freq": "month"}'
        ),
        "then": "Correlate the two metrics' series; nulls stay null.",
    },
    {
        "ask": "Spread of two equity closes at month end",
        "call": (
            "POST /rest/v1/rpc/panel "
            '{"p_ids": ["PETR4", "VALE3"], "p_metrics": ["close"], '
            '"p_freq": "month"}'
        ),
        "then": "Subtract the aligned series; a missing month is null, not interpolated.",
    },
    {
        "ask": "Which of these FIDCs is most exposed to one debtor?",
        "call": (
            "POST /rest/v1/rpc/panel "
            '{"p_ids": ["<cnpj>", "<cnpj>", "<cnpj>"], '
            '"p_metrics": ["sacado_top1", "receivables"], "p_freq": "month"}'
        ),
        "then": "Divide sacado_top1 by receivables per row; the debtor is anonymized, so this is a ratio, not a name.",
    },
    {
        "ask": "Did this FIDC's senior tranche deliver what it promised?",
        "call": (
            "POST /rest/v1/rpc/fidc_tranches "
            '{"p_cnpj": "<cnpj>", "p_from": "2025-01-01"}'
        ),
        "then": (
            "Compare performance_realised with performance_expected per "
            "classe_serie in the notebook; both are as filed and can carry "
            "CVM's outliers. History starts 2013-01 (CVM's HIST archive "
            "through 2024-12). Read the aging ladder under it with "
            "fidc_aging; overdue_total is CVM's filed total, not a sum."
        ),
    },
    {
        "ask": "Which FIDCs restated a filing this month, and how late?",
        "call": (
            "POST /rest/v1/rpc/fund_restatements "
            '{"p_tipo_fundo": "FIDC", "p_from": "<month start>"}'
        ),
        "then": (
            "Each row is a re-filed document (versao > 1; modalidade RE is "
            "voluntary, RC was required by CVM). lag_days measures the calendar "
            "gap to a uniquely ordered predecessor when available. A missing "
            "cnpj means no link yet. Never match funds by name. Open "
            "the versions with fund_documents' source_url."
        ),
    },
    {
        "ask": "What did this FIDC change when it restated its December informe?",
        "call": (
            "POST /rest/v1/rpc/fund_restatement_diff "
            '{"p_fnet_id": <fund_restatements.fnet_id>}'
        ),
        "then": (
            "One row per field that differs from previous_fnet_id, text as "
            "printed, delta on numeric leaves (delinquency, PL, quota values). "
            "Check both document IDs and the fund against fund_restatements. "
            "Only diff_status 'compared' with n_fields_changed = 0 supports "
            "no field changes. match_basis 'position' "
            "rows are approximate. Open both versions with source_url and "
            "previous_source_url."
        ),
    },
    {
        "ask": "Which FIDCs keep filing their monthly informe late?",
        "call": (
            "POST /rest/v1/rpc/screen_late_filers "
            '{"p_family": "fidc"}'
        ),
        "then": (
            "Each row is a SIGNAL: a fund whose first FNET delivery of the "
            "informe mensal came at least p_min_days_late days after the "
            "deadline in deadline_rule (Resolução CVM 175, cited on the row) in "
            "at least p_min_late of the last 12 measured months. It says nothing "
            "about extensions CVM may have granted, and a month missing from "
            "the register is not counted. Open the filings with "
            "fund_documents(cnpj) and check screen_silent_filers for funds "
            "that stopped filing altogether."
        ),
    },
    {
        "ask": "What material facts has PETR4 published this year?",
        "call": (
            "POST /rest/v1/rpc/company_events "
            '{"p_id": "PETR4", "p_category": "Fato Relevante", "p_from": "<year start>"}'
        ),
        "then": (
            "One row per protocol at its newest version, text as filed; open "
            "source_url for the document on CVM's RAD. Filings CVM published "
            "without a protocol number (all before 2015) are not held, so an "
            "empty early window is that limit, not a quiet company."
        ),
    },
    {
        "ask": "How did CDI and the Selic target move over the last year?",
        "call": (
            "POST /rest/v1/rpc/macro_series "
            '{"p_series": "CDI"}  then  {"p_series": "SELIC_META"}'
        ),
        "then": (
            "Read `unit` first: CDI is % per business day, SELIC_META % a.a. "
            "Compound or annualise in the notebook and say so. For PTAX buy "
            "and sell per currency call ptax; for IPCA call inflation."
        ),
    },
    {
        "ask": "What is the DI curve pricing, and how has the one-year point moved?",
        "call": (
            "POST /rest/v1/rpc/future_curve {}  then  "
            "POST /rest/v1/rpc/curve_history "
            '{"p_curve": "PRE", "p_tenor_days": 360}'
        ),
        "then": (
            "future_curve lists every DI1 contract of the newest session: "
            "settlement_rate is % a.a. on 252 business days and the quote "
            "columns are rates too (p_root DOL or WDO lists the dollar "
            "futures instead, quoted in price, BRL per USD 1,000, with "
            "settlement_rate NULL). curve_history is B3's own fixed 360-day "
            "vertex of PRE, never an interpolation; any other tenor means "
            "reading curve and interpolating in the notebook. The long end "
            "of every curve is B3's extrapolation, not a price."
        ),
    },
    {
        "ask": "Just give me the panel; I will run a factor model",
        "call": (
            "POST /rest/v1/rpc/panel "
            '{"p_ids": ["PETR4", "VALE3", "<cnpj>"], '
            '"p_metrics": ["close_return", "nav"], "p_freq": "month"}'
        ),
        "then": "Model in the notebook from the long rows. Anonymous callers are capped at 3 ids — a 4th raises 22023, it is not trimmed.",
    },
    {
        "ask": "Is core inflation running above the headline?",
        "call": (
            "POST /rest/v1/rpc/inflation "
            '{"p_family": "core"}'
        ),
        "then": (
            "Rows are monthly changes in percent as published, one per "
            "(month, series); acc_12m is the trailing twelve chained and NULL "
            "until a series has twelve consecutive months. Put IPCA "
            "(p_series='IPCA', or family headline) beside them; never annualise "
            "a single month."
        ),
    },
    {
        "ask": "What moved the IPCA last month?",
        "call": (
            "POST /rest/v1/rpc/inflation_items "
            '{"p_level": 1, "p_from": "<month start>"}'
        ),
        "then": (
            "contribution is weight × change_month / 100 in percentage points; "
            "the nine level-1 rows sum to the headline to rounding. Drill with "
            "p_level=2..4 and p_item=<structure number> — but sum ONE level at "
            "a time, a group and its subgroups are the same money twice."
        ),
    },
    {
        "ask": "Which FIDCs match the evergreen-aging screen?",
        "call": "POST /rest/v1/rpc/screen_evergreen_aging {}",
        "then": (
            "Each row is a SIGNAL, not a finding: it carries `screen` and "
            "`params` (the thresholds it crossed). Read `screens.evergreen_aging."
            "meaning` for what else looks the same, then take the cnpjs to "
            "fund_nav or panel and the fund's own filings before saying "
            "anything about it."
        ),
    },
    {
        "ask": "Which names are most heavily shorted right now?",
        "call": (
            "GET /rest/v1/short_interest"
            "?trade_date=eq.<the trade_date coverage() reports>"
            "&float_basis=eq.index_free_float"
            "&order=pct_float.desc&limit=25"
        ),
        "then": (
            "A view, not an RPC: filter and page it with PostgREST syntax. "
            "The float_basis filter is REQUIRED for a ranking — index_free_float "
            "and shares_outstanding are different denominators and sorting them "
            "together is meaningless. Read the ratchet constraint before calling "
            "the window short."
        ),
    },
    {
        "ask": "Who was borrowing PETR4 last session, and was it real demand?",
        "call": (
            "GET /rest/v1/lending_participants"
            "?ticker=eq.PETR4&trade_date=eq.<session>"
            "&order=quantity_borrowed.desc"
        ),
        "then": (
            "broker_code is the INTERMEDIARY, never the owner. Compare "
            "internal_qty against quantity_lent + quantity_borrowed per broker: "
            "a high internal share is that broker crossing its own clients, not "
            "a position it took."
        ),
    },
    {
        "ask": "What did foreign investors do this month?",
        "call": (
            "GET /rest/v1/investor_flow"
            "?investor_type=eq.<type>&reference_date=gte.<month start>"
            "&order=reference_date.asc"
        ),
        "then": (
            "Check flow_basis on every row first. 'unknown_opening_snapshot' "
            "rows carry NULL flows by construction — drop them, never read them "
            "as zero. Values are R$ thousands, differenced from a month-to-date "
            "snapshot published T+2."
        ),
    },
]

AGENT_INSTRUCTIONS = (
    "You are querying Silo, a Brazilian public-markets warehouse (CVM funds, "
    "B3 COTAHIST cash quotes, options and termo, the B3 securities-lending "
    "and investor-flow group, B3's DI1 and dollar futures and reference-rate curves, "
    "and Brazilian inflation — BACEN's IPCA series "
    "and IBGE's item tree with weights). Call catalog once and cache "
    "it. Resolve names with lookup, then fetch a panel. The primitive "
    "is a panel (id, date, metric, value). Correlation, ranking, spreads, "
    "regressions and other relations are reductions of that panel — compute "
    "them in the notebook. Do not fabricate ids, fills, or ticker-CNPJ "
    "matches. "
    "TWO SURFACES, AND THEY DIFFER: the DEPLOYED api is Supabase PostgREST — "
    "POST /rest/v1/rpc/<function> with a JSON body of p_-prefixed named "
    "arguments (arrays stay arrays), views at GET /rest/v1/<view>, header "
    "`apikey`. The /v1/* routes in `endpoints` are an optional local Flask "
    "adapter (serve/app.py) that is not necessarily deployed; its query-string "
    "form and its `format=wide` envelope exist ONLY there. Prefer the "
    "postgrest section unless you know the /v1 adapter is running. Read the "
    "row-cap constraint: EVERY function REFUSES (SQLSTATE 22023) a window "
    "over 1000 rows instead of trimming it — page panel, quote_history and "
    "fund_nav with p_after, narrow the rest. fund_nav also needs "
    "p_entity_type to page. The GET views still cut at 1000 and keep the "
    "OLDEST rows, so READ THE Content-Range RESPONSE HEADER on those: "
    "`0-999/*` is the only thing that tells you. BEFORE READING A NULL AS A "
    "GAP, call coverage() and metric_coverage(): a null outside a family's "
    "column set is not applicable, and a metric absent from metric_coverage() "
    "is one that family never files. coverage().as_of is the newest ELAPSED "
    "period; newest_period can sit in the future when a family files "
    "forward-dated (FIP is keyed 31-December), so never read it as freshness. "
    "PRICE IS THE DEFAULT, everything else is opt-in: panel with no p_metrics "
    "returns `close_adj` (split-, grouping- and bonus-adjusted) for share and "
    "unit tickers, `close` for other tickers and `nav` for CNPJs, and "
    "quote_history with no p_fields returns ticker, trade_date and close_adj; "
    "that is the call to make unless you actually need another measure — name "
    "metrics or fields explicitly only when you will use them (p_fields=['close'] "
    "for the raw close). A close_adj window SILO cannot adjust is refused with "
    "the cause, never served raw. The wide endpoints are the exception and "
    "behave the other way round: quote_latest and the views return their full "
    "OHLCV/identity row every time, so trim them with PostgREST `?select=` "
    "(e.g. `?select=ticker,trade_date,close`) rather than pulling 22 columns to "
    "read one. See `defaults`."
)

# What a caller gets when it asks for nothing. Machine-readable because an
# agent that has to infer the default from prose will instead request every
# metric it can see — which is how a price lookup turns into seven columns of
# fund accounting it never reads.
# quote_history's selectable fields (p_fields) and their JSON types, the same
# list as api.quote_history_fields() in 19_api_contract.sql;
# tests/test_quote_history_contract.py pins the two together.
QUOTE_HISTORY_FIELDS: Dict[str, str] = {
    "ticker": "string",
    "trade_date": "date",
    "close_adj": "number",
    "close": "number",
    "open": "number",
    "high": "number",
    "low": "number",
    "average": "number",
    "bid": "number",
    "ask": "number",
    "close_unit": "number",
    "trades": "integer",
    "quantity": "number",
    "volume": "number",
    "quotation_factor": "integer",
    "board": "string",
    "isin": "string",
    "short_name": "string",
    "spec": "string",
    "currency": "string",
    "asset_class": "string",
    "source": "string",
    "coverage_start": "date",
    "coverage_end": "date",
    "prior_no_trade_sessions": "integer",
    "events_proven_at": "string",
    "data_revision": "string",
    "close_total_return": "number",
    "close_total_return_null_reason": "string",
    "market": "string",
    "term_days": "string",
    "contract_price": "number",
    "contract_expiry": "date",
    "contract_correction": "string",
    "contract_points": "number",
    "contract_points_raw": "string",
    "distribution_number": "string",
    "fetched_at": "string",
}

DEFAULTS = {
    "principle": "price by default; every other measure is opt-in",
    "panel": {
        "metrics": ["close", "close_adj", "nav"],
        "means": "p_metrics omitted: close_adj for share and unit tickers, close for every other ticker, option and termo, settlement_rate for futures, nav for cnpj ids; an explicit list is served as asked, and a metric absent for an id type simply yields no rows",
        "grain": "(id, asset_class, date, metric) — a CNPJ filing under two families yields one row per family; p_entity_type narrows to one",
        "to_widen": "pass p_metrics explicitly, e.g. p_metrics=['close','volume']",
    },
    "quote_history": {
        "fields": ["ticker", "trade_date", "close_adj"],
        "means": "one JSON object per session with only the selected keys; ticker and trade_date are in every row",
        "to_widen": "pass p_fields, e.g. p_fields=['close','volume'] for the raw close and volume; an unknown name refuses (22023)",
        "precision": "prices are decimals as published (6 decimal places on the tape); close_adj is rounded to 6 decimal places",
        "available": QUOTE_HISTORY_FIELDS,
    },
    "wide_endpoints": {
        "which": ["quote_latest", "fund_nav", "api.quotes and the typed views"],
        "behaviour": "fixed full row (OHLCV + identity); the column list cannot vary by argument",
        "to_narrow": "PostgREST ?select=, e.g. /rest/v1/rpc/quote_latest?select=ticker,trade_date,close",
    },
}


# Every ceiling a caller can hit, as numbers. The prose constraints above say
# the same things; this is the copy an agent can read without parsing a
# sentence. tests/test_api_contract_sql.py pins each tier number to the CASE
# api.caller_tier() expression in 19_api_contract.sql, so this block cannot
# quietly lag the SQL.
LIMITS = {
    "rows_per_response": {
        "value": 1000,
        "scope": (
            "every response, every tier — PostgREST db-max-rows, a server-wide "
            "setting; signing in does not change it"
        ),
        "kept": "the OLDEST rows; a cut-short series looks like one that simply ends",
        "detect": (
            "the Content-Range response header: `0-999/*` is a truncated page; "
            "send `Prefer: count=exact` and it reads `0-999/<total>`"
        ),
        "paging": {
            "views": "limit/offset (and Range) page normally on GET /rest/v1/<view>",
            "rpc": (
                "does not page: a Range on /rest/v1/rpc/<function> returns the "
                "first page again — narrow p_from/p_to, ids or metrics instead"
            ),
        },
    },
    "page": {
        "size": 1000,
        # Every set-returning function, split by what it offers ABOVE one page.
        "all": list(_CAPPED_FUNCTIONS),
        # The protocol every cursor below shares.
        "cursor_protocol": (
            "p_after: null = whole result (refused above 1000 rows); "
            "'' = first page; the function's key copied from the last row = "
            "the next page; a page shorter than 1000 is the last"
        ),
        "functions": {
            "paged": _PAGED_CURSORS,
            "raise_only": [n for n in _CAPPED_FUNCTIONS if n not in _PAGED_CURSORS],
        },
        "over_cap": (
            "SQLSTATE 22023 naming the function — nothing is trimmed to fit. "
            "The message says WHY (one 1000-row page; SILO never returns a "
            "silently truncated result) and HOW for that function (page with "
            "p_after, narrow p_from/p_to, take an explicit p_limit head, "
            "raise a screen's "
            "thresholds); PostgREST also returns the two halves as `details` "
            "and `hint`"
        ),
        "no_sentinel": (
            "there is no cap+1 row to count any more. The old 5001 (series) "
            "and 100001 (panel) sentinels were unobservable on the hosted API, "
            "because PostgREST cuts every response at 1000 rows long before "
            "either is reached; they are gone, and the 22023 replaces them"
        ),
    },
    "tiers": {
        "anon": {
            "panel_ids": 3,
            "panel_universe": False,
            "search_funds_rows": 25,
            "option_chain_rows": 200,
            "option_exercises_rows": 500,
            "statement_timeout_seconds": 3,
        },
        "authenticated": {
            "panel_ids": 50,
            "panel_universe": True,
            "search_funds_rows": 200,
            "option_chain_rows": 1000,
            "option_exercises_rows": 1000,
            "statement_timeout_seconds": 8,
        },
        "exceeding_an_id_ceiling": (
            "SQLSTATE 22023 naming the limit — a panel is never silently "
            "trimmed to fit"
        ),
        "how_to_sign_in": (
            "GitHub at https://silo-bz-deloslabs.vercel.app/signin.html; send "
            "the JWT as `Authorization: Bearer <jwt>` beside `apikey` (the SDK "
            "takes it as token= or SILO_TOKEN)"
        ),
    },
}


# Which fund_nav columns (and therefore which panel metrics) each family
# actually files. Read off fact_fund_monthly's per-family arms in
# 04_fact_fund_monthly.sql, where every column outside a family's list is
# `NULL::<type> AS <col>` by construction. tests/test_api_contract_sql.py
# parses those arms and fails if this block drifts from the SQL, and pins
# every fund metric's asset_class list in METRICS to the same source.
APPLICABILITY = {
    "fund_nav": {
        "rule": (
            "every family returns the same eleven columns; a null OUTSIDE the "
            "family's list below is set by construction (not applicable), a "
            "null INSIDE it is a blank in that month's filing"
        ),
        "columns_by_family": {
            "fi": ["nav", "quota", "quotaholders", "inflows", "redemptions"],
            "fidc": ["nav", "delinquency"],
            "fiagro": ["nav", "delinquency"],
            "fii": ["nav", "quotaholders", "monthly_yield", "assets"],
            "fip": ["nav"],
        },
        "period_convention": {
            "fi": "first day of the month",
            "fidc": "last day of the month",
            "fiagro": "first day of the month",
            "fii": "first day of the month",
            "fip": "31-Dec of the filing year (annual)",
        },
        "panel_metric_names": {"monthly_yield": "yield"},
    },
    # The three concentration metrics read the FIDC informe's own tabs
    # (cvm_fidc_setor, cvm_fidc_sacado — migration 38), which only FIDCs
    # file. tests/test_api_contract_sql.py pins every cnpj metric's family
    # list to the union of these blocks.
    "fidc_concentration": {
        "rule": (
            "receivables, sacado_top1 and sacado_top25 exist for fidc only; "
            "a fund of any other family simply has no rows for them"
        ),
        "columns_by_family": {
            "fidc": ["receivables", "sacado_top1", "sacado_top25"],
        },
        "starts": {
            "receivables": "2013-01 (tab II)",
            "sacado_top1": "2013-01 (tab VIII)",
            "sacado_top25": "2013-01 (tab VIII)",
        },
    },
}

# Points where a served series changes meaning mid-stream because the SOURCE
# format changed. A caller that chain-links across one of these fabricates a
# move the market never made. Each entry is also carried as prose on the
# matching coverage() row's `notes` column (19_api_contract.sql).
REGIME_BREAKS = [
    {
        "dataset": "funds_fidc",
        "column": "delinquency",
        "boundary": "2020-11-30",
        "before": (
            "through 2020-10-31 delinquency comes from CVM's HIST tab VI, which "
            "has no row for some funds in some months: such a fund, or a blank "
            "cell, is null (about 70% to 93% of fidc rows carry a value) — not "
            "zero, not clean books, not a missing month"
        ),
        "after": (
            "from 2020-11-30 tab VI is filed for every fund and delinquency is on "
            "every row (a fund with no delinquent receivables files 0). It is the "
            "same filed field from 2013-01 to date: TAB_VI_B_VL_DIRCRED_INAD, from "
            "the HIST archive through 2024-12 and the monthly informe from 2025-01"
        ),
        "never": (
            "read a pre-2020-11 null as zero or fill it, or compare a count of "
            "reporting funds across 2020-10 → 2020-11; the filed values on both "
            "sides are the same measure"
        ),
    },
]


# Research metadata per dataset (v100, #1455, spec docs/waves/specs/F1.md):
# one entry for every dataset name api.coverage() reports, so an agent knows
# before it pulls a series how it is sampled, whether dead entities stay and
# whether a re-filing replaced what was there. tests/test_catalog_research.py
# reads the names from the coverage() SQL and fails on a missing or extra key.
#
#   frequency               list of day, week, month, quarter, year, event, snapshot
#   survivorship_bias_free  true only where the landing table keeps every entity
#                           of each published file (upsert only, nothing deleted
#                           on re-ingest, migration 07) and the served route
#                           applies no current-status filter. null = not
#                           measured, including every series with no entity
#                           universe (rates, inflation, FX, aggregates) and the
#                           B3 ratchet tables. Never a guess.
#   point_in_time           about STORAGE: true when SILO keeps each filed
#                           version or capture beside the earlier one (a key
#                           with versao, SGS `ativo`, one fnet_id per version,
#                           retained captures), false when a re-filing or
#                           refetch overwrites the stored row, null when the
#                           families of one dataset disagree or no version order
#                           exists. A gotcha says when the served route shows
#                           only the newest version.
#   gotchas                 0 to 5 traps, each restated from coverage().notes,
#                           REGIME_BREAKS, CONSTRAINTS or docs/agents/dataset-notes.md.
RESEARCH_FREQUENCIES = ("day", "week", "month", "quarter", "year", "event", "snapshot")

_RATCHET = "RATCHET: B3 keeps ~21 business days and publishes no archive; history starts at SILO's first capture"
_FIDC_HIST = "CVM's yearly HIST archive through 2024-12, the monthly informe from 2025-01"
_FII_VERSIONS = "FII keeps every filed version (versao) and serves the newest; FI, FIDC and FIAGRO overwrite on re-filing"

RESEARCH: Dict[str, Dict[str, Any]] = {
    "quotes": {
        "frequency": ["day"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "COTAHIST prices are unadjusted for splits and distributions; close_adj needs the issuer's corporate-event sweep proof",
            "quote_history refuses a window that starts before an instrument's first session; a session missing inside the coverage is a session with no trade",
            "fixed income ETFs trade in segment FORWARD, which COTAHIST does not carry: read trade_consolidated_history",
        ],
    },
    "derivatives": {
        "frequency": ["day"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "options (tpmerc 070/080) and termo (030) from the COTAHIST file, prices as published, unadjusted",
            "COTAHIST has no futures: its DOL* codes are ETFs and a BDR; futures are di_futures and dollar_futures",
        ],
    },
    "funds": {
        "frequency": ["snapshot"],
        "survivorship_bias_free": True,
        "point_in_time": None,
        "gotchas": [
            "one row per (cnpj, family), built from the filings themselves and rebuilt on every analytical apply",
            "ETFs in cvm_etf_registry are carved out of the FI universe",
            _FII_VERSIONS,
        ],
    },
    "fund_nav": {
        "frequency": ["month", "year"],
        "survivorship_bias_free": True,
        "point_in_time": None,
        "gotchas": [
            "a null outside the family's column list in catalog().applicability is not applicable, not missing",
            "period convention differs by family: fi, fii and fiagro the first of the month, fidc the month-end, fip 31-December",
            _FII_VERSIONS,
        ],
    },
    "funds_fi": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "the monthly row reduces the daily informe (cvm_fi_diario, from 2019)",
            "ETFs in cvm_etf_registry are excluded",
        ],
    },
    "funds_fidc": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "delinquency regime break at 2020-11-30: a null before it is not zero (catalog().regime_breaks)",
            "CVM's FIDC files carry no version; a restatement is visible only through fund_restatements (FNET)",
            "nav is tab IV's filed PL; a month with no valid filed PL is NULL",
        ],
    },
    "funds_fiagro": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "history starts 2025-05",
        ],
    },
    "funds_fii": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": True,
        "gotchas": [
            "every filed version is kept (versao); readers get the newest through vw_fii_mensal_latest",
            "quotaholders, monthly_yield and assets come from the complemento subtype only",
        ],
    },
    "funds_fip": {
        "frequency": ["year"],
        "survivorship_bias_free": True,
        "point_in_time": None,
        "gotchas": [
            "files annually, keyed to 31-December: newest_period can sit in the future, so never read it as freshness",
            "a restated (fund, date, class) is stored beside the original, told apart only by a row hash, with no version order",
        ],
    },
    "financials": {
        "frequency": ["quarter", "year"],
        "survivorship_bias_free": True,
        "point_in_time": True,
        "gotchas": [
            "ITR and DFP print the prior-year comparative (ordem_exerc PENÚLTIMO) beside the period; the api serves ÚLTIMO only",
            "api.financials serves the newest version; api.financial_statement_history serves every stored version",
            "net income is conta 3.11 only, never a 3.09 fallback",
            "money lines are absolute reais (the published value times escala_moeda); EPS (3.99) is reais per share, unscaled",
            "a ticker resolves only through an active listing; reach a delisted company by cnpj or cd_cvm",
        ],
    },
    "fii_property_history": {
        "frequency": ["quarter"],
        "survivorship_bias_free": True,
        "point_in_time": True,
        "gotchas": [
            "CVM publishes no stable property id; row_hash is source-row identity only",
            "NULL measurements stay missing, never zero",
        ],
    },
    "focus_expectations": {
        "frequency": ["week"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "not a vintage archive: a correction outside the daily 30-day refresh is not kept",
            "baseCalculo=0 and unsmoothed 12-month inflation are pinned",
        ],
    },
    "anbima_classes": {
        "frequency": ["month"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [],
    },
    "fidc_cedentes": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "tab I exists from 2019-11",
            "share_pct is a percent of the block, not of the fund",
            "cedente_id is checksum-verified at ingest; placeholders are dropped, never coerced",
        ],
    },
    "fidc_sacados": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "the 25 largest debtors, anonymized as (rank, value); seq is CVM's rank as filed, never recomputed",
        ],
    },
    "fidc_sectors": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "receivables by sector are a hierarchy (fidc_portfolio.parent); TOTAL is the panel metric receivables",
        ],
    },
    "fidc_scr": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "tab X exists from 2023-10: an earlier month has no rows, not zero-graded ones",
        ],
    },
    "fidc_tranches": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "percent fields carry CVM's outliers (1e14 and more), never rescaled",
            "flows keep CVM's TP_OPER labels verbatim",
            _FIDC_HIST,
        ],
    },
    "fidc_aging": {
        "frequency": ["month"],
        "survivorship_bias_free": True,
        "point_in_time": False,
        "gotchas": [
            "overdue_total is CVM's filed total, not a sum of the bands",
            _FIDC_HIST,
        ],
    },
    "short_interest": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            _RATCHET,
            "read pct_float with float_basis: index_free_float and shares_outstanding are different denominators",
            "pct_float and days_to_cover are NULL, never 0, when the denominator is missing or the name did not trade",
        ],
    },
    "short_interest_by_sector": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            _RATCHET,
            "tickers with no B3 sector are bucketed as Não classificado, not dropped",
        ],
    },
    "lending_trades": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            _RATCHET,
            "rate_pct is quantity-weighted; B3's own published average weights by number of trades",
            "about three quarters of the tape is a broker crossing with itself (internal_trades)",
        ],
    },
    "lending_participants": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            _RATCHET,
            "broker_code is the intermediating participant, never the beneficial owner",
        ],
    },
    "investor_flow": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            _RATCHET,
            "daily figures are a first difference of a month-to-date snapshot, never across a month boundary",
            "unknown_opening_snapshot rows are NULL by construction; never read or sum them as zeros",
            "values are R$ thousands, published T+2",
        ],
    },
    "inflation": {
        "frequency": ["month"],
        "survivorship_bias_free": None,
        "point_in_time": True,
        "gotchas": [
            "superseded SGS values are retained only since migration 96 (#1304), earlier revisions were overwritten; the api serves the active value",
            "acc_12m is derived: the trailing twelve changes chained, NULL unless all twelve are present and consecutive",
            "IPCA-15 is the mid-month preview, not a revision",
            "group codes 1640..1643 are Comunicação, Saúde, Despesas pessoais, Educação",
        ],
    },
    "inflation_items": {
        "frequency": ["month"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "SIDRA item codes changed with the 2020-01 structure; item_number and names are the continuity",
            "sum contributions within one level only",
            "no item tree exists before 2012-01",
        ],
    },
    "fnet_documents": {
        "frequency": ["event"],
        "survivorship_bias_free": None,
        "point_in_time": True,
        "gotchas": [
            "each version is its own fnet_id; status (AC/IC/CC) is as of fetched_at",
            "history begins at first capture or backfill, not at FNET's own start",
            "fund links come from a periodic per-fund sweep, so recent documents may have no cnpj yet",
            "delivery dates describe filings, while computed comparisons can arrive later and be replaced",
        ],
    },
    "company_events": {
        "frequency": ["event"],
        "survivorship_bias_free": None,
        "point_in_time": True,
        "gotchas": [
            "a filing without a protocol number is not held, so no year is complete and nothing before 2015 is held",
            "the api serves each protocol at its newest version",
            "the period is the delivery date",
        ],
    },
    "macro_series": {
        "frequency": ["day", "month"],
        "survivorship_bias_free": None,
        "point_in_time": True,
        "gotchas": [
            "superseded SGS values are retained only since migration 96 (#1304), earlier revisions were overwritten; the api serves the active value",
            "SELIC_META is published ahead to the next Copom date, so newest_period can sit in the future",
            "cadences differ by series: read a series' own last row before calling it late",
            "NFSP positive = deficit",
        ],
    },
    "ptax": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "the last bulletin of the day received is kept; the bulletin type is not stored",
            "BRL per one unit of the currency",
        ],
    },
    "di_futures": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "DI1 is quoted in rate (% a.a. on 252 business days); settlement_price is the PU",
            "from 2018-01-02: B3's older reports are empty",
        ],
    },
    "dollar_futures": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "quoted in price, BRL per USD 1,000; settlement_rate is NULL",
            "2021-01-04 and 2021-06-10 hold no session",
        ],
    },
    "reference_curves": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "past the anchoring contract's last maturity B3 extrapolates the last forward rate: those vertices are not prices",
            "DOC is linear on 360 days; DPL is a real rate",
        ],
    },
    "index_history": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "levels as published, total-return per B3, not adjusted: compare with close_total_return, never close_adj",
            "divisor_step marks a re-scaling session, where a level ratio is not a return",
        ],
    },
    "trade_consolidated_history": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "the close is last_price; ref_price is a reference, never a close",
            "no opening price in the source",
            "prices are not adjusted for distributions, so a return from last_price is price-only",
            "the source's retention edge was 2025-06-10, so history cannot start earlier",
        ],
    },
    "credit_market_history": {
        "frequency": ["day"],
        "survivorship_bias_free": None,
        "point_in_time": True,
        "gotchas": [
            "captures are retained and p_as_of selects by SILO's capture time, not B3's original publication time",
            "the span does not certify gap-free history",
            "reference prices are not trades; no yield, outstanding or coupon-adjusted return",
        ],
    },
    # v101 (#1459): the three datasets of 56_api_banks_insiders_governance.sql.
    "bank_financials": {
        "frequency": ["quarter"],
        "survivorship_bias_free": None,
        "point_in_time": False,
        "gotchas": [
            "values as IF.data publishes them; a refetched quarter overwrites the stored one, and NULL is a value IF.data did not give, never 0",
            "institution types are never merged: 1 and 2 hold conglomerates and independent institutions, 3 individual institutions, 4 institutions with FX operations",
            "the id is an IF.data code (8 digits, or C + 7 digits for a conglomerate); no CNPJ is mapped to a code",
            "labels (report, column) are per quarter and can change between quarters",
        ],
    },
    "insider_trades": {
        "frequency": ["month"],
        "survivorship_bias_free": None,
        "point_in_time": True,
        "gotchas": [
            "CONSOLIDATED BY GROUP (controllers, directors, board, fiscal council, related people): no person is identified",
            "every filed version is stored; insider_trades serves only the current (newest) version of each month",
            "quantity can be negative (lent or sold options); a balance row has NULL date, price and volume",
            "the daily run reads the current and previous year, so an older month's new version lands only with a backfill",
        ],
    },
    "company_governance": {
        "frequency": ["year"],
        "survivorship_bias_free": None,
        "point_in_time": True,
        "gotchas": [
            "CVM's ZIP holds only the newest version of each FRE; older versions exist only where SILO stored them, and the api serves the newest",
            "one row shape for four sections: a column the section does not file is NULL on its rows",
            "pay rows repeat the company total in company_total_pay; exact repeat rows are kept as filed",
            "names are served as filed, but a name cell holding 11 or more digits (a CPF or a CNPJ) is NULL; no CPF, birth date or free text is served; a legal entity's CNPJ is served, a person's document never",
        ],
    },
}


# The forensic screens (v31), served by 23_api_screens.sql. SIGNALS, NOT
# VERDICTS: `meaning` says what crossing the threshold measures AND what else
# produces the same pattern, because a screen that only says the first half is
# an accusation. `params` are the defaults — the dashboard's own calls — and
# `bounds` the ranges outside which the SQL raises 22023. `filters` narrow the
# output without changing the screen. tests/test_api_screens_contract.py pins
# params to the SQL DEFAULTs and to the dashboard sources, and every row the
# function returns carries `screen` and `params` beside its own columns.
SCREENS: Dict[str, Dict[str, Any]] = {
    "forced_sellers": {
        "function": "signal_forced_sellers",
        "family": "credit",
        "source": "CVM FI daily flow filings and identifiable CDA positions",
        "grain": "one credit instrument and, when filed, quota subclass for the selected holdings month",
        "params": {"p_asset_type": None, "p_min_outflow_pct": 3.0, "p_limit": 15},
        "bounds": {"p_min_outflow_pct": "0..100 as percent of opening NAV", "p_limit": "1..1000"},
        "meaning": (
            "At least 30% of identifiable fund-held units were filed by funds with net outflows "
            "strictly above the requested threshold in either the 15-day or 30-day window. "
            "Holdings and flows have separate dates. The rows show a liquidity exposure lead."
        ),
    },
    "mark_dispersion": {
        "function": "signal_mark_dispersion",
        "family": "credit",
        "source": "CVM CDA, exact filed ISIN and position quantity",
        "grain": "one instrument and holdings month",
        "params": {"p_asset_type": None, "p_min_dispersion_bps": None, "p_limit": 15, "p_basis": None},
        "bounds": {"p_basis": "peer_median when a threshold is supplied", "p_limit": "1..1000"},
        "meaning": (
            "Compares unit marks filed by different funds for the same instrument. The spread is "
            "scaled by the peer median and checks for mark dispersion. Comparable par and an "
            "approved indicative benchmark are unavailable in this result."
        ),
    },
    "carveout_radar": {
        "function": "signal_carveout_events",
        "family": "fii / fidc / securitization",
        "source": "FNET filing metadata and CVM periodic filings",
        "grain": "one source-backed filing observation, refiling count or period comparison",
        "params": {"p_focus": None, "p_days_back": 90, "p_limit": 15},
        "bounds": {"p_days_back": "1..90 calendar days", "p_limit": "1..1000"},
        "meaning": (
            "Flags filing metadata terms, repeated linked refilings, a jump in overdue receivables "
            "as a share of NAV, and recent securitization statuses as filed. Read each observation "
            "with its source date, exact record key and coverage."
        ),
    },
    "zombie_growth": {
        "function": "screen_zombie_growth",
        "family": "fidc",
        "source": "cvm_fidc_aging (tab VI total) and cvm_fidc_mensal, one aging month",
        "grain": "one row per FIDC in the chosen aging month",
        "params": {"p_period": None, "p_min_delinq_pct": 5, "p_min_aum": 1000000},
        "bounds": {
            "p_period": "an aging month-end; null = the latest aging period",
            "p_min_delinq_pct": "0..100, percent of NAV",
            "p_min_aum": ">= 0, BRL",
        },
        "dashboard": "/suspicious",
        "meaning": (
            "Delinquent receivables above p_min_delinq_pct of NAV while NAV stays "
            "above p_min_aum: credit going bad inside a fund that still carries "
            "meaningful money. The same pattern comes from a distressed-credit "
            "mandate, a fund in orderly wind-down, or one late payer in a small "
            "book. delinquency_pct is delinquency / NAV, and can exceed 100."
        ),
    },
    "captive_vehicles": {
        "function": "screen_captive_vehicles",
        "family": "fii",
        "source": "cvm_fii_mensal (complemento), trailing window from today",
        "grain": "one row per FII",
        "params": {"p_lookback_months": 3, "p_max_investors": 10, "p_min_aum": 50000000},
        "bounds": {
            "p_lookback_months": "1..36",
            "p_max_investors": "1..1000; flagged when the window minimum is below it",
            "p_min_aum": ">= 0, BRL, against the window maximum NAV",
        },
        "dashboard": "/suspicious",
        "meaning": (
            "An FII whose NAV peaked above p_min_aum while its quotaholder count "
            "never reached p_max_investors in the window: a large vehicle held by "
            "a handful of investors. Exclusive and family-office FIIs are legal "
            "and look exactly like this."
        ),
    },
    "evergreen_aging": {
        "function": "screen_evergreen_aging",
        "family": "fidc",
        "source": "cvm_fidc_aging, trailing window from today, funds with > R$100k delinquent",
        "grain": "one row per FIDC",
        "params": {"p_lookback_months": 12, "p_min_longtail_pct": 70, "p_max_variation_pp": 10},
        "bounds": {
            "p_lookback_months": "3..36",
            "p_min_longtail_pct": "0..100, share of delinquency overdue > 1080 days",
            "p_max_variation_pp": "0..100 percentage points across the window",
        },
        "dashboard": "/suspicious",
        "meaning": (
            "Receivables overdue more than 1080 days stay a large and nearly "
            "constant share of delinquency: old credit neither written off nor "
            "recovered, the pattern of rolled rather than resolved receivables. "
            "A slow judicial recovery, or a policy of not writing off, looks the "
            "same. months_observed counts the aging months actually filed."
        ),
    },
    "overdue_securit": {
        "function": "screen_overdue_securit",
        "family": "securit",
        "source": "cvm_securit_serie, each series' newest monthly filing",
        "grain": "one row per series (instrument_type, securitizer, code, series number)",
        "params": {"p_min_volume": 100000},
        "bounds": {"p_min_volume": ">= 0, BRL paid in"},
        "dashboard": "/suspicious",
        "meaning": (
            "A CRI/CRA/other series past its filed maturity whose newest filing "
            "still reports a non-terminal status (not Cancelado, Vencido, "
            "Liquidado or Encerrado). The FILING is stale; the screen cannot say "
            "whether the series was extended, renegotiated, not yet re-filed or "
            "is in silent default. status is served as filed. The series number "
            "is not a column, so two series under one instrument_code read as "
            "two rows with the same identity."
        ),
    },
    "dormant_funds": {
        "function": "screen_dormant_funds",
        "family": "fi",
        "source": "fact_fund_monthly (fi), anchored on latest_complete_period('fi')",
        "grain": "one row per FI class",
        "params": {"p_lookback_months": 3, "p_dormancy": None, "p_min_nav": None},
        "bounds": {"p_lookback_months": "2..12"},
        "filters": {
            "p_dormancy": "empty_shell | parked_capital; null = both (output filter)",
            "p_min_nav": "keep last_nav >= this, BRL; null = no floor (output filter)",
        },
        "dashboard": "/dormant",
        "meaning": (
            "An FI class that filed every month of the window with zero "
            "subscriptions and zero redemptions. empty_shell: no quotaholder at "
            "all — a registered, filing vehicle holding nobody's money. "
            "parked_capital: quotaholders present, no money in or out — "
            "exclusive and closed structures look exactly like this. A month "
            "with unreported flows or quotaholders disqualifies the fund rather "
            "than counting as zero. FI only: the other families file no monthly "
            "flows. parked_capital alone exceeds one page; pin p_dormancy and "
            "walk p_min_nav bands."
        ),
    },
    "dormant_trend": {
        "function": "screen_dormant_trend",
        "family": "fi",
        "source": "fact_fund_monthly (fi), the dormant_funds screen at every month-end",
        "grain": "one row per month",
        "params": {"p_lookback_months": 3, "p_history_months": 36},
        "bounds": {"p_lookback_months": "2..12", "p_history_months": "1..60"},
        "dashboard": "/dormant",
        "meaning": (
            "dormant_funds evaluated at every month-end: funds_filing, "
            "empty_shells and parked_capital counts, and parked_nav (NAV sitting "
            "in parked_capital classes). Counts of a screen, not of misconduct."
        ),
    },
    "delinquency_drivers": {
        "function": "screen_delinquency_drivers",
        "family": "fidc",
        "source": "fact_fund_monthly (fidc) — the series fund_nav and panel serve",
        "grain": "one row per FIDC with >= p_min_months observations in the window",
        "params": {
            "p_end": None, "p_months": 12, "p_min_months": 6,
            "p_min_delta_brl": 1000000, "p_min_delta_pp": 1.0, "p_driver": None,
        },
        "bounds": {
            "p_end": "window end; null = latest_complete_period('fidc'); the window may not start before 2025-01",
            "p_months": "2..24",
            "p_min_months": "2..p_months",
            "p_min_delta_brl": ">= 0, BRL",
            "p_min_delta_pp": ">= 0, percentage points",
        },
        "filters": {
            "p_driver": (
                "consistent_worsening | value_up_rate_masked | denominator_only | "
                "improvement | stable; null = all (output filter)"
            ),
        },
        "dashboard": "/fidc",
        "meaning": (
            "First vs last observation of FIDC delinquency in BRL and in "
            "percentage points of NAV, the move classified by the two "
            "thresholds: consistent_worsening (value up and rate up), "
            "value_up_rate_masked (value up, rate flat or down — NAV grew with "
            "it), denominator_only (rate up, value flat or down — NAV shrank, "
            "not new delinquency), improvement (both down), stable. No sector, "
            "no debtor, no guarantee: a classification of two numbers, not a "
            "finding about the fund. stopped_reporting flags a last filing two "
            "or more months behind the window end. Every FIDC gets a row, so the "
            "unfiltered set exceeds one page; pin p_driver."
        ),
    },
    # v37: the filing-behaviour screens (25_api_filing_screens.sql). No
    # dashboard page runs them, so `dashboard` is None and the api function is
    # the one definition; the defaults below are pinned to its SQL DEFAULTs.
    "restatements": {
        "function": "screen_restatements",
        "family": "fii, fidc, etf (FNET)",
        "source": "fnet_document + fnet_document_filter (cnpjFundo links), trailing delivery window",
        "grain": "one row per fund CNPJ (cnpjFundo link)",
        "params": {
            "p_months": 12, "p_end": None, "p_min_restatements": 3,
            "p_min_rate_pct": 20, "p_modalidade": None,
        },
        "bounds": {
            "p_months": "1..36, trailing months of delivery days",
            "p_end": "last delivery day of the window; null = today",
            "p_min_restatements": "1..1000 re-filings (versao > 1) in the window",
            "p_min_rate_pct": "0..100, re-filings as percent of the fund's documents in the window",
        },
        "filters": {
            "p_modalidade": "RE | RC: count only voluntary or only CVM-required re-filings; null = every versao > 1",
        },
        "dashboard": None,
        "meaning": (
            "A fund whose FNET re-filings (versao > 1) in the window number at "
            "least p_min_restatements AND are at least p_min_rate_pct of its "
            "documents. restatements_re (voluntary) and restatements_rc "
            "(required by CVM) split them as FNET publishes modalidade. The "
            "same pattern comes from routine typo corrections, an "
            "administrator or custodian migration re-submitting a whole book, "
            "the resolution-175 adaptation, a FNET template change forcing "
            "re-submission, one error cascading through consecutive informes, "
            "or a CVM supervision sweep across an administrator's funds; an RC "
            "says CVM asked, not what was wrong. Fund identity is the "
            "cnpjFundo link only; unlinked documents and history before "
            "SILO's first crawl are not counted."
        ),
    },
    "late_filers": {
        "function": "screen_late_filers",
        "family": "fii, fidc (FNET)",
        "source": (
            "fnet_document 'Informe Mensal Estruturado', versao 1, first "
            "delivery per (cnpjFundo link, reference month)"
        ),
        "grain": "one row per fund CNPJ with at least p_min_late late months",
        "params": {
            "p_months": 12, "p_end": None, "p_min_days_late": 5,
            "p_min_late": 2, "p_family": None,
        },
        "bounds": {
            "p_months": "1..36 reference months ending at p_end",
            "p_end": (
                "any day in the last reference month; null = the newest month "
                "whose deadline has passed; a window ending before 2024-12 "
                "raises 22023"
            ),
            "p_min_days_late": "1..90 days past the cited deadline",
            "p_min_late": "1..p_months late months",
        },
        "filters": {"p_family": "fii | fidc; null = both (output filter)"},
        "deadline_rule": {
            "fidc": (
                "Resolução CVM 175, Anexo Normativo II, art. 27, III — informe "
                "mensal within 15 days after the end of the reference month; "
                "measured from reference month 2024-12 (FIDC adaptation "
                "deadline 2024-11-29)"
            ),
            "fii": (
                "Resolução CVM 175, Anexo Normativo III, art. 36, I — monthly "
                "form (Suplemento I) within 15 days after the end of the "
                "reference month; measured from reference month 2025-07 "
                "(adaptation deadline 2025-06-30)"
            ),
            "counting": (
                "calendar days (the text says dias); no holiday calendar is "
                "applied — p_min_days_late absorbs a weekend or holiday rollover"
            ),
            "text_read": "conteudo.cvm.gov.br consolidated annexes, 2026-09-25",
        },
        "dashboard": None,
        "meaning": (
            "A FII or FIDC whose monthly informe first reached FNET at least "
            "p_min_days_late days after the cited deadline, in at least "
            "p_min_late measured months. informes counts the months measured, "
            "informes_late the late ones, max_days_late the worst, "
            "median_lag_days the fund's median delivery lag after month end. "
            "A timestamp compared with a rule, not a finding: CVM can grant "
            "extensions, delivered_at is FNET's upload time, an administrator "
            "transfer can delay one month for a whole book, and a fund with "
            "several classes is measured on its earliest filing. A month with "
            "no informe in the register is not counted (the register is "
            "partial) — absence is silent_filers."
        ),
    },
    "silent_filers": {
        "function": "screen_silent_filers",
        "family": "fi, fidc, fii, fiagro (CVM)",
        "source": (
            "dim_fund (last period filed in CVM's datasets) against "
            "latest_complete_period(family), cvm_fund_registry.is_active"
        ),
        "grain": "one row per (fund CNPJ, family)",
        "params": {"p_min_silent_months": 3, "p_max_silent_months": 24, "p_family": None},
        "bounds": {
            "p_min_silent_months": "1..120 complete months with no filing",
            "p_max_silent_months": "p_min_silent_months..240",
        },
        "filters": {"p_family": "fi | fidc | fii | fiagro; null = all four (output filter)"},
        "dashboard": None,
        "meaning": (
            "A fund CVM's registry still lists as active whose last periodic "
            "informe in CVM's own dataset (informe diário for FI, the monthly "
            "informe for FIDC / FII / FIAGRO) is N complete months behind the "
            "family's latest complete period — never today, so an unpublished "
            "month is not silence. fnet_last_delivered_at (FII / FIDC) shows a "
            "fund still delivering to FNET. The same row comes from a fund "
            "merged, incorporated or liquidated whose status CVM has not "
            "updated, reporting moved to a class CNPJ other than the fund's "
            "by the resolution-175 adaptation, CVM's dataset lagging the "
            "filing, or a SILO ingest gap (check coverage() first). FIP files "
            "annually and is not screened."
        ),
    },
}


def catalog_payload() -> Dict[str, Any]:
    return {
        "kind": "catalog",
        "version": CATALOG_VERSION,
        "primitive": "panel",
        "agent": AGENT_INSTRUCTIONS,
        "defaults": DEFAULTS,
        "metrics": METRICS,
        "cotahist": cotahist_reference(),
        "notebook_reducers": NOTEBOOK_REDUCERS,
        "constraints": CONSTRAINTS,
        "limits": LIMITS,
        "applicability": APPLICABILITY,
        "regime_breaks": REGIME_BREAKS,
        "research": RESEARCH,
        "screens": SCREENS,
        "examples": EXAMPLES,
        "id_types": ["ticker", "cnpj", "cd_cvm", "option", "termo", "future"],
        "asset_classes": [
            *B3_CASH_ASSET_CLASSES,
            "fi", "fidc", "fii", "fip", "fiagro", "cia", "derivative",
        ],
        "freq": ["day", "month"],
        # Two surfaces, split so an agent holding only the local serve/
        # adapter never dials a route that host cannot answer:
        #   endpoints  — the /v1/* routes serve/app.py itself serves;
        #   postgrest  — resources that exist ONLY on the Supabase Data API
        #                (views under /rest/v1/, functions under /rest/v1/rpc/),
        #                relative to that deployment's base URL.
        "endpoints": {
            "catalog": "GET /v1/catalog",
            "tools": "GET /v1/tools",
            "panel": "GET /v1/panel",
            "lookup": "GET /v1/lookup?q=",
            "quotes": "GET /v1/quotes/{ticker}",
            "credit_market_history": "GET /v1/credit/{code}/history",
            "funds": "GET /v1/funds/{cnpj}/nav",
            "coverage": "GET /v1/coverage",
            "metric_coverage": "GET /v1/metric-coverage",
        },
        "postgrest": {
            # The core contract. These were absent from this section, so an
            # agent reading the catalog could not tell that the primitive
            # itself is reachable on the deployed surface.
            "panel": "POST /rest/v1/rpc/panel",
            "lookup": "POST /rest/v1/rpc/lookup",
            "coverage": "POST /rest/v1/rpc/coverage",
            "metric_coverage": "POST /rest/v1/rpc/metric_coverage",
            "search_funds": "POST /rest/v1/rpc/search_funds",
            "fund_profile": "POST /rest/v1/rpc/fund_profile",
            "fund_holdings": "POST /rest/v1/rpc/fund_holdings",
            "fund_nav": "POST /rest/v1/rpc/fund_nav",
            "quote_history": "POST /rest/v1/rpc/quote_history",
            "quote_latest": "POST /rest/v1/rpc/quote_latest",
            "quotes_view": "GET /rest/v1/quotes",
            "funds_view": "GET /rest/v1/funds",
            "equities": "GET /rest/v1/equities",
            "bdrs": "GET /rest/v1/bdrs",
            "units": "GET /rest/v1/units",
            "fund_quotas": "GET /rest/v1/fund_quotas",
            "cash_securities": "GET /rest/v1/cash_securities",
            "auctions": "GET /rest/v1/auctions",
            "option_chain": "POST /rest/v1/rpc/option_chain",
            "option_history": "POST /rest/v1/rpc/option_history",
            "option_exercises": "POST /rest/v1/rpc/option_exercises",
            "termo_history": "POST /rest/v1/rpc/termo_history",
            "financials": "POST /rest/v1/rpc/financials",
            "financial_statement_history": "POST /rest/v1/rpc/financial_statement_history",
            "company_financials": "POST /rest/v1/rpc/company_financials",
            "income_statements": "POST /rest/v1/rpc/income_statements",
            "balance_sheets": "POST /rest/v1/rpc/balance_sheets",
            "cash_flow_statements": "POST /rest/v1/rpc/cash_flow_statements",
            "anbima_classes": "POST /rest/v1/rpc/anbima_classes",
            # Inflation (v30). BACEN's SGS series long, and IBGE's item tree
            # with weights and contributions. No id, no panel arm.
            "inflation": "POST /rest/v1/rpc/inflation",
            "inflation_items": "POST /rest/v1/rpc/inflation_items",
            "fii_property_history": "POST /rest/v1/rpc/fii_property_history",
            "focus_expectations": "POST /rest/v1/rpc/focus_expectations",
            "fund_debentures": "POST /rest/v1/rpc/fund_debentures",
            "fidc_cedentes": "POST /rest/v1/rpc/fidc_cedentes",
            "fidc_sacados": "POST /rest/v1/rpc/fidc_sacados",
            "fidc_portfolio": "POST /rest/v1/rpc/fidc_portfolio",
            # The forensic screens (v31). Signals, not verdicts: every row
            # carries screen + params; `screens` says what each one means.
            "screen_zombie_growth": "POST /rest/v1/rpc/screen_zombie_growth",
            "screen_captive_vehicles": "POST /rest/v1/rpc/screen_captive_vehicles",
            "screen_evergreen_aging": "POST /rest/v1/rpc/screen_evergreen_aging",
            "screen_overdue_securit": "POST /rest/v1/rpc/screen_overdue_securit",
            "screen_dormant_funds": "POST /rest/v1/rpc/screen_dormant_funds",
            "screen_dormant_trend": "POST /rest/v1/rpc/screen_dormant_trend",
            "screen_delinquency_drivers": "POST /rest/v1/rpc/screen_delinquency_drivers",
            # The filing-behaviour screens (v37): restatements, late and
            # silent filers. /filings calls them; same signal-not-verdict rules.
            "screen_restatements": "POST /rest/v1/rpc/screen_restatements",
            "screen_late_filers": "POST /rest/v1/rpc/screen_late_filers",
            "screen_silent_filers": "POST /rest/v1/rpc/screen_silent_filers",
            "signal_forced_sellers": "POST /rest/v1/rpc/signal_forced_sellers",
            "signal_mark_dispersion": "POST /rest/v1/rpc/signal_mark_dispersion",
            "signal_carveout_events": "POST /rest/v1/rpc/signal_carveout_events",
            # FIDC structure (v32): tranches and the aging ladder, 2013-01 on (v58).
            "fidc_tranches": "POST /rest/v1/rpc/fidc_tranches",
            "fidc_aging": "POST /rest/v1/rpc/fidc_aging",
            # FIDC subordination tracker (v92): tranche PL, subordination ratios,
            # point-in-time cutoff and optional FNET restatement metadata.
            "get_fidc_subordination_tracker": "POST /rest/v1/rpc/get_fidc_subordination_tracker",
            # The FNET document register (v33): one fund's documents, and
            # restatement events paired by a stated group key.
            "fund_documents": "POST /rest/v1/rpc/fund_documents",
            "fund_restatements": "POST /rest/v1/rpc/fund_restatements",
            # What a restatement changed (v40), field by field.
            "fund_restatement_diff": "POST /rest/v1/rpc/fund_restatement_diff",
            # Held-but-unserved datasets (v38): a company's IPE filings, the
            # non-inflation SGS series and PTAX, all as published.
            "company_events": "POST /rest/v1/rpc/company_events",
            "macro_series": "POST /rest/v1/rpc/macro_series",
            "ptax": "POST /rest/v1/rpc/ptax",
            "future_curve": "POST /rest/v1/rpc/future_curve",
            "future_series": "POST /rest/v1/rpc/future_series",
            # The Nth nearest contract of a root through time (v84, #1158).
            "future_nth_series": "POST /rest/v1/rpc/future_nth_series",
            # Tesouro Direto posted rates and prices (v86, #1163).
            "treasury_direct": "POST /rest/v1/rpc/treasury_direct",
            "curve": "POST /rest/v1/rpc/curve",
            "curve_history": "POST /rest/v1/rpc/curve_history",
            "research_universe": "POST /rest/v1/rpc/research_universe",
            "index_history": "POST /rest/v1/rpc/index_history",
            "trade_consolidated_history": "POST /rest/v1/rpc/trade_consolidated_history",
            "credit_market_history": "POST /rest/v1/rpc/credit_market_history",
            "credit_market_session_status": "POST /rest/v1/rpc/credit_market_session_status",
            # The calculated yield of a debenture's traded PU (v79, #1007).
            "credit_implied_rate": "POST /rest/v1/rpc/credit_implied_rate",
            # RJ documents of listed companies (v75, #842).
            "rj_listed_documents": "POST /rest/v1/rpc/rj_listed_documents",
            "rj_cases": "POST /rest/v1/rpc/rj_cases",
            "signal_legal_fiscal_pulse": "POST /rest/v1/rpc/signal_legal_fiscal_pulse",
            # One ticker's cash distributions (v85, #1157).
            "dividends": "POST /rest/v1/rpc/dividends",
            # A company's share counts and free float (v86, #1161).
            "share_counts": "POST /rest/v1/rpc/share_counts",
            "free_float": "POST /rest/v1/rpc/free_float",
            # A company's FRE debt issues (v88, #1164).
            "debt_issues": "POST /rest/v1/rpc/debt_issues",
            # One share's variance split into IBOV, sector and residual (v90).
            "risk_decompose": "POST /rest/v1/rpc/risk_decompose",
            # One FI fund's monthly investor profile (v92, #1090).
            "fund_investors": "POST /rest/v1/rpc/fund_investors",
            # The newest complete fund performance run (v96, #1286).
            "fund_performance": "POST /rest/v1/rpc/fund_performance",
            "fund_scorecard": "POST /rest/v1/rpc/fund_scorecard",
            # A bank's IF.data reports, a company's VLMO form and FRE governance (v101, #1459).
            "bank_financials": "POST /rest/v1/rpc/bank_financials",
            "insider_trades": "POST /rest/v1/rpc/insider_trades",
            "company_governance": "POST /rest/v1/rpc/company_governance",
            "portfolio_resolve": "POST /rest/v1/rpc/portfolio_resolve",
            "portfolio_fees": "POST /rest/v1/rpc/portfolio_fees",
            "portfolio_lookthrough": "POST /rest/v1/rpc/portfolio_lookthrough",
            "portfolio_movement": "POST /rest/v1/rpc/portfolio_movement",
            "portfolio_instruments": "POST /rest/v1/rpc/portfolio_instruments",
            "portfolio_fund_terms": "POST /rest/v1/rpc/portfolio_fund_terms",
            "portfolio_fee_peers": "POST /rest/v1/rpc/portfolio_fee_peers",
            "class_return_distribution": "POST /rest/v1/rpc/class_return_distribution",
            "portfolio_equivalents": "POST /rest/v1/rpc/portfolio_equivalents",
            "portfolio_credit_returns": "POST /rest/v1/rpc/portfolio_credit_returns",
            "portfolio_debenture_returns": "POST /rest/v1/rpc/portfolio_debenture_returns",
            # B3 securities lending and investor flow (v27). VIEWS, not
            # functions: filter them with PostgREST's own syntax
            # (?ticker=eq.PETR4&trade_date=gte.2026-09-01) and page with
            # limit/offset, which works here because they are GET resources.
            # All five are a RATCHET — see the constraint: history begins at
            # first capture and B3 publishes no archive.
            "short_interest": "GET /rest/v1/short_interest",
            "short_interest_by_sector": "GET /rest/v1/short_interest_by_sector",
            "lending_trades": "GET /rest/v1/lending_trades",
            "lending_participants": "GET /rest/v1/lending_participants",
            "investor_flow": "GET /rest/v1/investor_flow",
            # Rates and FX as plain views (v77). The functions future_curve,
            # curve and ptax stay the capped, documented route; these serve
            # the same rows with PostgREST filters.
            "di_settlement": "GET /rest/v1/di_settlement",
            "reference_rate": "GET /rest/v1/reference_rate",
            "ptax_daily": "GET /rest/v1/ptax_daily",
            # API v2 gateway plumbing (v82, #1064): the caller's tier and the
            # per-minute counter. Not data; the gateway calls them.
            "my_tier": "POST /rest/v1/rpc/my_tier",
            "rate_hit": "POST /rest/v1/rpc/rate_hit",
        },
    }


def tool_specs() -> List[Dict[str, Any]]:
    """OpenAI/AI-SDK style tools. An agent loads these and calls the HTTP API."""
    metric_ids = list(METRICS.keys())
    return [
        {
            "type": "function",
            "function": {
                "name": "silo_catalog",
                "description": "Map of metrics, grains, constraints, and example questions. Call first.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "silo_lookup",
                "description": "Resolve a ticker, ISIN, CNPJ, fund name, or company name to ids. Does not invent matches.",
                "parameters": {
                    "type": "object",
                    "properties": {"q": {"type": "string"}},
                    "required": ["q"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "silo_panel",
                "description": (
                    "Fetch a panel of mixed market and fundamental series via "
                    "GET /v1/panel. Omit reduce — compute corr/rank/OLS in the notebook."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Tickers and/or 14-digit CNPJs",
                        },
                        "metrics": {
                            "type": "array",
                            "items": {"type": "string", "enum": metric_ids},
                            "description": "Subset of catalog metrics",
                        },
                        "freq": {"type": "string", "enum": ["day", "month"]},
                        "from": {"type": "string", "description": "ISO date"},
                        "to": {"type": "string", "description": "ISO date"},
                        "entity_type": {
                            "type": "string",
                            "enum": ["fi", "fidc", "fii", "fip", "fiagro"],
                            "description": "Keep one fund family; a CNPJ can file under two",
                        },
                        "format": {"type": "string", "enum": ["long", "wide"]},
                    },
                    "required": ["ids", "metrics"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "silo_coverage",
                "description": "Latest date per dataset. Use before claiming freshness.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
        },
    ]


def _pairs(xs: Sequence[Optional[float]], ys: Sequence[Optional[float]]) -> List[tuple]:
    out = []
    for a, b in zip(xs, ys):
        if a is None or b is None:
            continue
        try:
            fa, fb = float(a), float(b)
        except (TypeError, ValueError):
            continue
        out.append((fa, fb))
    return out


def pearson(xs: Sequence[Optional[float]], ys: Sequence[Optional[float]]) -> Optional[float]:
    pts = _pairs(xs, ys)
    n = len(pts)
    if n < 3:
        return None
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    num = sum((p[0] - mx) * (p[1] - my) for p in pts)
    dx = sum((p[0] - mx) ** 2 for p in pts) ** 0.5
    dy = sum((p[1] - my) ** 2 for p in pts) ** 0.5
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


def reduce_panel(wide: Dict[str, Any], kind: Optional[str]) -> Optional[Dict[str, Any]]:
    """Notebook helper on a wide panel. Never fills nulls. Not an HTTP route."""
    if not kind:
        return None
    columns: List[str] = list(wide.get("columns") or [])
    values: List[List[Any]] = list(wide.get("values") or [])
    dates: List[str] = list(wide.get("dates") or [])
    if kind == "describe":
        stats = []
        for j, col in enumerate(columns):
            col_vals = [row[j] for row in values]
            nums = [float(v) for v in col_vals if v is not None]
            last = next((v for v in reversed(col_vals) if v is not None), None)
            stats.append({
                "column": col,
                "n": len(nums),
                "null_rate": 1 - (len(nums) / len(col_vals) if col_vals else 0),
                "min": min(nums) if nums else None,
                "max": max(nums) if nums else None,
                "last": last,
            })
        return {"kind": "describe", "columns": stats}
    if kind == "corr":
        matrix = []
        for i, ci in enumerate(columns):
            row = []
            for j, cj in enumerate(columns):
                xs = [r[i] for r in values]
                ys = [r[j] for r in values]
                row.append({"a": ci, "b": cj, "r": pearson(xs, ys), "n": len(_pairs(xs, ys))})
            matrix.append(row)
        return {
            "kind": "corr",
            "method": "pearson_pairwise_complete",
            "pairs": matrix,
            "note": "One relation. For OLS, copulas, or lags, take the panel.",
        }
    if kind == "rank":
        if not columns:
            return {"kind": "rank", "by": None, "rows": []}
        first_metric = columns[0].rsplit(".", 1)[-1]
        last = []
        for j, col in enumerate(columns):
            metric = col.rsplit(".", 1)[-1]
            if metric != first_metric:
                continue
            val = next((row[j] for row in reversed(values) if row[j] is not None), None)
            last.append({"column": col, "value": val})
        last.sort(key=lambda x: (x["value"] is None, -(x["value"] or 0)))
        return {"kind": "rank", "by": first_metric, "rows": last}
    if kind == "spread":
        if len(columns) < 2:
            raise ValueError("spread needs at least two wide columns")
        series = []
        for d, row in zip(dates, values):
            a, b = row[0], row[1]
            series.append({
                "date": d,
                "a": columns[0],
                "b": columns[1],
                "spread": None if a is None or b is None else float(a) - float(b),
            })
        return {"kind": "spread", "series": series}
    raise ValueError(f"unknown reduce {kind}; catalog.notebook_reducers lists the built-ins")

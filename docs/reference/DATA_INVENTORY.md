# Data inventory

What this warehouse ingests, what it deliberately does not, what it holds but
does not serve, and at what grain each thing is served.

This is the map the rest of the planning hangs off. Six questions, in order:

1. [What we ingest](#1-what-we-ingest) — source → table → grain → coverage
2. [What we could ingest and don't](#2-what-we-could-ingest-and-dont) — and why
3. [What we ingest and don't serve](#3-what-we-ingest-and-dont-serve) — the gap
   between the warehouse and the API
4. [How it is served](#4-how-it-is-served) — grain by grain, and how `api.*`
   reflects it
5. [Which code calls which service](#5-which-code-calls-which-service) — service →
   consuming code → dataset or gap
6. [Coverage and entity links](#6-coverage-and-entity-links) — 25 December database and gateway evidence, starting with [CNJ to CNPJ](#cnj-to-cnpj)

The original figures date to 2026-08-31. For the December code review, use
[§5](#5-which-code-calls-which-service) and [the service gaps](DATABASE_MAINTENANCE.md#service-map-gaps-checked-2026-12-25).

---

## 1. What we ingest

These rows describe the historical inventory. For current readers and access
conditions, see [§5](#5-which-code-calls-which-service). Some services depend
on credentials, a licence or a regional relay.

### CVM — funds (`dados.cvm.gov.br`)

| Family  | Table                    | Grain                                | Source shape                         | From                     |
| ------- | ------------------------ | ------------------------------------ | ------------------------------------ | ------------------------ |
| FI      | `cvm_fi_diario`          | fund × **day**                       | monthly ZIP 2021+, yearly HIST ≤2020 | 2019 (partition floor)   |
| FI      | `cvm_fi_perfil`          | fund × month                         | monthly CSV                          | 2019                     |
| FI      | `cvm_fi_balancete_resumo` | fund × month (group totals, fees; the account table is retired, migration 62) | monthly ZIP                          | 2019                     |
| FI      | `cvm_fi_extrato`         | fund or class × `DT_COMPTC` version (fees, terms; migration 66) | current CSV (daily) + yearly CSV 2021+ | 2021 (history); current file one row per CNPJ |
| FI      | `cvm_fi_lamina`          | fund (or class) × month × optional subclass (fees, redemption terms; migration 65) | monthly ZIP, main member only | 2019                     |
| FI      | `cvm_fi_cda`             | fund × month × **government bond**   | monthly 2023+, yearly HIST ≤2022     | 2005                     |
| FI      | `cvm_fi_cda_acoes`       | fund × month × class × **ticker**    | CDA block 4                          | 2005                     |
| FI      | `cvm_fi_cda_cotas`       | fund × month × **held fund**         | CDA block 2                          | 2005                     |
| FI      | `cvm_fi_cda_debentures`  | fund × month × **issuer** × maturity | CDA block 6                          | 2005                     |
| FI      | `cvm_fund_registry`      | fund (static)                        | CVM-175 registry ZIP                 | current                  |
| FI      | `cvm_registro_fundo`, `cvm_registro_classe`, `cvm_registro_subclasse` | CVM 175 fund / class / subclass, keyed on the registry ids (migration 67) | the same CVM-175 registry ZIP, three members | **stopped 2026-10-18 (#877)**; rows kept |
| FIDC    | `cvm_fidc_mensal`        | fund × month                         | monthly 2025+, yearly HIST ≤2024     | 2019                     |
| FIDC    | `cvm_fidc_tranche`       | fund × month × tranche               | tabs X2/X3/X6, monthly 2025+, HIST ≤2024 | 2013 (issue #556)    |
| FIDC    | `cvm_fidc_tranche_flows` | fund × month × tranche               | tab X4, monthly 2025+, HIST ≤2024    | 2013 (issue #556)        |
| FIDC    | `cvm_fidc_aging`         | fund × month × bucket                | tab VI, monthly 2025+, HIST ≤2024    | 2013 (issue #556)        |
| FIDC    | `cvm_fidc_setor`         | fund × month                         | tab II, monthly 2025+, HIST ≤2024    | 2013                     |
| FIDC    | `cvm_fidc_sacado`        | fund × month × **rank** (1–25)       | tab VIII, monthly 2025+, HIST ≤2024  | 2013                     |
| FIDC    | `cvm_fidc_cedente`       | fund × month × block × slot (1–9)    | tab I cedente slots, unpivoted       | 2019-11 (slots appear)   |
| FIDC    | `cvm_fidc_scr`           | fund × month                         | tab X, monthly 2025+, HIST ≤2024     | 2023-10 (member appears) |
| FIDC    | `cvm_fidc_garantia`      | fund × month                         | tab X_7, monthly 2025+, HIST ≤2024   | 2019-11 (member appears); **stopped 2026-10-18 (#877)**, rows kept |
| FII     | `cvm_fii_mensal`         | fund × month × subtype × **version** | yearly ZIP                           | 2021                     |
| FII     | `cvm_fii_periodic`       | fund × quarter/year × doc × **version** | yearly ZIP, 4 members             | 2019; **stopped 2026-10-18 (#877)**, rows kept |
| FII     | `cvm_fii_imovel`         | fund × quarter × **property**        | yearly ZIP                           | 2019                     |
| FIAGRO  | `cvm_fiagro_mensal`      | fund × month                         | monthly ZIP                          | **2025-05**              |
| FIP     | `cvm_fip_periodic`       | fund × **filing date** × share class | yearly CSV                           | 2010                     |
| SECURIT | `cvm_securit_mensal`     | certificate × month × **occurrence** | yearly ZIP                           | 2019; **stopped 2026-10-18 (#877)**, rows kept |
| SECURIT | `cvm_securit_serie`      | certificate × month × series × class × **occurrence** | yearly ZIP          | 2019                     |
| SECURIT | `cvm_securit_fluxo`      | vehicle × series × flow date         | yearly ZIP                           | 2019                     |
| SECURIT | `cvm_securit_dfin`       | certificate × reference date         | yearly CSV                           | 2019                     |
| ETF     | `cvm_etf_registry`       | ticker (static)                      | curated seed ⋈ `cad_fi`              | current                  |

### CVM — listed companies (CIA Aberta)

| Table         | Grain                                | From    |
| ------------- | ------------------------------------ | ------- |
| `cia_company` | company (static)                     | current |
| `cia_filing`  | company × ITR/DFP filing × version   | 2019    |
| `cia_account` | company × filing × **account line**  | 2019    |
| `cia_event`   | company × IPE event × version        | 2010    |
| `cia_ticker`  | company × ticker (published FCA map) | 2010    |

### B3 — market data (`bvmf.bmfbovespa.com.br`)

| Table                 | Grain                    | Notes                                                                                                    |
| --------------------- | ------------------------ | -------------------------------------------------------------------------------------------------------- |
| `b3_cotahist`         | instrument × **session** | every COTAHIST print: equities, BDRs, units, fund quotas, options, termo, auctions                       |
| `b3_cotahist_pre2019` | instrument × session     | pre-2019 archive, kept separate                                                                          |
| `b3_corporate_event`  | instrument × event       | splits/bonuses as published; **no adjustment factor derived** (convention measured, not yet met the bar) |

### B3 consolidated trade file: fixed income ETFs (`arquivos.b3.com.br`)

Migration 57. Contract and quirks: `src/fetchers/b3_trade_consolidated_fetcher.py`.
COTAHIST does not carry B3's FORWARD segment (market FIXED INCOME), where the
fixed income ETFs trade (IMAB11, B5P211, LFTS11, BLFT11, ...): none of them has
ever had a `b3_cotahist` row. This file does.

| Table                   | Grain                | Notes |
| ----------------------- | -------------------- | ----- |
| `b3_trade_consolidated` | ticker × **session** | segment FORWARD only (67 tickers on 2026-09-29, 21 of them not in `cvm_etf_registry`). Min, max, average and last price, trade count, quantity, R$ volume. **No opening price** in the source. `ref_price` is a reference, not a trade. Its volume differs from COTAHIST's for the same session. B3 served sessions from 2025-06-10 when checked on 2026-09-30. |

### B3 BDI: lending, flows, float (`arquivos.b3.com.br`, `sistemaswebb3-listados.b3.com.br`)

Migrations 39 and 40. Contract and quirks: `src/fetchers/b3_bdi_fetcher.py`.

**A ratchet, and the only one in this warehouse.** B3 keeps about 21 business
days of these tables and publishes no archive. An over-wide request returns
HTTP 200 with the window silently clamped, so every ingest reconciles the
sessions it received against the ones it asked for. A missed session is lost
for good: `run_backfill` has no lending option, and each table is only as deep
as the daily job has been running.

| Table                               | Grain                                            | Notes                                                                                                                                                                                                                      |
| ----------------------------------- | ------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `b3_lending_open_position`          | session × ticker × `tipo_emprestimo` × `mercado` | open short balance (quantity, average price, R$). B3 publishes the per-market rows **and** its own `Total` row; `is_total` marks the latter. Read one or the other, never both, or every balance doubles.                  |
| `b3_lending_rate`                   | session × ticker × `mercado`                     | registered contracts, quantity, value, lender and borrower rates (min / mean / max), annualized percentage points as published                                                                                             |
| `b3_lending_trade`                  | session × `numero_negocio` (one row per trade)   | the trade tape with the brokerage on each leg. `doador` / `tomador` are **brokerages, not beneficial owners**: ~75% of trades carry the same code on both legs. ~43k rows a session; partitioned by year. No `raw` column. |
| `b3_investor_participation`         | caption date × investor type                     | **month-to-date** buy / sell by investor type, R$ thousands, T+2. Keyed on B3's caption date; daily flow is a first difference within a month, never across the 1st                                                        |
| `b3_investor_participation_monthly` | month × investor type × market                   | previous month only; history accrues one month per run                                                                                                                                                                     |
| `b3_index_portfolio`                | date × index (IBOV, IBRA, SMLL, IBXX, IFIX, IDIV) × ticker | free-float share count (`theoretical_qty`) and B3 sector, index members only. The `index_free_float` denominator                                                                                                           |
| `b3_index_level`                    | session × index code (nine: IBOV from 1968, IBXX, IBXL, SMLL, IDIV, UTIL, ICON, IMOB, IFIX) | B3's published daily level, as published and not adjusted; B3 labels each a total-return index. `divisor_step` marks a re-scaling session (IBOV: eleven). Not part of the BDI group: B3's index statistics endpoint, nightly refetch of every year, so it is backfilled by the run itself. Served by `api.index_history` |
| `b3_instrument_registry`            | date × cash instrument (`EQUITY-CASH` only)      | ISIN, category, governance level, `capital_social`. The `shares_outstanding` fallback denominator for tickers in no index                                                                                                  |

`% of float` is two metrics. `float_basis` says which denominator a row used:
`index_free_float` (from `b3_index_portfolio`) or `shares_outstanding` (from
`b3_instrument_registry`, a larger number, so a smaller percentage). Rank
within one basis only.

### BACEN — macro

| Table                | Grain                             |
| -------------------- | --------------------------------- |
| `bacen_sgs`          | series × date                     |
| `bacen_ptax`         | currency × date                   |
| `bacen_expectativas` | indicator × survey date × horizon |

`bacen_sgs` carries 35 configured codes: the ten policy / price / FX series
the `/macro` page always showed, plus the 26-series IPCA set behind
`api.inflation` (`INFLATION_SERIES` in `src/pipeline/bacen_pipeline.py`;
IPCA 433 is in both lists).
IPCA runs from 1980-01, the cores and groups from 1991-01, once the SGS
history has been loaded with
`run_backfill --bacen-only --bacen-sources sgs --bacen-start 1980-01-01`.

### B3 — DI1, DOL and WDO futures, and reference curves (`b3.com.br/pesquisapregao`)

Migration 48. Contract: `src/fetchers/b3_pesquisapregao_fetcher.py`; why these
files: `docs/reference/research/dustin_br_data_sources.md` (B3 retired the old
www2.bmf.com.br pages on 2025-12-10).

> **COTAHIST has no futures, and its `DOL*` codes are ETFs.** The tape carries
> cash, options, termo and auction prints only. The only `DOL*` codes in
> `b3_cotahist` are ETFs (DOLA11, DOLB11, DOLX11, DOLL39), not the dollar
> future: never read them as DOL. The dollar futures (DOL, and WDO the mini)
> are in the Price Report below, checked 2026-10-21: outright DOL and WDO on
> every session sampled from 2018-01-02.

| Table                   | Grain                                   | Notes                                                                                                                                                                              |
| ----------------------- | --------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `b3_futures_settlement` | session × outright futures ticker (DI1, DOL, WDO) | Price Report `BVBG.086.01`: trades, contracts, open interest, OHLC, settlement, as published. DI1: OHLC **as rates**, settlement PU and rate; DOL and WDO: **prices** in BRL per USD 1,000, no rate. DI1 from **2018-01-02** (older files are empty); DOL and WDO from the daily run onward, history by a one-time backfill (#999). Options on the future (e.g. `DOLF27C004000`) are not stored. COTAHIST (`b3_cotahist`) has **no futures**: its `DOL*` codes are ETFs and a BDR (`DOLA11`, `DOLB11`, `DOLX11`, `DOLL39`), never the dollar future. Served by `future_curve` / `future_series` (DI1 since v42; DOL and WDO since v76) |
| `b3_reference_rate`     | session × curve × calendar days         | TaxaSwap `PRE` (DI x pré; its moving vertices sit on every DI1 maturity at the settlement rate, and B3 extrapolates past the last one), `DOC` (onshore dollar coupon) and `DPL` (IPCA clean coupon, for implied inflation). From **2008-01-02**                             |

### Global market series (`mkt_series`)

Migration 48, long: `(source, series_id, observation_date)`. U.S. Treasury par
curve (every published tenor), EIA Brent spot, and the OFR Financial Stress
Index with its Volatility category (`OFR_FSI`, `OFR_FSI_VOLATILITY`, and
`*_FIRST_RELEASE` rows holding the value a date had before OFR revised it).
Cboe VIX is **not ingested**: Cboe requires a signed licence, and the code
runs only where the `CBOE_VIX_LICENSED` repository variable is 1.
`first_seen_at` is SILO's first sighting of a value; a re-fetch that changes
one is counted on the audit row. Daily run: `src/pipeline/market_pipeline.py` (audit entity
`market`); history: `market_backfill.yml`.

### BACEN — IC-Br

`bacen_sgs` also holds the Índice de Commodities - Brasil (SGS 27574 total,
27575 agro, 27576 metal, 27577 energy; monthly, held from 2001-12, measured
2026-12-02), fetched with the rest of SGS in a call of its own
(`COMMODITY_SERIES` in `SGS_SERIES`) and served by `api.macro_series` since
catalog v93 (#1283), unit `index_level`, as published.

### IBGE — the IPCA item tree (`apisidra.ibge.gov.br`)

| Table                    | Grain            | Notes                                                                                                                                                                     |
| ------------------------ | ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ibge_ipca_item_monthly` | node × **month** | general index, 9 groups, 19 subgroups, 51 items, ~377 subitems: weight, monthly / YTD / 12-month change, as published; SIDRA 1419 (2012-01..2019-12) then 7060 (2020-01→) |

### Tesouro Nacional — Tesouro Direto rates and prices (`tesourotransparente.gov.br`)

| Table                  | Grain                                   | Notes |
| ---------------------- | --------------------------------------- | ----- |
| `tesouro_direto_daily` | title type × maturity × **base date** | the Treasury's posted morning buy and sell rates (% a year, can be negative) and PU per title on its retail platform, from 2004-12-31; posted quotes, not trades. PU NULL where the source prints 0,00 (not on sale). ODbL licence: credit Tesouro Nacional (migration 86). Served by `api.treasury_direct` (v87) |

### B3 Fundos.NET — the fund document register (`fnet.bmfbovespa.com.br`)

| Table                  | Grain                                           | Notes                                                                                                                                                                                                                                                                                      |
| ---------------------- | ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `fnet_document`        | FNET document id (**each version is a new id**) | metadata only (no bodies): type, reference date, delivery timestamp, `versao`, `modalidade` (AP original / RE voluntary restatement / RC CVM-required), `status` (AC / IC superseded / CC) as of `fetched_at`. Daily: trailing 3 delivery days. Migration 42.                              |
| `fnet_document_filter` | document × query filter                         | "FNET returned this id for `tipoFundo`=1/2/3 or `cnpjFundo`=X". FNET rows carry **no CNPJ and no fund type**, so a document's fund is known only this way, never from its name. The daily run sweeps 1/14 of the FII/FIDC registry, so every fund is linked once a fortnight.              |
| `fnet_document_body`   | FNET document id                                | a downloaded body's hashes (`sha256` as served, `canonical_sha256` of the parsed form), content type, filename and the XML's own CNPJ / reference **as printed**; `parse_status`. No raw XML is kept. Migration 46.                                                                        |
| `fnet_document_pair` | re-filed document × predecessor | Current comparison, rejection or wait, including the selection rule, field version, computation time and counts. Unresolved chronology can leave a filing without a receipt. Re-filing alone establishes neither an error nor a correction. |
| `fnet_document_diff`   | pair × field path                               | one row per differing leaf: old / new text as printed, `old_num` / `new_num` only where the leaf is numeric, `change_kind`, `match_basis` (path / key / position).                                                                                                                         |
| `fnet_distribution_body` | FNET document id | a distribution notice's body **as served** (raw XML, by owner decision; holds the filer's contact, so private), its hash, the XML's own CNPJ and `parse_status`. Migration 107. |
| `fnet_distribution` | document × ISIN × event kind × base date | one row per event of a distribution notice (Rendimentos e Amortizações), every version kept: CNPJ from the body, ISIN and ticker as printed, value per quota unrounded, payment date, IR flag. No notice, no row. Not served yet. Migration 107. |

The only public record of FIDC restatements: CVM's FIDC CSVs carry no version
field. Contract and quirks: `src/fetchers/fnet_fetcher.py`. History is loaded
with `run_backfill --fnet-only --fnet-start … [--fnet-sweep]`. Restatement diffs (FIDC informe
mensal, backlog B4) run daily in their own job, capped per run; history is
`backfill.yml` with `fnet_diff` (`src/pipeline/fnet_diff.py`). Served by
`fund_restatement_diff` (catalog v40). Distribution notices land daily (last 7 delivery days) through
`src/pipeline/fnet_distribution.py`; history is `backfill.yml` with `fnet_distribution`.

### ANBIMA / commercial

| Table                      | Grain                | Notes                                     |
| -------------------------- | -------------------- | ----------------------------------------- |
| `anbima_class_monthly`     | ANBIMA class × month | boletim class metrics                     |
| `anbima_etf_class_monthly` | —                    | ETF-only compat **view** over the above   |
| `etf_market_snapshot`      | ticker × day         | scraped NAV/cotistas; needs `APIFY_TOKEN` |

Plus `cvm_ingest_log` — one row per `(entity, doc_type, period)` attempt, the
audit trail every ingest writes exactly once.

### How each family is checked before the upsert

Rule 4 of `AGENTS.md` says every record passes `DataValidator`
(`src/parsers/validation.py`). On 2026-10-13 it is called in these places
only: the B3 BDI parsers (`src/parsers/b3_bdi.py`), B3 credit
(`b3_credit.py`), the price report, TaxaSwap and global series parsers, FIDC
tab X_7, and a CNPJ-only check in the lâmina, the Extrato and FIDC tab I
(`OPEN_ITEMS.md` item 17, point 6). Everything else relies on type coercion in
the field map. The header guard is `assert_map_matches`
(`src/parsers/mapping.py`): it raises when CVM renames or drops a column.

| Family | `DataValidator` | Header guard | Raw-file test fixture |
| ------ | --------------- | ------------ | --------------------- |
| CVM FI daily, perfil, balancete | no | yes | no (inline rows) |
| CVM FI CDA blocks 1, 2, 4, 6 | no | **no** | no |
| CVM FI lâmina, Extrato | CNPJ only | yes | yes |
| CVM fund registry (`cad_fi`) | no | **no** | no |
| CVM 175 registry levels | no | yes | yes |
| CVM FIDC tabs | X_7 full, tab I CNPJ only | yes, except tranche and tranche flows | X_7 only |
| CVM FIAGRO, FII | no | yes, except FII `anual` and `dfin` | no |
| CVM FIP | no | **no** | no |
| CVM securitization | no | yes | no |
| CVM listed companies (all five) | no | **no** | no |
| ETF registry, ETF market snapshot | no | no | snapshot only |
| BACEN SGS, PTAX, Focus; IBGE; ANBIMA | no | no | no |
| B3 COTAHIST, corporate events, cash dividends | no | no | no |
| B3 BDI (7 tables), credit, index levels, consolidated trades | BDI and credit: yes | n/a (B3 formats) | yes |
| B3 price report, TaxaSwap; global series | yes | n/a | yes |
| FNET register, diffs | no | n/a | yes |
| RJ sites, DJEN | no | n/a | sites only |

Every ingest writes its `cvm_ingest_log` row. Side tables (`cvm_fi_cda_fund_name`,
`b3_corporate_event_sweep`, `fnet_document_filter`, the FNET body, pair and diff
tables) are counted under their parent slice's row.

---

## 2. What we could ingest and don't

Everything here is published and reachable. Each line is a decision, not an
oversight, and each says what it would cost.

### CVM CDA — the unread blocks

The monthly CDA archive holds eight blocks. Four are scheduled. Block 5 has a separate local rehearsal.

| Block | Content                  | Status                                                                                                                                                                      |
| ----- | ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| BLC_1 | Títulos públicos         | **ingested** (`cvm_fi_cda`)                                                                                                                                                 |
| BLC_2 | Cotas de fundos          | **ingested** (`cvm_fi_cda_cotas`)                                                                                                                                           |
| BLC_4 | Ações / BDR              | **ingested** (`cvm_fi_cda_acoes`)                                                                                                                                           |
| BLC_3 | Swaps                    | not ingested — no consumer asked                                                                                                                                            |
| BLC_5 | Depósitos a prazo e outros títulos de IF | [Local reader, versioned storage and portfolio tests](research/blc5-acceptance.md) (#1523). Production on hold (#1527). |
| BLC_6 | Debêntures               | **ingested** (`cvm_fi_cda_debentures`) — a debenture has no `CD_ATIVO`, so the key ends in `row_hash` after (fund, month, issuer, maturity); see migration 35 for the audit |
| BLC_7 | Investimento no exterior | not ingested                                                                                                                                                                |
| BLC_8 | Disponibilidades         | not ingested — 28.9% of the archive by size for cash balances and a description of "Outros"                                                                                 |

Cost of adding one: a field map, a migration, and one `ingest_*` method. The
download is already happening — these are members of a zip we fetch anyway.

### FIDC informe mensal — the tabs still unread

The monthly FIDC ZIP has 18 members. Eleven are ingested: `IV` (PL), `VI` (aging),
`X_2`/`X_3`/`X_6` (tranche), `X_4` (tranche flows), since migration 38 `I`
(cedente slots only), `II` (sector), `VIII` (25 largest sacados), `X` (SCR ladder),
and since migration 45 `X_7` (guarantees on the credit rights, `cvm_fidc_garantia`).
Every HIST archive 2013–2024 was opened member by member for those migrations; the
same members exist there, with `tab_I`'s cedente slots and `tab_X_7` from 2019-11
and `tab_X` from 2023-10 only.

Not read, with what each carries:

| Member                         | Content                                                                                                                                                                       | Note                                                                                                                              |
| ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `tab_I`, the other ~70 columns | asset composition (debentures, CRI, notas comerciais, cotas de FIDC, títulos públicos, derivatives by market), admin CNPJ, condomínio, exclusivo, conversion/redemption terms | Deliberately left out of `cvm_fidc_cedente`, which is the named-originator edge only. A wide `cvm_fidc_ativo` would be the shape. |
| `tab_III` (2025+)              | liabilities                                                                                                                                                                   | Not read in either era since #1120: PL comes from `tab_IV` as filed, 2013-2024 included.                                         |
| `tab_V`                        | maturity ladder of credits WITH risk retention (tab VI is the without-risk twin), plus an early-settlement ladder                                                             | Same 10 buckets as `cvm_fidc_aging`.                                                                                              |
| `tab_VII`                      | custody split (cedente / prestador / terceiro), substitutions, repurchases — quantity, value, book value                                                                      |                                                                                                                                   |
| `tab_IX`                       | assignment prices: min / mean / max buy and sell across six credit categories                                                                                                 |                                                                                                                                   |
| `tab_X_1`, `tab_X_1_1`         | quotaholders per tranche, and by investor type × senior/subordinated                                                                                                          |                                                                                                                                   |
| `tab_X_5`                      | liquidity ladder (0 / 30 / 60 / 90 / 180 / 360 / >360 days)                                                                                                                   |                                                                                                                                   |

### B3 — the three genuinely new sources

Not variations on COTAHIST; separate files with separate shapes.

| Source                      | What it gives                       | Why it matters                                                                          |
| --------------------------- | ----------------------------------- | --------------------------------------------------------------------------------------- |
| Futures settlement (DI1, DOL, WDO) | daily settlement per contract | **ingested since migration 48** (`b3_futures_settlement`; DI1 from 2018, DOL and WDO in the daily run since #999 and in history by a one-time backfill), served since v42 for DI1 and v76 for DOL and WDO (`future_curve`, `future_series`) |
| Reference-rate curves (PRE) | the published yield curve           | **ingested since migration 48** (`b3_reference_rate`, `PRE`, `DOC` and `DPL`, from 2008), served since v42 (`curve`, `curve_history`) |
| Index composition           | IBOV/IBRX/SMLL membership + weights | benchmark-relative performance; without it "beat the index" is unanswerable             |

Called the highest-value additions in `docs/planning/INSTRUMENTS.md`. Each is a
new fetcher, not a new field map.

### `cvm_fi_cda` keeps one bond in five and calls it the class total

Measured against the real `cda_fi_BLC_1_2005.csv` (198,432 rows) on 2026-08-31:

| key                                           | rows kept |                lost | groups differing in position |
| --------------------------------------------- | --------: | ------------------: | ---------------------------: |
| `cnpj+period+tp_aplic+tp_ativo` **(shipped)** |    38,968 | **159,464 (80.4%)** |                       26,716 |
| `+ cd_selic`                                  |    67,704 |     130,728 (65.9%) |                       36,545 |
| `+ cd_selic + dt_venc`                        |   196,146 |        2,286 (1.2%) |                        2,123 |
| `+ cd_isin + dt_venc + tp_negoc`              |   198,288 |          144 (0.1%) |                           16 |

BLC_1 is one row per **security**: each carries `CD_SELIC`, `CD_ISIN`, `DT_EMISSAO`
and `DT_VENC`. The shipped key has none of them, so every government bond a fund
holds in a month collapses onto one row per asset class.

A worked example from that file — fund `01.147.641/0001-36`, January 2005,
`TP_ATIVO = 'Título Público'`:

```
257 distinct bonds  ->  1 stored row
    selic 235479  venc 2013-05-28   vl      9,847,492.69
    selic 235479  venc 2014-08-02   vl     16,652,007.43
    selic 240200  venc 2005-02-15   vl          1,527.14
    …
true total position   R$ 261,631,340.11
stored value          R$  39,296,938.72     (15% of the truth)
```

**This is not aggregation.** An aggregate would `SUM`. `ON CONFLICT DO UPDATE`
keeps whichever row was written last and discards the rest, so the stored number
is one arbitrary bond's position wearing the label of the fund's whole
government-bond book. `CLAUDE.md` describes the table as "AGGREGATED by asset
class — one number per (fund, month, tp_aplic, tp_ativo)"; that is what it
intends, not what it does.

**Resolved by migration 49 (2026-09-26, #348), and not the way this section
first proposed.** The proposal was an additive `cvm_fi_cda_titpub` table that
left `cvm_fi_cda` as a class-level roll-up, on the grounds that re-keying would
break its consumers. Checked against the code, it would not: the only readers
(`dashboard/sources/supabase/fi_allocation.sql`, `fi_top_aplic.sql`) `SUM`
`vl_merc_pos_final` per bucket and count distinct funds, so more real rows only
makes their totals true, and they already carried a "lower bound" caveat for
exactly this bug. A second table would have stored the same rows twice and kept
one that is knowingly wrong. So the key itself widened to
`(cnpj, period, tp_fundo, tp_aplic, tp_ativo, cd_isin, tp_negoc)`, NULLS NOT
DISTINCT, measured at 0 duplicates on HIST 2005, 2010, 2015, 2020 and monthly
202306, 202608. The dropped bonds come back only through a block-1 re-ingest
(`backfill.yml` `fi_doc_type`, one year per dispatch). Measured on 2026-10-04:
`cvm_fi_cda` holds 29,139 rows for `period = 2026-08-01`, against 28,740 in the
source file when it was measured and about 9,900 if the rows still collided, so
block 1's levels are sums and the dashboard carries no lower-bound caveat (#477).
The ~400 extra rows were not verified; the hypothesis is the month's re-read by
#554. A year not re-ingested since migration 49 would still hold collapsed rows.

### `cia_event` cannot key an IPE filing that has no protocol — and before 2015 none do

Measured on the real files on 2026-09-02, after the first `cia_aberta`
2010–2018 backfill (run 33595953379) loaded 2015–2018 and reported
`ipe` 2010–2014 as "fetched N source rows but upserted 0":

| file                      |   rows | `Protocolo_Entrega` empty | `Versao` empty | `Codigo_CVM` / `CNPJ` empty |
| ------------------------- | -----: | ------------------------: | -------------: | --------------------------: |
| `ipe_cia_aberta_2012.csv` | 26,880 |         **26,880 (100%)** |  26,880 (100%) |                           0 |
| `ipe_cia_aberta_2015.csv` | 30,175 |           **3,615 (12%)** |    3,615 (12%) |                           0 |

The header is byte-identical across 2012, 2015 and 2024. This is not source
drift; CVM did not assign a protocol number to IPE filings before 2015, and
still does not to a minority of them. `cia_event`'s natural key is
`(protocolo, versao)`, so `ingest_cia_event` drops those rows — correctly. A
key is never synthesized, and the alternative (a fabricated protocol) would be
worse than the gap.

Two consequences, one of which is live today:

- 2010–2014 cannot be loaded at all under the current key. Their audit rows
  are honest `error`s and stay that way.
- **2015 silently loses 12% of its filings** behind an `ok` slice, and any
  later year with a protocol-less filing loses that filing the same way. This
  is the v1.1 data-loss family — `ON CONFLICT` keeping what it can key and
  discarding the rest — found by the "fetched N, upserted 0" contract on its
  first live outing, which only fires when _every_ row is dropped.

The fix is a second key era rather than a rekey: a `row_hash` over
`(cd_cvm, data_refer, data_entrega, categoria, tipo, especie, assunto,
link_download)` and a unique key that admits it for protocol-less rows — the
pattern `cvm_fii_imovel` and `cvm_fi_cda_debentures` already use. It changes
`cia_event`'s grain for the protocol-less era, so it is written up here for the
owner's call and not proposed as a migration in this release.

### FII tenant sectors and rental contracts (#1525)

The yearly quarterly-report ZIP holds 2 members under the property register:
`imovel_renda_acabado_inquilino` (tenant sectors) and
`imovel_renda_acabado_contrato` (contract text). A [local reader and versioned
storage](research/fii-rental-acceptance.md) exist since 29 December 2026.
Production is on hold (#1527). Nothing is loaded or served there. The other
quarterly members stay stopped (#877), and 2019 stays the first year (#1514).

### Share buyback programmes (#1526)

`CIA_ABERTA/EVENTOS/RECOMPRA_ACOES` is one ZIP with 3 members: programmes,
authorised quantities and intermediaries. It has no year in its name and is
rewritten each night. A [local reader and versioned
storage](research/share-buybacks-acceptance.md) exist since 29 December 2026.
Production is on hold (#1527). Nothing is loaded or served there. The source
publishes an authorised ceiling. It publishes no execution.

### Members left out of the four picks of #1513

On 27 December 2026 the owner chose 4 additions: CDA block 5, FII tenants and
contracts, FIDC tabs V, VII, IX and X_5, and share buybacks. Every member below
was not chosen. The third column gives a further reason when there is one. The
member names were read from the 2025 archives on 29 December 2026.

| Archive | Members not read | Further reason |
| --- | --- | --- |
| CDA, monthly | `BLC_3`, `BLC_7`, `BLC_8`, `CONFID`, `PL` | `BLC_3` has no consumer. `BLC_8` is large and holds cash balances (table above) |
| FIDC, monthly | `tab_III`, `tab_X_1`, `tab_X_1_1`, other columns of `tab_I` | `tab_III`: net assets come from `tab_IV` as filed. `tab_I`: see the table above |
| FII, quarterly | `alienacao_imovel`, `alienacao_terreno`, `aquisicao_imovel`, `aquisicao_terreno`, `ativo`, `ativo_garantia_rentabilidade`, `direito`, `imovel_desempenho`, `rentabilidade_efetiva`, `resultado_contabil_financeiro`, `terreno` | No consumer named. `geral` and `complemento` have a config and stopped (#877) |
| FII, annual | `ativo_adquirido`, `ativo_transacao`, `ativo_valor_contabil`, `complemento`, `distribuicao_cotistas`, `prestador_servico`, `processo`, `processo_semelhante` | The annual report stopped (#877) |
| FII, annual | `diretor_responsavel`, `experiencia_profissional`, `representante_cotista` | They describe people |
| Securitisation, monthly | `geral`, `desembolso`, `derivativos` (CRA, CRI, OTS), `direitos_creditorios` (CRA, OTS), `creditos`, `carteira`, `carteira_modificacao`, `responsavel` (CRI) | No consumer named. `cedente_devedor` has a manual reader (§5) |
| FCA, yearly | filing index, `auditor`, `canal_divulgacao`, `departamento_acionistas`, `dri`, `endereco`, `escriturador`, `geral`, `pais_estrangeiro_negociacao` | `dri` and `departamento_acionistas` name contact people |
| No config | governance code report, sanction and administrative proceedings, insurance-linked funds, crowdfunding offers, delivery log and index of fund documents, registers of auditors, managers, fiduciary agents and intermediaries | A new source each, with its own network cost |

### FII filings keep every CVM version — fixed 2026-09-24 (migration 43)

`cvm_fii_mensal` and `cvm_fii_periodic` receive CVM's `Versao` (a filer that
corrects a report re-submits it and CVM bumps the number) but keyed without
it, so `ON CONFLICT DO UPDATE` overwrote the original with the restatement
(`COMPETITIVE_GAPS.md` §4.3). Owner decision 2026-09-24: keep every version.
`versao` is now a typed column in both unique keys (`NULLS NOT DISTINCT`),
backfilled from `raw ->> 'Versao'`. A malformed `Versao` is dropped and
counted at ingest, and an absent one stays NULL.

- **Readers see no change.** Every analytical object and dashboard source reads
  `vw_fii_mensal_latest` / `vw_fii_periodic_latest`: one row per former key,
  highest `versao`. `instrument_activity` is re-created over the view.
- **History before the change holds only one version.** Each stored filing is
  the version CVM was shipping when we last fetched it. Earlier versions were
  overwritten in our copy and cannot be recovered from it. A re-ingest
  (`run_backfill --entity fii`) keeps whatever versions CVM's files still
  carry. FNET (`fnet_document`) is the register of which versions exist.
- **Still open, same shape:** `cvm_securit_fluxo` and `cvm_fi_perfil` also
  receive a version and key without it.

### Periods no wired source reaches

| Gap                                      | Why                                                                                                                                                              |
| ---------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| FIAGRO before 2025-05                    | the monthly file itself begins there                                                                                                                             |
| CIA ITR/DFP 2010–2018                    | pipeline is wired from 2019; partitions are declared and empty                                                                                                   |
| `cvm_fi_diario` before 2019              | RANGE partitions floor at 2019-01-01. CVM serves HIST back to 2000; adding it means ~a decade of daily rows on the largest table in the warehouse. Deliberate.   |

**No older year is loaded now** (owner decision 2026-12-26 UTC-3, 2026-12-27 UTC,
#1514). The first year held stays as it is for each dataset below. "Held from" is
the first year with an `ok` slice in `cvm_ingest_log`; "published from" is the first
file in the source's directory, both measured on 2026-12-26 UTC-3 (2026-12-27 UTC).

| Dataset                         | Held from | Published from | Note                                                                |
| ------------------------------- | --------- | -------------- | ------------------------------------------------------------------- |
| CIA DFP (annual statements)     | 2019      | 2010           | `_CIA_ITR_DFP_FIRST_YEAR`                                           |
| CIA ITR (quarterly statements)  | 2019      | 2011           | `_CIA_ITR_DFP_FIRST_YEAR`                                           |
| CIA IPE (document index)        | 2015      | 2003           | filings with no protocol cannot be keyed (§2)                       |
| FII monthly, quarterly, annual  | 2019      | 2016           |                                                                     |
| FI lâmina                       | 2024      | 2014           | the code reads the monthly files from 2019; 2014–2018 are in `HIST/` |
| FI balancete (summary table)    | 2019      | 2005           |                                                                     |
| FI perfil mensal                | 2019      | 2019           | complete                                                            |

### Not ingested by decision

- **Company ↔ fund ownership beyond CDA.** Two published edges now exist, and
  neither is inferred: `cvm_fi_cda_acoes.cd_ativo` (the B3 ticker, joined to
  `cia_ticker` for the equity side) and `cvm_fi_cda_debentures.cpf_cnpj_emissor`
  (the issuer's own CNPJ, which needs no bridge at all — it joins to `cia_*`
  directly). No name matching, ever.
- **Anything requiring a licence or a login.** `etf_market_snapshot` is the one
  scrape, and it self-skips without its token.

---

## 3. What we ingest and don't serve

The warehouse is wider than the API. This is the honest gap, one row per held
relation, checked against `19_api_contract.sql` on 2026-09-15 (every `api.*`
object and what it reads) and re-checked against every `src/store/analytical/`
file and `dashboard/sources/` on 2026-10-13. "Indirect" means the table feeds `dim_fund` /
`fact_fund_monthly` and so reaches `funds`, `fund_nav` and `panel` without an
endpoint of its own.

### Served

| Held                                                                                                                                                             | Rows                                                                   | Through `api`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `cvm_fi_diario`, `cvm_fidc_mensal`, `cvm_fii_mensal`, `cvm_fiagro_mensal`, `cvm_fip_periodic`, `cvm_fund_registry`                                               | the fund universe and its monthly fundamentals                         | **Indirect**, via `dim_fund` / `fact_fund_monthly`: `funds`, `fund_profile`, `fund_nav`, `search_funds`, `panel` (fund arms), `lookup`, `coverage`. No table is served raw.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `b3_cotahist`                                                                                                                                                    | the COTAHIST tape                                                      | **Yes**: `quotes` and the five typed views, `auctions`, `quote_history`, `quote_latest`, `option_chain`, `option_history`, `option_exercises`, `termo_history`, `panel` (quote arms).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| `cia_account`, `cia_company`, `cia_ticker`                                                                                                                       | listed-company statements and the FCA ticker map                       | **Yes**: `financials`, `company_financials`, `lookup` (company rows with `tickers`), `fund_debentures` (`issuer_tickers`). `cia_filing` reaches `coverage` only (its `financials` row).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `cvm_fi_cda_acoes` / `_cotas`                                                                                                                                    | fund holdings, CDA blocks 4 and 2                                      | **Yes**, via `fund_holdings` — both directions.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `cvm_fi_cda_debentures`                                                                                                                                          | fund → corporate-credit holdings, block 6                              | **Yes**, via `fund_debentures`: its own shape (issuer, maturity, rate structure), by holder CNPJ or by issuer.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `anbima_class_monthly`                                                                                                                                           | ANBIMA class benchmarks                                                | **Yes**, via `anbima_classes`: AUM, flows, returns, fund counts per class / type / total, as published.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `cvm_fidc_cedente`, `cvm_fidc_sacado`, `cvm_fidc_setor`, `cvm_fidc_scr`                                                                                          | FIDC informe tabs I, VIII, II, X (migration 38)                        | **Yes**: `fidc_cedentes` (by fund or by originator CPF/CNPJ/ticker, `cedente_tickers` from the FCA map), `fidc_sacados` (anonymized ranks, by fund only), `fidc_portfolio` (sector hierarchy with `parent`, SCR ladders, tax debt — long), the panel metrics `receivables` / `sacado_top1` / `sacado_top25`, and four `coverage()` rows. On `/fidc`: sector mix, SCR ladder, debtor concentration, named originators.                                                                                                                                                                                                                                                                            |
| `cvm_fidc_tranche`, `cvm_fidc_tranche_flows`, `cvm_fidc_aging`                                                                                                   | FIDC informe tabs X_2/X_3/X_6, X_4, VI, from 2013-01 (HIST ≤2024, issue #556)             | **Yes** (catalog v31): `fidc_tranches` (one row per fund × month × tranche: quotas, quota value, return, promised vs realised performance as filed; tab X_4 flows as an array with CVM's `TP_OPER` labels verbatim, never bucketed) and `fidc_aging` (tab VI long: to-maturity and overdue ladders in ten day-bands plus CVM's filed overdue total, not a sum), and two `coverage()` rows. Their notes, and the catalog's, still say the tabs start in 2025-01 with no archive; the HIST archives carry them from 2013-01 (issue #556), and that API text is a follow-up. Nothing derived; `/fidc` keeps its own gap / subordination reads.                                                                                                                                     |
| `bacen_sgs` — the IPCA set (26 codes: 433, 13522, 7478, the BCB cores, classifications, diffusion, IBGE groups 1635–1643)                                        | inflation as BACEN publishes it                                        | **Yes**, via `inflation` (catalog v30): long, one row per (month, series), values as published in percent plus a derived `acc_12m` (twelve monthly changes chained, NULL unless all twelve present). Group codes 1640–1643 are Comunicação / Saúde / Despesas pessoais / Educação — measured against SIDRA, not IBGE's order. On `/macro`: headline vs cores, 12-month, monitored vs free.                                                                                                                                                                                                                                                                                                       |
| `ibge_ipca_item_monthly`                                                                                                                                         | IBGE SIDRA 1419 + 7060: the IPCA item tree with weights (migration 41) | **Yes**, via `inflation_items`: weight, monthly / YTD / 12-month change per node as published, plus `contribution` = weight × change / 100. On `/macro`: contribution by group, latest month.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `cvm_fidc_aging`, `cvm_fidc_mensal`, `cvm_fii_mensal`, `cvm_securit_serie`, `fact_fund_monthly` (via the 15_fraud_screens.sql screens)                           | the forensic screens (catalog v31)                                     | **Yes**, as signals: `screen_zombie_growth`, `screen_evergreen_aging`, `screen_delinquency_drivers` (FIDC), `screen_captive_vehicles` (FII), `screen_overdue_securit` (CRI/CRA), `screen_dormant_funds`, `screen_dormant_trend` (FI). One definition with the dashboard (each wraps the public screen `/suspicious`, `/dormant`, `/fidc` read); every row carries `screen` and `params`; no score. The tables themselves are still not served raw — `cvm_fidc_aging` and `cvm_securit_*` stay candidates below.                                                                                                                                                                                  |
| `b3_lending_open_position` (`is_total` rows), `b3_lending_rate`, `b3_lending_trade`, `b3_investor_participation`, `b3_index_portfolio`, `b3_instrument_registry` | the B3 BDI group (migrations 39, 40)                                   | **Yes**, through the analytical layer (`20_short_interest.sql`, `21_lending_participants.sql`): `short_interest` (balance, `pct_float` with `float_basis` and `float_denominator`, days to cover, lending rates), `short_interest_by_sector`, `investor_flow` (daily first differences of the month-to-date snapshots, T+2; `flow_basis = unknown_opening_snapshot` rows carry NULL flows), `lending_trades` and `lending_participants` (brokerages, not owners; `internal_legs` / `internal_qty` beside the totals). Five `coverage()` rows state the ratchet. No landing table is granted to a client role. `b3_investor_participation_monthly` is read only by the dashboard's `/flows` page. |
| `cia_event` | IPE filings and fatos relevantes | **Yes** (catalog v38, `26_api_events_macro.sql`): `company_events` — one company (resolved by `api.company_ref`, exactly as `financials`: FCA ticker map, CNPJ or CVM code, never a name), one row per protocol at its newest version, text as filed, CVM's RAD `link_download` as `source_url`, window on the delivery date; one `coverage()` row whose notes state that history starts in 2015 and protocol-less filings are not held (§2). |
| `bacen_sgs` — the seventeen non-inflation series (432, 11, 12, 189, 188, 25, 1, 21619, 4380, and the fiscal 13762, 5793, 5727 in % of GDP since catalog v78, 4513 since v83, the IC-Br index levels 27574–27577 since v93), `bacen_ptax` | BACEN macro and PTAX | **Yes** (catalog v38): `macro_series` (one series by label or SGS code, registry mirrored from `SGS_SERIES` minus `INFLATION_SERIES`, `unit` and `frequency` on every row; measured 2026-09-25: SELIC_META is published ahead to the next Copom date, SGS 25 is the OLD-RULE poupança return per anniversary day) and `ptax` (compra / venda per currency, BRL per unit, the Fechamento bulletin for a completed day — measured against SGS 1 and Olinda), and `coverage()` rows `macro_series` and `ptax`. Nothing derived. |
| `fnet_document`, `fnet_document_filter`, `dim_fund` + `cvm_fund_registry` (via `25_api_filing_screens.sql`) | filing behaviour: restatements, delivery lag, silence | **Yes** (catalog v37), as signals: `screen_restatements` (per `cnpjFundo` link, re-filings in a trailing delivery window, RE vs RC), `screen_late_filers` (first FNET delivery of the monthly informe against the deadline Resolução CVM 175 states — FIDC Anexo II art. 27 III, FII Anexo III art. 36 I, 15 days — cited on every row, measured from 2024-12 FIDC / 2025-07 FII) and `screen_silent_filers` (registry-active funds whose last filing in CVM's own tables is N complete months behind `latest_complete_period`, FNET's newest delivery as context). No fund is identified by name. |
| `fnet_document`, `fnet_document_filter` | the FNET register: versions, restatements, delivery timestamps, fund links (migration 42) | **Yes** (catalog v33, `24_api_fnet.sql`): `fund_documents` (one fund's documents through its `cnpjFundo` links, newest delivery first, with FNET's download link as `source_url`) and `fund_restatements` (every `versao` > 1, with an eligible predecessor when one is supported by the exact fund link, category, type, species, raw reference and delivery evidence. Unlinked events keep `cnpj` NULL), and one `coverage()` row (`fnet_documents`, keyed on the delivery day). A document's fund is a link row or unknown — never its name; links come from the fortnightly sweep, so the newest documents may have none yet. |
| `fnet_document_pair`, `fnet_document_diff` (via `fnet_document_body` hashes) | what a restatement changed, field by field (migration 46) | **Yes** (catalog v40, `24_api_fnet.sql`): `fund_restatement_diff` (one row per differing field of a compared pair, needs `p_cnpj` or `p_fnet_id`; text as printed, `old_num` / `new_num` / `delta` on numeric leaves only, `match_basis` path / key / position) and `fund_restatements`' `n_fields_changed` / `diff_status`, for the pair it serves only. FIDC informe mensal, restatements delivered from 2026 on; no body is kept. |
| `bacen_expectativas` | the Focus survey | **Yes** (catalog v39): `focus_expectations`, one row per indicator × survey date × horizon × statistic. Also read by `/macro` and `/rates`. |
| `cvm_fii_imovel` | the FII property register: vacancy, delinquency, revenue share per property | **Yes** (catalog v39): `fii_property_history`. Also read by `/fii`. |
| `cvm_fi_perfil` | FI monthly investor profile: holder counts and shares of PL for 16 investor types, largest holder's share | **Yes** (catalog v92, `47_api_fund_investors.sql`, #1090): `fund_investors`, one FI fund's months, as filed (typed column, then validated raw for older months); nothing merged or totalled. Also read by `/fi`. |

### Held and not served — candidates

Each of these is a real gap a caller could reasonably want; none has an
endpoint. Listed with what serving it would take.

| Held                                                                                           | Rows                                                                                                                                             | Why not yet / what it would take                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `cvm_fiagro_mensal.vl_quota` / `nr_cotst` / `vl_total`; `cvm_fidc_mensal.vl_total` (2019–2024) | FIAGRO quota, quotaholders and total assets — filed on every monthly row since 2025-05; FIDC total assets from the pre-2025 file (~82 % of rows) | **No.** `fact_fund_monthly`'s fiagro arm is a copy of the fidc arm and sets all three `NULL`, so `fund_nav` returns them null by construction (declared in `catalog().applicability`). Candidate: pass them through in the fiagro arm (and `vl_total` in the fidc arm); the applicability block and its lockstep test then have to follow. Measured 2026-09-15.                                                                                                                                                                   |
| `cvm_fii_periodic` | FII quarterly and annual filings (`trimestral_geral`, `trimestral_complemento`, `anual`, `dfin`) | **No**, and read by nothing. `vw_fii_periodic_latest` (migration 43) has no reader, and `/fii` no longer reads the table: `fii_property_explorer.sql` moved to `cvm_fii_imovel`, which is served (above). |
| `cvm_securit_*` (4 tables) | CRI/CRA vehicles, series, flows, statements | **Partly**, and structural: CRI/CRA are notes, not funds, and would need a third id type (the securitiser's CNPJ plus a series key). `cvm_securit_serie` answers the signal `screen_overdue_securit` (v31) and, since v62, `portfolio_instruments` (one row per series, matched by CETIP code) and `portfolio_credit_returns`. `cvm_securit_fluxo` and `cvm_securit_dfin` are read only by `/securit`. `cvm_securit_mensal` is read by nothing: its one view, `instrument_activity`, has no reader. |
| `etf_market_snapshot`, `cvm_etf_registry` | scraped ETF NAV / price / quotaholders; the ETF registry | **Partly.** Since v56–v68 `portfolio_fees`, `portfolio_fee_peers` and `portfolio_equivalents` return the snapshot's fee, PL and quotaholders as third-party fields (`etf_site_*`), and `portfolio_resolve` matches a registry ticker. There is no snapshot endpoint of its own; `/etf` reads it through `etf_market_latest`. Post-CVM-175 ETFs have no monthly CVM row, so this is the only ETF fundamentals path. Candidate: `etf_snapshot(p_ticker)`. |
| `b3_corporate_event` | splits, bonuses, groupings | **Partly.** The events have no endpoint of their own, but `quote_history` and `panel` serve `close_adj`, backward-adjusted for splits, groupings and bonus shares (`api.close_adj_ratio`, which refuses a window it cannot adjust), and `close_total_return` adds cash distributions from `b3_cash_dividend` (#418). The first measurement (2026-08-31, below the 90% bar) is in `docs/planning/INSTRUMENTS.md`. Candidate: serve the events themselves (`corporate_events(p_ticker)`) without applying them. |
| `cvm_fi_balancete_resumo` | fund accounting summary: COFI group totals and fee accounts, one row per fund × month (migration 59) | **Partly.** `portfolio_fees` reads its fee accounts for the fee estimate (`adm_fee_flow`, `*_pct_annual_est`); there is no endpoint of its own. The account-level `cvm_fi_balancete` (~174M rows, 31 GB, never read) was emptied by migration 62 and has no writer. |
| `cvm_fi_extrato`, `vw_fi_extrato_latest` | the terms and fees each fund or class files in CVM's Extrato das Informações (migration 66): administration fee, performance fee (numeric, benchmark, method, text), entry and exit fees, custody fee, redemption terms, `CLASSE_ANBIMA` | **Yes, through `api.portfolio_fees`** (catalog v52): the primary disclosed-fee source, ahead of the lâmina and cad_fi, with `disclosed_origin`, the Extrato's own fee columns, and the reading rules (a filed 0 is `filed_zero`, a value above 5 is withheld as `implausible_filed`). Nothing else reads it. A CVM 175 row is the class (no subclass column); `taxa_adm` is as filed and its unit is not stated by CVM. |
| `cvm_fi_lamina`, `vw_fi_lamina_latest` | the fees and redemption terms each fund files in CVM's lâmina (migration 65): administration, performance (text), entry, exit, expense ratio, D+ quote and payment days, minimums | **Yes, through `api.portfolio_fees`** (catalog v51, second source since v52 behind the Extrato; also the only source of the declared expense ratio `lamina_pr_pl_despesa`). Each monthly file holds only the lâminas filed that month, so read the current one through the view (`age_months` says how old). Fees are as filed, unit not stated by CVM. |
| `cvm_registro_fundo`, `cvm_registro_classe`, `cvm_registro_subclasse` | the CVM 175 levels (migration 67): fund by `ID_Registro_Fundo`, class by `ID_Registro_Classe` with its fund's id, `Classe_Cotas` and `Classificacao_Anbima`, subclass by `(ID_Registro_Classe, ID_Subclasse)` with no CNPJ | **No.** New (#543). Serving the walk would take a view joining class to fund by id, read by `api.portfolio_resolve` / `portfolio_lookthrough`; not built yet. |
| `cvm_fidc_garantia` | FIDC tab X_7 (migration 45): value of guarantees on the credit rights and a percentage, per fund × month, from 2019-11 | **No.** New; nothing reads it yet. CVM's dictionary leaves both columns undescribed and the percentage's denominator does not reconcile to one sibling total, so it is stored as filed. Most funds file zeros (28 of 4,383 non-zero in 2026-08). Candidate: a `kind = 'guarantees'` arm in `fidc_portfolio`, with the unstated denominator in its note, plus a `coverage()` row. |
| `mkt_series` | UST / Brent / OFR FSI (migration 48) | **No.** Landed for the DUSTIN-BR research dataset (`research_examples/dustin_br/`). The DI1 contracts and B3 curves beside them are served since v42 (`future_curve`, `future_series`, `curve`, `curve_history`), and IC-Br since v93 (`macro_series`). VIX is not ingested at all (Cboe licence). |
| `cvm_fi_cda` | CDA block 1, government bonds per fund-month (one row per bond since migration 49) | **Partly.** `portfolio_lookthrough` lists block 1 bonds per fund (repo collateral apart); there is no endpoint of its own. `/fi` and `/rates` read it. Blocks 4, 2 and 6 are served. |

### Historical stops and subsequent changes

Checked on 2026-10-13: each table below was written by its ingest and read by no
view an endpoint or a page uses, no `api.*` function and no `dashboard/` source.
A grep for each name over `src/store/analytical/`, `serve/`,
`supabase/functions/`, `dashboard/` and `sdk/` finds only the grants file or a
comment.

**Owner decision 2026-10-18 (#877), with a subsequent exception for court documents.** Retain the eight tables and historical
rows after stopping their ingestion. Registry levels remain separate from the
continuing fund register. The court collector subsequently resumed. See its
[schedule](../../.github/workflows/rj_collect.yml) and [recovery job](../../.github/workflows/watchdog.yml).
Verify individual receipts before treating a source as current.

| Held | Last written by | Note |
| ---- | ---------- | ---- |
| `cvm_registro_fundo`, `cvm_registro_classe`, `cvm_registro_subclasse` | `src/pipeline/ingest_misc.py` `ingest_registro_level` | **Stopped (#877).** The CVM 175 levels. `cvm_fund_registry`, written in the same slice, is what everything reads. |
| `cvm_fidc_garantia` | `src/pipeline/ingest_fidc.py` `ingest_fidc_garantia` | **Stopped (#877).** The one CVM table checked by `DataValidator` on CNPJ, date and number. |
| `cvm_fii_periodic` | `src/pipeline/ingest_fii.py` `ingest_fii_periodic` | **Stopped (#877).** `vw_fii_periodic_latest` has no reader. |
| `cvm_securit_mensal` | `src/pipeline/ingest_securit.py` `ingest_securit_mensal` | **Stopped (#877).** `instrument_activity` (migration 43) reads it and is read only by `scripts/queries/`. |
| `fnet_document_body` | `src/pipeline/fnet_diff.py` | A cache of downloaded bodies; `fnet_document_pair` and `fnet_document_diff` are what is served. |
| `rj_case`, `rj_document` | `src/pipeline/ingest_rj.py`, `ingest_rj_djen.py` | **Scheduled again after #877.** Stored links are used by `public.rj_document_new` and `public.rj_coverage`, both revoked from the client roles. `api.rj_listed_documents` reads `cia_event`, not these. |
| `cvm_fi_balancete` | nothing since migration 62 | Emptied, not dropped, because migration 22 still alters it. |

### Shown on the dashboard, not served

These tables reach a page but no `api.*` function or view:

- `cvm_securit_fluxo` (`/securit`, through `fact_security_monthly`)
- `cvm_securit_dfin` (`/securit`, a filing count only)
- `mkt_series` (`/rates`)
- `b3_investor_participation_monthly` (`/flows`)

### Served, not on any dashboard page

No dashboard source reads an `api.*` object; the pages read the tables and
analytical views directly, at build time. These are served and on no page:

- **Listed companies:** `cia_account`, `cia_filing`, `cia_event` (`financials`,
  the statement functions, `company_events`, `rj_listed_documents`). The
  unpublished `webapp/` holds the pages (`OPEN_ITEMS.md` item 3).
- **Filings:** every `fnet_*` table (`fund_documents`, `fund_restatements`,
  `fund_restatement_diff`, `screen_restatements`, `screen_late_filers`,
  `screen_silent_filers`).
- **Per instrument:** the `quote_history` family, `option_chain` /
  `_history` / `_exercises`, `termo_history`, `index_history`
  (`b3_index_level`), `lending_trades` / `lending_participants`
  (`b3_lending_trade`), `credit_market_history` (`fact_credit_market_full`),
  `credit_implied_rate` (`b3_credit_implied_rate`, calculated; the ANBIMA
  comparison behind its tags stays private).
- **Corporate actions:** `b3_corporate_event`, `b3_cash_dividend` (only inside
  `close_adj` and `close_total_return`).
- **Fund documents:** `cvm_fi_cda_debentures` (`fund_debentures`; `/holdings`
  shows block 4 debentures, not block 6), `cvm_fi_lamina`, `cvm_fi_extrato`,
  `cvm_fi_cda_fund_name`, and `anbima_class_monthly` outside the ETF classes.

### Not served by design

| Held                                                                                                                                      | Why                                                                                                                                                                                                          |
| ----------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `cvm_ingest_log`                                                                                                                          | The audit table. Operator-only (`12_grants_and_rls.sql`); `/ops` reads it through the build-time connection, never a client role.                                                                            |
| `mv_savings_flow_monthly` / `api.mv_savings_flow_monthly`                                                                                 | Reproduced as-found so CASCADE recreates cannot destroy it; revoked from `anon` and `authenticated` in both schemas. Not in the catalog, not documented.                                                     |
| `anbima_etf_class_monthly`                                                                                                                | An ETF-only compatibility **view** over `anbima_class_monthly`; `anbima_classes` with `p_category = 'ETF'` is the served form.                                                                               |
| `dim_*`, `fact_security_monthly`, `vw_*`, `mv_b3_monthly_activity`, `instrument_activity`, `etf_daily`, `etf_latest`, `etf_market_latest` | Analytical-layer objects the dashboard reads; the API reads what it needs through them (`dim_fund`, `fact_fund_monthly`, `vw_b3_instrument_typed`, `vw_company_ticker`) and never exposes them as resources. |

### Two things the audit found beside the tables

- **`coverage()` has no row for holdings or debentures.** `fund_holdings` and
  `fund_debentures` are served and documented, but nothing tells a caller how far
  CDA data goes. Until a row exists, take the freshness from the rows themselves
  (`ORDER BY period DESC LIMIT 1`) or from `/ops`. A row would be read from
  `cvm_ingest_log` (the CDA slices' last `ok`), not from a `MAX(period)` over the
  holdings tables inside the anonymous budget.
- **The screens' grants gap is closed; the rest of it is not (2026-09-24, catalog
  v31).** The `fraud_screen_*` functions and `fidc_delinquency_drivers` used to
  carry `GRANT EXECUTE … TO anon, authenticated` in schema `public`, unreachable
  only because `public` is not in Supabase's exposed-schemas list. They are now
  revoked from `PUBLIC`, `anon` and `authenticated` (`15_fraud_screens.sql`), served
  to callers only through the `api.screen_*` wrappers (`23_api_screens.sql`,
  SECURITY DEFINER), and `23` fails the apply if either client role can still
  execute one. Verified before revoking: the dashboard reads them at build time as
  the `postgres` login (`EVIDENCE_SOURCE__supabase__user`, `dashboard/README.md`) —
  the same connection that reads the operator-only `cvm_ingest_log` on `/ops` — so
  no page depended on the client grants. **Still open:** the `fund_performance_*`,
  `etf_*` and ranking functions (14, 16, 17) and the SECURITY INVOKER analytical
  functions granted in `12_grants_and_rls.sql` keep their `anon, authenticated`
  grants; same defence-in-depth gap, not in this change.

---

## 4. How it is served

### The shape

Five objects do the work. Everything else is a typed view over `b3_cotahist`.

```
coverage()  →  what is here, and how complete   (read this FIRST)
lookup()    →  a name/ISIN/CNPJ/ticker → an id you can query
panel()     →  (id, date, metric, value) — mix tickers and fund CNPJs
quote_*()   →  one instrument's own series
fund_*()    →  one fund's own series
```

`panel` is the primitive. Correlation, ranking and spreads are reductions of a
panel and happen in the client — there is no server-side reduction, by design.

### Grain, family by family

This is the part that decides what a question can even mean.

| Family  | Native grain                         | Served as                    | Consequence                                                                                      |
| ------- | ------------------------------------ | ---------------------------- | ------------------------------------------------------------------------------------------------ |
| B3 cash | **session**                          | day, or month = last session | a monthly close is a real print, never an average                                                |
| FI      | fund × day (`cvm_fi_diario`)         | **month**                    | `panel` rolls daily to monthly; the daily rows exist but the panel does not serve them for funds |
| FIDC    | fund × month-end                     | month                        | `delinquency` is a **BRL value**, not a rate — divide by `nav` yourself                          |
| FII     | fund × month                         | month                        | the only family carrying `yield`                                                                 |
| FIAGRO  | fund × month                         | month                        | begins 2025-05; a shorter axis, not a thinner one                                                |
| FIP     | fund × **filing date** × share class | month                        | files 3–4× a year, not annually — see below                                                      |
| CIA     | company × filing × account line      | **not served**               | the grain is a statement line, which no fund-shaped endpoint fits                                |

**FIP is the one to know about.** It reads as annual and is not: a fund files
quarterly (`inf_trimestral`) or three times a year (`inf_quadrimestral`), one
row per share class each time. Until 2026-08-31 the key was
`(cnpj, doc_type, period_year)` and **72–77% of every published file was
discarded** on upsert — which is exactly why FIP looked like a single 31
December row per fund. The key is now
`(cnpj, doc_type, period, classe_cota, row_hash)`; a backfill is what makes the
stored data match.

### What the API will not do

- **No fabricated observations.** A missing month is absent, never
  interpolated, never carried forward.
- **`as_of` ≠ `complete_through`.** The first is the newest row held; the
  second is the last period believed complete. A partially-published month sits
  between them, and `coverage()` returns both so it cannot be mistaken for a
  finished one.
- **Prices are unadjusted.** A split reads as a real ~50% jump. `close_unit`
  (close ÷ quotation factor) makes levels comparable across papers quoted per
  lot; `adjusted` is `false` on every row and stays false until the factor
  convention is verified.
- **1,000 rows per response, for everyone.** `db-max-rows` is server-wide.
  Signing in raises ids, page sizes and the query budget — never this. The
  Python SDK raises `SiloTruncated` rather than hand back a short series.

---

## 5. Which code calls which service

**Block 5 (#1523, 27 December 2026).** Run
`python -m scripts.audit_cda_bancos path/to/monthly.zip --month 2026-08`
from the repository root with a local archive. The audit reads exactly one
monthly member, prints aggregate JSON and makes no network or database calls.
The existing `cda` selector remains block 1. Only the explicit `cda_bancos`
selector accepts a reviewed receipt for one monthly ZIP and a loopback test
database. It can use local bytes or the shared archive fetcher. In backfill.yml
the selector routes exclusively to a disposable PostgreSQL service. Daily and
HIST jobs exclude it. The SQL consumer is `api.portfolio_lookthrough` and the
portfolio engine reports `look_through.bank_credit` separately.

**FII rental members (#1525, 29 December 2026).** Run
`python -m scripts.audit_fii_locacao path/to/yearly.zip --year 2025`. It prints
aggregate JSON and uses no network or database. Only the `trimestral_locacao`
selector reads the 2 members. It takes one archive year, that reviewed receipt
and a loopback test database. No workflow, daily run or default backfill calls it.
The SQL readers are internal and have no client grant.

**Share buybacks (#1526, 29 December 2026).** Run
`python -m scripts.audit_cia_recompra path/to/snapshot.zip`. It prints aggregate
JSON and uses no network or database. Only the `recompra_acoes` selector reads the
file, with that reviewed receipt and a loopback test database. A repeated request
is conditional. No workflow, daily run or default backfill calls it, and it never
reads FRE, DFP, ITR, FCA, IPE or VLMO. The SQL readers are internal and have no
client grant.

**25 December 2026 · Brasília.** This map follows the interfaces in
[`src/fetchers/`](../../src/fetchers/) and related direct readers at
[17a31dd](https://github.com/PedroDnT/SILO-BZ/tree/17a31ddb59751b4dffc6548e80b886ef9ccfedaf).
The date applies to every row. The map establishes code paths. Live access,
ingestion, historical completeness and monitoring require separate evidence
in the [gap register](DATABASE_MAINTENANCE.md#service-map-gaps-checked-2026-12-25).

**Scheduled** means a configured workflow reaches the reader. **Manual** means
dispatch, notebook or CLI. **Unused** means no caller was found in the pipeline,
scripts or serving code. Conditional access remains unverified. Use the
[daily](../../.github/workflows/daily_ingest.yml) and [backfill](../../.github/workflows/backfill.yml)
definitions to resolve the run mode.

The map accounts for the 39 possible keys from [coverage](../../src/store/analytical/19_api_contract.sql)
and [catalog research metadata](../../serve/catalog.py). The [parity test](../../tests/test_catalog_research.py)
checks those definitions. An em dash means there is no dedicated freshness
key for that slice. An aggregate date cannot verify individual components.

### Fund and company archives

The [archive client](../../src/fetchers/cvm_fetcher.py) uses the
[member matrix](../../src/fetchers/cvm_config.py). A [separate reader](../../src/fetchers/cia_fetcher.py)
handles ITR and DFP members. Follow [the pipeline](../../src/pipeline/cvm_pipeline.py)
to the entity readers linked below. Across all five families, `funds` summarizes the
[last reporting period](../../src/store/analytical/01_dim_fund.sql) and `fund_nav`
summarizes [monthly facts](../../src/store/analytical/04_fact_fund_monthly.sql).
These two keys cannot establish registry freshness or historical file coverage.

| Archive path and consumer | Status, and why | Dataset or gap | Coverage key |
| ------------------------------- | --------------- | -------------- | ------------ |
| [Reader](../../src/pipeline/ingest_fi.py) · `FI/DOC/INF_DIARIO` | scheduled daily, `HIST/` by backfill | `cvm_fi_diario` including 2019–20 archives. Earlier years → `cvm_fi_month_end_hist` only | `funds_fi` (excludes ETFs and the separate pre-2019 month-end table) |
| [Reader](../../src/pipeline/ingest_fi.py) · `FI/DOC/CDA`, blocks 1, 2, 4, 6 | scheduled, `HIST/` by backfill | `cvm_fi_cda`, `_acoes`, `_cotas`, `_debentures`, `cvm_fi_cda_fund_name`. See §2 for other blocks | — |
| [Reader](../../src/pipeline/ingest_fi.py) · `FI/DOC/PERFIL_MENSAL`, `LAMINA`, `EXTRATO`, `BALANCETE` | scheduled, yearly Extrato by backfill | `cvm_fi_perfil`, `cvm_fi_lamina`, `cvm_fi_extrato`, `cvm_fi_balancete_resumo` | — |
| `FI/CAD` · [legacy and history](../../src/pipeline/ingest_fi.py), [class register](../../src/pipeline/ingest_misc.py), [ETF seed enrichment](../../src/pipeline/ingest_etf.py) | scheduled, level tables stopped (#877), subclass excluded | `cvm_fund_registry`, `cvm_fi_cad_hist`, `cvm_etf_registry` | — |
| [Reader](../../src/pipeline/ingest_fidc.py) · `FIDC/DOC/INF_MENSAL` and `HIST/` | scheduled, `HIST/` by backfill | `cvm_fidc_mensal`, `_tranche`, `_tranche_flows`, `_aging`, `_setor`, `_scr`, `_sacado`, `_cedente`. Tab X_7 (`cvm_fidc_garantia`) stopped (#877), see §2 for other tabs | `funds_fidc`, `fidc_cedentes`, `fidc_sacados`, `fidc_sectors`, `fidc_scr`, `fidc_tranches`, `fidc_aging` |
| [Reader](../../src/pipeline/ingest_fii.py) · `FII/DOC/INF_MENSAL`, `INF_TRIMESTRAL`, `INF_ANUAL`, `DFIN` | scheduled for monthly and the property member | `cvm_fii_mensal`, `cvm_fii_imovel`. The other quarterly members, annual and `DFIN` (`cvm_fii_periodic`) stopped (#877). Tenant sectors and contracts: manual, local rehearsal only (#1525) | `funds_fii`, `fii_property_history` |
| [Reader](../../src/pipeline/ingest_misc.py) · `FIP/DOC/INF_TRIMESTRAL`, `INF_QUADRIMESTRAL` | scheduled | `cvm_fip_periodic` | `funds_fip` |
| [Reader](../../src/pipeline/ingest_misc.py) · `FIAGRO/DOC/INF_MENSAL` | scheduled | `cvm_fiagro_mensal` | `funds_fiagro` |
| [Reader](../../src/pipeline/ingest_securit.py) · `SECURIT/DOC/INF_MENSAL_{CRA,CRI,OTS}` class and flow members and `DFIN_{CRA,CRI}` | scheduled | `cvm_securit_serie`, `cvm_securit_fluxo`, `cvm_securit_dfin`. Header member (`cvm_securit_mensal`) stopped (#877) | — |
| [Reader](../../src/pipeline/ingest_credit_entities.py) · originator and debtor members of the same archives | manual CLI | `credit_entity_graph`. [`capture_cri_registry.py`](../../src/pipeline/capture_cri_registry.py) saves the CRI archive to local files, no table | — |
| [Reader](../../src/pipeline/ingest_cia.py) · `CIA_ABERTA/CAD`, `DOC/IPE`, `FCA`, `ITR`, `DFP` | scheduled | `cia_company`, `cia_event`, `cia_ticker`, `cia_filing`, `cia_account`, `cia_share_count`, `cia_parecer` (not served) | `financials`, `company_events` |
| `CIA_ABERTA/DOC/FRE` · [capital, free float and other securities](../../src/pipeline/ingest_cia.py), [governance members](../../src/pipeline/ingest_fre_governance.py), [workforce and diversity members](../../src/pipeline/ingest_fre_workforce.py) and [25 historical members](../../src/pipeline/ingest_fre_historical.py), backfill only (neither served) | scheduled, [version reconciliation](../../src/pipeline/fre_filings.py) by CLI | `cia_fre_*` and `cvm_fre_*` by filing and version | `company_governance` measures four members only (§11) |
| [Reader](../../src/pipeline/ingest_vlmo.py) · `CIA_ABERTA/DOC/VLMO` | scheduled | `cvm_vlmo_filing`, `cvm_vlmo_movement` | `insider_trades` (movements only) |
| [Reader](../../src/pipeline/ingest_recompra.py) · `CIA_ABERTA/EVENTOS/RECOMPRA_ACOES` | manual, local rehearsal only (#1526) | `cvm_cia_recompra_*`, empty in production | — |
| [Reader](../../src/pipeline/ingest_oferta.py) · `OFERTA/DISTRIB` | manual, backfill only, not in the daily scope | `cvm_oferta_distrib_160`, `cvm_oferta_distrib_400` | — |

### Filing downloads

| Fetcher → consumer | Status, and why | Dataset or gap | Coverage key |
| ------------------ | --------------- | -------------- | ------------ |
| [PDF reader](../../src/fetchers/rad_fetcher.py) → [`escritura_debt_terms_pipeline.py`](../../src/pipeline/escritura_debt_terms_pipeline.py) (downloader shared through [`debt_terms_runner.py`](../../src/pipeline/debt_terms_runner.py)), following `cia_event.link_download` | manual (`fre_debt_terms.yml`, dispatch only) | `cia_escritura_debt_terms_extracted`, `cia_escritura_debt_terms_run` | — |

### Monetary series, exchange rates, expectations and bank reports

| Service and interface | Consumer | Status, and why | Dataset or gap | Coverage key |
| --------------------- | -------- | --------------- | -------------- | ------------ |
| [Series by code and date](../../src/fetchers/bacen_fetcher.py), REST/JSON | [`ingest_sgs`](../../src/pipeline/bacen_pipeline.py) | scheduled daily, deployed base override **unverified** | `bacen_sgs` by code and date. Check CDI 12 separately from inflation 433. | `macro_series`, `inflation` |
| [Currency-period OData](../../src/fetchers/bacen_fetcher.py) (`CotacaoMoedaPeriodo`) | [`ingest_ptax`](../../src/pipeline/bacen_pipeline.py) | scheduled | `bacen_ptax` | `ptax` |
| Dollar-specific, single-day and currency-list helpers | none | unused | **gap** | — |
| Survey releases via OData | [`ingest_expectativas`](../../src/pipeline/bacen_pipeline.py) | scheduled | `bacen_expectativas` | `focus_expectations` |
| Interest-rate lookup (`get_taxas_juros`) | none | unused | **gap** | — |
| [Quarterly institutions and account reports](../../src/fetchers/bcb_ifdata_fetcher.py) | [`ingest_quarter`](../../src/pipeline/ingest_ifdata.py) | scheduled daily | `bcb_ifdata_institution`, `_account`, `_value` | `bank_financials` (reported values only) |

**[Notice 46.468](https://github.com/PedroDnT/SILO-BZ/issues/1489) · 9 December 2026.** The direct readers found were the REST/JSON path above
and the [research notebook](../../notebooks/fund_performance/01_build_fund_panel.ipynb)
using [`sgs_daily`](../../src/fund_performance/fundlib.py) for 12, 1 and 433.
The [scheduled performance reader](../../src/fund_performance/inputs.py) reads
stored values. Other [notebook downloads](../../src/fund_performance/fundlib.py)
include registries, daily fund files, monthly factors and retail bond prices.
Local downloads do not establish warehouse coverage.

Neither default reader uses the SOAP/WSDL service scheduled to close on 15 January 2027.
Track the OData interface available from 15 December 2026 and HTML catalog discovery separately.
Deployed overrides remain unknown.
Keep the notice date, effective dates and first observation separate on replay.

### Trading, lending, instruments and fund documents

| Fetcher and interface | Consumer | Status, and why | Dataset or gap | Coverage key |
| --------------------- | -------- | --------------- | -------------- | ------------ |
| [Daily and yearly session ZIPs](../../src/fetchers/b3_fetcher.py) | [`b3_pipeline.py`](../../src/pipeline/b3_pipeline.py), [`market_pipeline.py`](../../src/pipeline/market_pipeline.py) (session check) | scheduled, yearly by backfill | `b3_cotahist` | `quotes`, `derivatives` |
| [Rolling lending and participation exports](../../src/fetchers/b3_bdi_fetcher.py) | [`b3_pipeline.py`](../../src/pipeline/b3_pipeline.py) | scheduled, rolling window only, verify each session (§1) | `b3_lending_open_position`, `_rate`, `_trade`, `b3_investor_participation`, `_monthly`, `b3_instrument_registry` | `short_interest`, `short_interest_by_sector`, `lending_trades`, `lending_participants`, `investor_flow` |
| OTC credit export | [`b3_credit_pipeline.py`](../../src/pipeline/b3_credit_pipeline.py) | scheduled ([events job](../../src/pipeline/run_b3_events.py)), window by backfill | `b3_credit_*` captures and `fact_credit_observation` | `credit_market_history` |
| [Index constituents](../../src/fetchers/b3_bdi_fetcher.py) | [`b3_pipeline.py`](../../src/pipeline/b3_pipeline.py) | scheduled | `b3_index_portfolio` | — |
| [Yearly index levels](../../src/fetchers/b3_index_fetcher.py) | [`b3_pipeline.py`](../../src/pipeline/b3_pipeline.py), [`ingest_b3_index.py`](../../src/pipeline/ingest_b3_index.py) | scheduled ([events job](../../src/pipeline/run_b3_events.py)) | `b3_index_level` | `index_history` |
| [Corporate events and dividends](../../src/fetchers/b3_corporate_events_fetcher.py) | [`b3_pipeline.py`](../../src/pipeline/b3_pipeline.py), [`ingest_b3_events.py`](../../src/pipeline/ingest_b3_events.py), [`ingest_b3_cash_dividends.py`](../../src/pipeline/ingest_b3_cash_dividends.py) | scheduled ([events job](../../src/pipeline/run_b3_events.py)) | `b3_corporate_event`, `b3_corporate_event_sweep`, `b3_cash_dividend` | — |
| [Consolidated trade file](../../src/fetchers/b3_trade_consolidated_fetcher.py) | [`b3_pipeline.py`](../../src/pipeline/b3_pipeline.py) | scheduled ([events job](../../src/pipeline/run_b3_events.py)) | `b3_trade_consolidated` | `trade_consolidated_history` (FORWARD segment) |
| [Price reports and reference rates](../../src/fetchers/b3_pesquisapregao_fetcher.py) | [`market_pipeline.py`](../../src/pipeline/market_pipeline.py) | scheduled, history by `market_backfill.yml` | `b3_futures_settlement`, `b3_reference_rate` | `di_futures`, `dollar_futures`, `reference_curves` |
| [Paged fund document register](../../src/fetchers/fnet_fetcher.py) | [`fnet_pipeline.py`](../../src/pipeline/fnet_pipeline.py), [`fnet_diff.py`](../../src/pipeline/fnet_diff.py), [`fnet_distribution.py`](../../src/pipeline/fnet_distribution.py) | scheduled, history by backfill. Verify bodies and fund links separately | `fnet_document`, `_filter`, `_body`, `_pair`, `_diff`, `fnet_distribution`, `_body` | `fnet_documents` |
| Certificate pages and bodies | [`capture_filing_evidence.py`](../../src/pipeline/capture_filing_evidence.py), [`filing_certificate_sources.py`](../../src/pipeline/filing_certificate_sources.py), the `cri_shadow_*` modules | manual CLI only runs them (a scheduler outside this repository is **unverified**) | local evidence files. **no table** | — |

### Market, inflation, ownership and fiscal series

The [global reader](../../src/fetchers/global_market_fetcher.py) covers the sovereign curve,
crude, stress, factor and volatility interfaces. Check each series independently.

| Fetcher and service | Consumer | Status, and why | Dataset or gap | Coverage key |
| ------------------- | -------- | --------------- | -------------- | ------------ |
| [Monthly inflation items](../../src/fetchers/ibge_sidra_fetcher.py) | [`ibge_pipeline.py`](../../src/pipeline/ibge_pipeline.py) | scheduled (`daily`) | `ibge_ipca_item_monthly` | `inflation_items` |
| [Retail bond CSV and relay](../../src/fetchers/tesouro_direto_fetcher.py) | [`tesouro_pipeline.py`](../../src/pipeline/tesouro_pipeline.py) | scheduled (`daily`) | `tesouro_direto_daily` | — |
| [Sovereign par curves](../../src/fetchers/global_market_fetcher.py) | [`market_pipeline.py`](../../src/pipeline/market_pipeline.py) | scheduled | `mkt_series` | — |
| Crude spot prices, paged API | [`market_pipeline.py`](../../src/pipeline/market_pipeline.py) | scheduled, access tier unverified | `mkt_series` | — |
| Stress index CSV and dated revisions workbook | [`market_pipeline.py`](../../src/pipeline/market_pipeline.py) | daily CSV, revisions on backfill only | `mkt_series` | — |
| Monthly factors | [`market_pipeline.py`](../../src/pipeline/market_pipeline.py) | scheduled | `mkt_series`, internal use | — |
| Volatility CSV | [`market_pipeline.py`](../../src/pipeline/market_pipeline.py) | conditional on a licence, access unverified | `mkt_series` when enabled, otherwise excluded | — |
| [Bond and certificate pages](../../src/fetchers/anbima_debenture_fetcher.py) | [`anbima_debenture_pipeline.py`](../../src/pipeline/anbima_debenture_pipeline.py) | daily prices, [weekly capture](../../.github/workflows/anbima_capture.yml) configured, activation unverified | `anbima_debenture*`, `anbima_cri_cra*` | — |
| [Historical price chart](../../src/fetchers/anbima_chart_fetcher.py) | [`anbima_gap_backfill.py`](../../src/pipeline/anbima_gap_backfill.py) | manual (`indicative_gap.yml`) | `anbima_indicative_gap_pu` | — |
| [Optional managed ETF scraper](../../src/fetchers/apify_etf_fetcher.py) and [page parser](../../src/fetchers/etfsbrasil_scraper.js) | [`ingest_etf_market.py`](../../src/pipeline/ingest_etf_market.py) | scheduled, skipped without credentials, on a timeout, abort or usage limit, the token is **unverified** | `etf_market_snapshot` | — |
| [Quarterly arrears archives](../../src/fetchers/pgfn.py) | [`ingest_pgfn.py`](../../src/pipeline/ingest_pgfn.py) | manual CLI only | `pgfn_group_arrears`, `pgfn_archive_editions` | — |
| [Ownership shards](../../src/fetchers/receita_qsa.py) | [`ingest_qsa.py`](../../src/pipeline/ingest_qsa.py) | manual CLI only. The share path is fixed in the code | `credit_entity_graph` | — |
| Monthly class statistics, bulletin and workbook | [`fetch_latest_boletim_url` and `parse_boletim`](../../src/pipeline/anbima_pipeline.py) | scheduled in [daily ingestion](../../src/pipeline/run_daily.py) | Monthly class aggregates by reference period | [Class statistics](https://github.com/PedroDnT/SILO-BZ/blob/17a31ddb59751b4dffc6548e80b886ef9ccfedaf/src/store/analytical/19_api_contract.sql#L4451) |
| Settlement holiday workbook | [`fetch_holidays`](../../src/pipeline/credit_implied_pipeline.py) | [conditional job](../../.github/workflows/credit_implied.yml), read on empty table or explicit refresh | Input to implied yields, independent of trade capture | — |
| Certificate catalog, registry and optional research search | [catalog](../../src/pipeline/filing_certificate_sources.py), [registry](../../src/pipeline/capture_cri_registry.py), [investigator](../../src/portfolio/investigator/sources.py) | manual or on demand | Identifier → supporting document. Local evidence alone cannot prove historical availability. | — |

### Court documents and the CNJ–CNPJ link (#841)

| Fetcher and service | Consumer | Status, and why | Dataset or gap | Coverage key |
| ------------------- | -------- | --------------- | -------------- | ------------ |
| [Court notices via a regional relay or proxy](../../src/fetchers/rj/djen.py) | [`ingest_rj_djen.py`](../../src/pipeline/ingest_rj_djen.py) | scheduled (`rj_collect.yml`), skipped with no route, and the secrets are **unverified** | `rj_case`, `rj_document` | — |
| Watched cases and CNPJ mentions | [`ingest_djen_watchlist.py`](../../src/pipeline/ingest_djen_watchlist.py) | scheduled, exits when no watchlist secret is set (**unverified**) | `legal_djen_notice` | — |
| [70 registered sites](../../src/fetchers/rj/sites.py), [requests](../../src/fetchers/rj/client.py) and [parsers](../../src/fetchers/rj/parse.py) | [harvest](../../src/pipeline/ingest_rj.py), [administrator index](../../src/fetchers/rj/aj_index.py), [resolution](../../src/pipeline/resolve_rj.py) | scheduled in [court collection](../../.github/workflows/rj_collect.yml), 6 additional sites excluded as known dead | `rj_case`, `rj_document` (links only) | — |
| [Restricted process lookup](../../src/fetchers/datajud.py) | [`ingest_datajud.py`](../../src/pipeline/ingest_datajud.py) | manual CLI, needs a research authorisation flag and a key, no workflow | `legal_process_enriched` | — |

A working document link proves reachability at the time of the check.
[Document coverage](../../src/store/analytical/36_rj_coverage.sql) groups sites by family.
Observed 2026-12-25: 70 of the 73 sites end `ok`. Three are down, and their stored rows are
history, not current coverage (#1404).

| Site | Last good read (UTC-3) | Cause | Held as of that read | Cases with no other source |
| ---- | ---------------------- | ----- | -------------------- | -------------------------- |
| `flyrec.com.br` | 2026-12-09 | server error on `robots.txt` | 2 cases, 2 links | 0 |
| `ecconsultoria.com.br` | 2026-12-10 | TLS failure between CDN and origin | 1 case, 3 links | 1 |
| `fatorfiscal.com.br` | 2026-12-16 | domain does not resolve, registration expired | 3 cases, 90 links | 3 |

No site was read from 2026-10-19 to 2026-12-06 (#877). That is a gap of the collector.
Verify exact company identity and party role independently for each case.

[HTTP handling](../../src/fetchers/http.py), [conditional requests](../../src/fetchers/conditional.py)
and relays support these services and have no independent dataset.
Record [the actual slice and version](../../plan.md#how-to-record-a-slice)
before evaluating historical coverage.

---

## 6. Coverage and entity links

**25 December 2026 · read-only snapshot.** Use this section for observed coverage,
[§5](#5-which-code-calls-which-service) for consumers and exclusions, and
[§11](DATABASE_MAINTENANCE.md#coverage-gaps-2026-12-25) for unresolved checks.
The figures in §§1–4 are historical. Counts describe the warehouse at inspection,
not the full universe published upstream.

### Integrity update for 28 December 2026

These bounded observations supersede the corresponding 25 December statements
below. Keep the older tables as dated evidence. See [the acceptance criteria](../../plan.md#acceptance-criteria-by-work-package).

| Scope | Observation | Still unknown |
| --- | --- | --- |
| Bank financials | Of 51 quarter ends from Q1 2014 through Q3 2026, the account and value tables have rows in Q2 and Q3 2026 only. | Check the published report universe by institution and revision. |
| Governance | All 22 tables from 110, 112, 113 and 114 have 2026 rows. The 2010–2026 filing index has nine issuer/reference/version groups with more than one document ID. | Three 2026 member reads remain incomplete. Resolve each document and its receipt before using ownership evidence. |
| Insider filings and opinions | A movement and exact filing matched in each of 72 months for 2019–2024. The 2025 annual opinion slice has 3,784 rows, including 677 independent-report first items. Annual and interim opinion rows were found in 2019–2026 only within the respective test ranges. | A monthly witness cannot certify all issuers or editions. Preserve item ordinals, filing ID and receipt evidence. |
| Revisions | Of 13,018 compared v1 pairs in the measured window, nine pointed forward and two were simultaneous. Twenty more have tied earlier candidates. | Local #1541 revalidates each comparison and withholds unresolved ties. All filing versions remain in the register. Prior comparison history can be overwritten. Hold historical use pending separate acceptance. |
| Serving | Live catalog v102 has 39 research keys. The audited checkout was at v103. The #1541 branch is v104 locally. Gateway v34 and MCP v2 build 31 contain the three F5 names. Bounded SQL returned rows for all three. | External responses, authorization, parity and historical availability still require separate verification. |

### Bank holdings in fund portfolios (#1523)

**27 December 2026 · isolated PostgreSQL only.** The [August slice
record](research/blc5-acceptance.md) reconciles 95,884 occurrences, 3,119
funds or classes, 179 issuer establishments and BRL 941,137,119,277.69.
A holder × issuer × maturity key loses 33,467 positions. Migration 116 stores
all occurrences by release and ordinal with earlier releases retained.
Public availability before the first observation is unknown.

The local RPC returned 71,699 rows across 3,117 holders. The other two
exceeded the response cap and failed explicitly. Missing NAV leaves weights
unknown. Issuer identity stops at a validated establishment. No IFData or
conglomerate link is assumed. The block 5 cutoff, embargo and amendments were
tested locally. Other blocks and NAV remain latest-known. Production schema,
ingestion and serving have not been activated. Approval stays with #1527.

### FII tenant sectors and rental contracts (#1525)

**29 December 2026 · isolated PostgreSQL only.** The [2025 slice
record](research/fii-rental-acceptance.md) reconciles 31,335 tenant rows and
7,599 contract rows in 2,188 filings, with none rejected. The first reference
date found is 29 March 2019. The number of filings expected is unknown.

A property links by its exact filed name in the same filing version. In 2025 that
is unique for 29,892 tenant rows and 5,191 contract rows. The rest keep a reason.
Shares of fund revenue are usable in 987 filings, all zero in 879 and inconsistent
in 46. The source gives no contract term, area or amount. The time a version was
first public is unknown.

### Share buyback programmes (#1526)

**29 December 2026 · isolated PostgreSQL only.** The [snapshot
record](research/share-buybacks-acceptance.md) reconciles 1,953 programmes, 2,419
quantity lines and 4,375 intermediary lines, with none rejected. Decisions run
from 10 January 1997 to 17 December 2026. The number of programmes expected is
unknown. 57 programme numbers are absent, with no reason given.

A programme links to its company by the filed CNPJ. A quantity line links to one
ticker in force on the decision date in 669 of 1,408 lines decided from 2010, and
in none before. The rest keep a reason. 19 programmes state no quantity and 399
name no intermediary. Status follows the deadline and is no evidence of purchases.
The first observation is 29 December 2026. Earlier states are unknown.

### CNJ to CNPJ

**26 December 2026 · aggregate follow-up.** [#1537](https://github.com/PedroDnT/SILO-BZ/issues/1537) tracks debtor identity.
Separate reads counted 4,972 case rows for 4,280 distinct process keys and
40,131 link records across 4,043 cases. Of 2,753 cases with a recorded 2xx,
1,481 also had a name. Both signals came from the same source for 1,441 cases.
The remaining 40 require a provenance check across sources. The direct debtor
field remained empty. The net increase of one case was in the group with
links, no recorded 2xx and no name. Aggregate counts cannot identify which
cases entered or left.

**27 December 2026 · validation status.** Batches 01–03 tested the queue,
proof checks and transaction recovery on synthetic data. All 74 cutoff
expectations and 12 adversarial checks passed. Seven local database schedules
agreed on 1,003 artificial cases. The 500 selected keys were synthetic.
Batch 04 found no reproducible real draw with dated filings, historical
establishment records and independent labels in the reviewed materials.
No real cases were scored. Precision and recall remain unknown. Keep
automatic attribution and the later holdout on hold.

**25 December 2026 · original baseline.**

[Case collection #841](https://github.com/PedroDnT/SILO-BZ/issues/841) tracks links.
Debtor identity is a separate research question. Count distinct 20-digit
`numero_processo` across sources, then test for a matching key in `rj_document`.
The key format alone does not validate a court number.

| Evidence | Distinct cases | Interpretation |
| --- | ---: | --- |
| 4,971 rows in `rj_case` | 4,279 | Denominator includes cases without a document. |
| 40,129 rows in `rj_document` | 4,042 (94.46%) | 237 lack a link. A link from another source can satisfy this test. |
| At least one stored HTTP 2xx | 2,753 | 1,289 linked cases lack a recorded 2xx. A response code cannot establish content, current access or party role. |
| Nonblank debtor name | 1,799 | 1,626 also have a link. Of these, 1,481 have a recorded 2xx. Start evidence review here. |
| Populated `rj_case.devedor_cnpj` | 0 | Zero direct pairs. All 4,279 remain unresolved through this field. |

The deployed registry separates archived notices (`rj_cases`, one row returned
by a bounded SQL call), listed-company filings (`rj_listed_documents`, 3,281
stored rows for 103 distinct CNPJs and a positive SQL sample for 2026) and mentions (`signal_legal_fiscal_pulse`).
The filing relation has no case key. Both `legal_djen_notice` and
`legal_process_enriched` were empty. None supplies a verified debtor bridge
in this snapshot. A separate candidate list needs its own dated source and
denominator before comparison.

For each potential pair require the exact CNJ, full check-digit-valid CNPJ,
explicit party role and an attributable document with locator, version and dates.
Check the establishment against the public company register as of the relevant
date. A registry hit identifies an entity but cannot prove its role. Keep
co-debtors as separate pairs. Separate creditors, administrators and counsel.
Retain ambiguous, conflicting, inaccessible and unmatched cases with reasons.
Count verified cases and distinct pairs separately, including by court and source.
Preserve publication, first observation, ingestion and supersession times.
Exclude evidence first seen after a research cutoff. Publish aggregate counts only.

### Other entity relationships

| Relationship and grain | Observed evidence | Serving boundary |
| --- | --- | --- |
| Issuer → ticker by security and validity interval | 790 distinct non-null `cia_ticker` CNPJ and trading-code pairs across history | Resolve the interval before joining quotes. Historical pairs are not a current issuer count. |
| Fund → invested fund or debenture by reporting period | In separate unordered samples of 1,000 rows each, all had both fund and target fields populated in `cvm_fi_cda_cotas` and `cvm_fi_cda_debentures` | Validate `cnpj_cota` or `titulo_cetip` and issuer before aggregation. The equity reader `fund_holdings` cannot establish these two exposures. |
| Company → shareholder, officer, related party or committee by filing version | 34,837 shareholder rows. All four original and seven migration 112 tables contain data. All eight migration 113 tables are empty. The three migration 114 tables are absent from the live public schema. | Only four members feed freshness. Preserve percentages, class and amendments. Hold control inference pending #1486 and the filing index. |
| Issuer → insider filing by month and version | 10,813 filing rows in `cvm_vlmo_filing` | Count filings separately from movements. Check current versions and disclosure limits. |
| Institution → reporting quarter | 10,073 distinct `cod_inst` and `ano_mes` pairs in `bcb_ifdata_institution` | Keep institution, conglomerate and leader distinct. Check report availability per quarter. |
| Economic group → arrears, owner or credit counterparty | Seven rows in `pgfn_group_arrears`, zero in `credit_entity_graph` | Root-level evidence cannot identify the establishment or prove a court role. Manual readers alone establish no recurring coverage. |

### Ingestion and serving

For runs started on 25 December UTC through inspection, group `cvm_ingest_log`
by entity and document type within each status. Across 18 entities, 198 pairs
recorded success and 175 of those reported positive upserts. There were 24
skipped pairs and 14 with errors, all errors in court collection. That family
also had 98 successful pairs, 79 with writes. Retries can put a pair in more
than one status. These are neither unique sites nor final unresolved failures.

The [registry on main](https://github.com/PedroDnT/SILO-BZ/blob/2456859960d4f776b92715e2a57b7777216e723c/supabase/functions/silo-api/registry.ts)
has 92 distinct endpoint names. All resolve by name in the live SQL schema
(82 functions and 10 relations). All ten relations returned data in SQL existence checks. The active gateway v32 registry contains 89.
**`bank_financials`, `company_governance` and `insider_trades` exist in SQL
but are missing from that gateway registry.** Track them as SQL-only on this
path. MCP v2 build 29 bundles the same registry. The three identifiers were also absent from the legacy MCP build 44 source. Registration alone cannot verify HTTP responses, grants, client parity
or historical cutoffs.

### Dataset dates

The research keys in live `api.catalog()` v102 and the dataset names in
[`api.coverage()`](../../src/store/analytical/19_api_contract.sql) match exactly
(39 each). Read each row alongside its §5 inputs. Six have no completeness
date and five have a newest period later than the completeness date.
A period label can extend past the observation date. Never substitute it
or a landing date for the first point at which a value was knowable.

| Dataset | Newest period | Complete through | Landed (date) |
| --- | --- | --- | --- |
| `anbima_classes` | 2026-11-01 | 2026-11-01 | 2026-12-25 |
| `bank_financials` | 2026-09-30 | 2026-09-30 | 2026-12-25 |
| `company_events` | 2026-12-18 | Unknown | 2026-12-25 |
| `company_governance` | 2026-12-31 | Unknown | 2026-12-25 |
| `credit_market_history` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `derivatives` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `di_futures` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `dollar_futures` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `fidc_aging` | 2026-11-30 | 2026-11-30 | 2026-12-25 |
| `fidc_cedentes` | 2026-11-30 | 2026-11-30 | 2026-12-25 |
| `fidc_sacados` | 2026-11-30 | 2026-11-30 | 2026-12-25 |
| `fidc_scr` | 2026-11-30 | 2026-11-30 | 2026-12-25 |
| `fidc_sectors` | 2026-11-30 | 2026-11-30 | 2026-12-25 |
| `fidc_tranches` | 2026-11-30 | 2026-11-30 | 2026-12-25 |
| `fii_property_history` | 2026-09-30 | Unknown | 2026-12-25 |
| `financials` | 2026-09-30 | Unknown | 2026-12-25 |
| `fnet_documents` | 2026-12-24 | 2026-12-23 | 2026-12-25 |
| `focus_expectations` | 2026-12-18 | Unknown | 2026-12-25 |
| `fund_nav` | 2026-12-31 | 2026-11-30 | 2026-12-25 |
| `funds` | 2026-12-31 | 2026-11-30 | 2026-12-25 |
| `funds_fi` | 2026-12-01 | 2026-11-01 | 2026-12-25 |
| `funds_fiagro` | 2026-11-01 | 2026-11-01 | 2026-12-25 |
| `funds_fidc` | 2026-11-30 | 2026-11-30 | 2026-12-25 |
| `funds_fii` | 2026-11-01 | 2026-11-01 | 2026-12-25 |
| `funds_fip` | 2026-12-31 | 2025-12-31 | 2026-12-25 |
| `index_history` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `inflation` | 2026-11-01 | 2026-11-01 | 2026-12-25 |
| `inflation_items` | 2026-11-01 | 2026-11-01 | 2026-12-25 |
| `insider_trades` | 2026-11-01 | Unknown | 2026-12-25 |
| `investor_flow` | 2026-12-21 | 2026-12-21 | 2026-12-24 |
| `lending_participants` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `lending_trades` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `macro_series` | 2026-12-25 | 2026-12-25 | 2026-12-25 |
| `ptax` | 2026-12-24 | 2026-12-24 | 2026-12-25 |
| `quotes` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `reference_curves` | 2026-12-23 | 2026-12-23 | 2026-12-25 |
| `short_interest` | 2026-12-22 | 2026-12-22 | 2026-12-25 |
| `short_interest_by_sector` | 2026-12-22 | 2026-12-22 | 2026-12-25 |
| `trade_consolidated_history` | 2026-12-23 | 2026-12-23 | 2026-12-25 |

---

## Keeping this honest

If you add a dataset, add a row to §1. If you decide against one, add a row to
§2 with the reason. If you ingest something the API does not expose, it belongs
in §3 until it does — a table that appears in none of the three sections is the
thing this document exists to prevent.
When a service changes, update §5 with the checked revision, reader, target and coverage key or explicit gap. Link unresolved evidence to [§11](DATABASE_MAINTENANCE.md#service-map-gaps-checked-2026-12-25).

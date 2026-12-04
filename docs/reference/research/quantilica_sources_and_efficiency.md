# Quantilica: Source Coverage & Ingestion Efficiency Comparison

Research note comparing [Quantilica](https://docs.quantilica.com/quickstart/#outras-fontes)
(MIT-licensed Python ecosystem for Brazilian public data, inspected 2026-11-30 against
`docs.quantilica.com`) with SILO-BZ's current warehouse (`docs/reference/DATA_INVENTORY.md`)
and ingestion stack (`src/fetchers/`, `src/parsers/`, `src/pipeline/`, `src/store/`).

Primary sources read directly:
- Quickstart & "Outras fontes": <https://docs.quantilica.com/quickstart/>
- Catalog of all sources: <https://docs.quantilica.com/fontes/>
- Core architecture: <https://docs.quantilica.com/fundacoes/quantilica-core/>
- Collector docs:
  - <https://docs.quantilica.com/fontes/mercado-capitais/cvm-fetcher/>
  - <https://docs.quantilica.com/fontes/mercado-capitais/b3-fetcher/>
  - <https://docs.quantilica.com/fontes/bcb/bcb-microdados-fetcher/>
  - <https://docs.quantilica.com/fontes/bcb/bcb-sgs-sql/>
  - <https://docs.quantilica.com/fontes/tesouro/rtn-fetcher/>
  - <https://docs.quantilica.com/fontes/tesouro/pgfn-fetcher/>
  - <https://docs.quantilica.com/fontes/tesouro/tesouro-direto-fetcher/>
  - <https://docs.quantilica.com/fontes/empresas/rfb-cnpj-fetcher/>
  - <https://docs.quantilica.com/fontes/ipea/ipeadata-fetcher/>

---

## 1. Sources Quantilica covers that SILO-BZ does not ingest

### Tier 1 — High relevance to SILO-BZ (credit, rates, funds, equities, governance)

| Source (Quantilica collector) | Upstream & shape | Why it matters for SILO-BZ | Cost / caveat |
| --- | --- | --- | --- |
| **BCB Microdados** (`bcb-microdados-fetcher`) | `www.bcb.gov.br` & `olinda.bcb.gov.br`: **COSIF** (8 bank/conglomerate/cooperative/liquidation segments), **SCR.data** (`scrdata_AAAA.zip`, 2012+), **SCR por sub-região** (Olinda, 2006+), **ESTBAN**, **Pix por município** (2020-11+) | Fills the biggest structural gap in Brazilian financial data: bank/financial-institution balance sheets (COSIF) and system-wide credit/delinquency (SCR.data) to benchmark `cvm_fidc_scr` and corporate credit risk. | ESTBAN/COSIF rely on an internal BCB JSON listing (not a documented public API); SCR.data uses per-year `HEAD` discovery. |
| **Tesouro Nacional — RTN** (`rtn-fetcher`) | Tesouro APEX API Excel workbook (24 tabs: monthly nominal & IPCA-deflated revenues/expenditures, annual % GDP, quarterly budget) | Full hierarchical federal fiscal accounting tree — much richer than the few fiscal SGS series currently in `bacen_sgs` for rates/macro research (DI1, breakevens). | Complex dynamic Excel headers/merged cells; `rtn-fetcher` already solves dynamic header scanning and parent-child account hierarchy reconstruction. |
| **PGFN — Dívida Ativa da União** (`pgfn-fetcher`) | `dadosabertos.pgfn.gov.br`: quarterly ZIPs since 2020 (`sida`, `previdenciario`, `fgts`), keyed by `CPF_CNPJ` / `cnpj_basico` | Direct distress/credit-risk signal joinable by CNPJ to `cia_company`, `cvm_fidc_cedente`, `cvm_fidc_sacado`, `cvm_fi_cda_debentures.cpf_cnpj_emissor`, and RJ court filings. | Large quarterly ZIPs (`cp1252`, variable filenames); must stream ZIP members rather than load whole CSVs into RAM. |
| **CVM — Participant Registries & Governance** (`cvm-fetcher`) | `dados.cvm.gov.br`: `adm-cart-cad` (asset managers), `auditor-cad`, `agente-fiduc-cad` (fiduciary agents), `intermed-cad`, `consultor-cad`, `agente-auton-cad`, **`cia-cgvn`** (corporate governance report), `fi-entrega` | Low-effort additions on an existing fetcher (`CVMFetcher`). Fiduciary agents, auditors, and asset managers enrich fund/debenture/CRI/CRA governance; `cia-cgvn` adds listed-company governance. | Tiny files; fits SILO's existing `DatasetConfig` + `FIELD_MAP` pattern with minimal code. |
| **Tesouro Direto — Flows & Stock** (`tesouro-direto-fetcher`) | Tesouro Transparente CKAN: `estoque`, `vendas`, `resgates` (incl. buybacks), `operacoes`, `investidores` | SILO currently ingests only `taxas-dos-titulos-ofertados-pelo-tesouro-direto` (`tesouro_direto_daily`). Adding stock/sales/redemptions tracks retail sovereign demand and duration shifts. | Same CKAN host already wired in `tesouro_direto_fetcher.py`. |
| **B3 — Extra Index Portfolios** (`b3-fetcher`) | `sistemaswebb3-listados.b3.com.br` (`GetPortfolioDay`): adds **`IFIX`**, **`IDIV`**, `IFIL` alongside `IBOV`, `IBXX`, `SMLL` | SILO already ingests `IBOV`, `IBRA`, `SMLL`, `IBXX` in `b3_index_portfolio`. Adding `IFIX` and `IDIV` composition is near-zero effort and unlocks FII and dividend-index attribution. | Same ratchet caveat as `b3_index_portfolio` (current composition only, no historical archive). |
| **Receita Federal — CNPJ Base** (`rfb-cnpj-fetcher`) | `arquivos.receitafederal.gov.br`: 37 monthly ZIPs (`empresas`, `estabelecimentos`, `socios`/QSA, `simples`, `cnaes`, `municipios`, etc.) | Resolves private issuers (debentures, CRI/CRA, FIDC cedentes/sacados), corporate ownership groups (QSA), and CNAE sector taxonomy. | **Heavy**: ~7.8 GB zipped / ~28.7 GB unzipped. Do not load full base into Supabase; either filter to CNPJs referenced in SILO or store externally as Parquet. |

### Tier 2 — Macro / Sector context (only if a product or research model asks)

- **MDIC / Comex Stat** (`comex-fetcher`): trade balance by NCM/country (terms-of-trade, FX, exporter fundamentals).
- **MTE / PDET** (`pdet-fetcher`): CAGED & RAIS formal labor market (macro / Copom driver).
- **ONS** (`ons-fetcher`) & **ANP** (`anp-fetcher`): electricity generation/reservoirs/PLD and oil/gas production/prices (sector fundamentals for utilities & energy equities).
- **Ipeadata** (`ipeadata-fetcher`): ~4,000 OData series (mostly secondary aggregator; prefer primary sources per `docs/architecture/DECISIONS.md`, except for Ipea-original series).
- **B3 `derivativos_agro`** (`b3-fetcher`): open interest on agricultural derivatives (5-business-day ratchet window).

### Out of scope for SILO-BZ

DATASUS / SIGTAP (`datasus-fetcher`, `sigtap-fetcher`), INMET (`inmet-fetcher`), INEP / CAPES (`inep-fetcher`, `capes-fetcher`), ANAC (`anac-fetcher`), ANTT / Infosiga-SP (`antt-fetcher`, `infosiga-fetcher`), TSE (`tse-fetcher`), Transparência SP (`transparencia-sp-fetcher`), Loterias Caixa (`loterias-fetcher`).

---

## 2. Where SILO-BZ is already ahead of Quantilica

For capital markets, SILO-BZ already ingests several high-value datasets that Quantilica does **not** cover:
- **B3 Price Report (`BVBG.086.01`) & `TaxaSwap.txt`**: DI1/DOL/WDO futures settlements and `PRE`/`DOC`/`DPL` reference curves.
- **B3 BDI**: securities lending open positions, rates, and trade tape; investor participation flows; consolidated fixed-income ETF trades (`b3_trade_consolidated`); corporate events; 9 historical index levels (`b3_index_level`).
- **Fundos.NET (`fnet_*`)**: full document register, body hashes, and FIDC restatement leaf-level XML diffs.
- **ANBIMA & B3 credit**: debenture/CRI/CRA terms, agendas, indicative rates, and OTC debenture trades.
- **Global market series (`mkt_series`)**: US Treasury par curve, EIA Brent, OFR FSI.

---

## 3. Ingestion efficiency patterns worth borrowing from Quantilica

Quantilica is Parquet-lake-first (does not target Supabase Postgres directly, except via `quantilica-sql`), so replacing SILO's fetchers wholesale is not warranted. However, five concrete techniques from Quantilica can make SILO's ingestion faster, leaner, and more reliable:

1. **Postgres `COPY FROM STDIN` → Temp Staging Table (from `bcb-sgs-sql`)**
   - *Current SILO*: `src/store/pg_client.py:upsert_rows` uses chunked `psycopg2.extras.execute_values` (500–5,000 rows/chunk).
   - *Quantilica pattern*: Stream rows into a `TEMP` staging table with `COPY ... FROM STDIN`, then run a single set-based `INSERT ... SELECT ... ON CONFLICT DO UPDATE WHERE ... IS DISTINCT FROM`.
   - *Payoff*: Lower Python CPU/RAM and much faster bulk loads on large tables (`cvm_fi_diario`, `b3_cotahist`, `b3_lending_trade`, `cia_account`, `cvm_fi_cda_*`).

2. **F2 Freshness Policy: `HEAD` with `Range: bytes=0-0` fallback (from `quantilica-core`, `bcb-microdados-fetcher`, `pgfn-fetcher`)**
   - *Current SILO*: `cvm_source_validator` sends `If-None-Match` / `If-Modified-Since` on `GET` for a subset of CVM datasets; other fetchers re-download or skip by date window.
   - *Quantilica pattern*: Probe `HEAD` for `ETag`/`Last-Modified`/`Content-Length`, falling back to `GET` with `Range: bytes=0-0` when Brazilian gov servers return `403`/`405` or omit headers on `HEAD`.
   - *Payoff*: Cheap pre-flight freshness checks before downloading large ZIPs across all sources (not just CVM).

3. **In-table Soft-Versioning for Revised Macro Series (from `bcb-sgs-sql`)**
   - *Current SILO*: `bacen_sgs` overwrites revised historical values on `ON CONFLICT DO UPDATE` (losing point-in-time vintages; noted as a known caveat in `docs/reference/research/dustin_br_data_sources.md` §1 & §8).
   - *Quantilica pattern*: Keep `(ativo BOOLEAN, loaded_at TIMESTAMPTZ)` with a partial unique index `WHERE ativo = TRUE` (`NULLS NOT DISTINCT`) and change detection (`IS DISTINCT FROM`). Identical reloads are zero-churn no-ops; revised values deactivate the prior row and insert a new active row.
   - *Payoff*: True point-in-time macro history in Postgres without a separate audit table.

4. **Streaming ZIP Member Parsing + Strict Encoding (`quantilica_c1`) (from `pgfn-fetcher`, `bcb-microdados-fetcher`)**
   - *Current SILO*: Several fetchers read full decompressed CSVs into memory as `bytes`/`str` before parsing.
   - *Quantilica pattern*: Stream ZIP members line-by-line with `composite_file_key` (`zip__member`) tracking and strict decoding (never `errors="replace"` / silent `U+FFFD`; preserve the 5 undefined `cp1252` bytes via C1 mapping when needed).
   - *Payoff*: Avoids OOM spikes on GitHub Actions runners for multi-GB archives (PGFN, RFB, large CVM/B3 yearly ZIPs) and catches encoding corruption instead of silently inserting replacement characters.

5. **Per-Host `HostPolicy` & Unified Core (`quantilica-core`, `ipeadata-fetcher`)**
   - *Current SILO*: Retry/backoff lives in `src/fetchers/http.py`, but some pipelines (`anbima_pipeline.py`) bypass it and per-host concurrency/spacing is ad hoc.
   - *Quantilica pattern*: One domain-neutral `quantilica-core` owns HTTP/FTP retry, atomic disk writes, SHA-256 sidecar manifests, freshness probes, and `HostPolicy` (`max_concurrency`, min request interval, timeout).
   - *Payoff*: Aligns directly with deepening `src/fetchers/http.py` and `src/pipeline/ingest_log.py` so every fetcher gets uniform politeness, retries, and provenance.

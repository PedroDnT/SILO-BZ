# Wedge A Specification: FIDC Delinquency, Subordination & Restatement Monitor

**Version:** 1.0.0  
**Last Updated:** 2026-12-10 23:40 UTC-3 (`2026-12-11T02:40:00Z`)  
**Status:** Vertical Slice Implemented (`wedges/fidc_monitor/`)  
**Audit Basis:** `docs/audit/DATA_READINESS_AUDIT.md` (Readiness: 86/100 overall; **~92% live readiness** for Wedge A vs. ~65% for Wedge B)

---

## 1. Target Buyer & Pain Point

### Primary Buyers
1. **Brazilian Private-Credit Asset Managers (Gestoras de Crédito Privado / Multi-FIDC Allocators):** Credit committees monitoring 50–300+ FIDC senior and mezzanine tranches across multiple originators and fiduciary administrators.
2. **Fiduciary Administrators & Custodians (Administradores Fiduciários / Custodiantes):** Middle-office surveillance teams tracking monthly subordination cushions, delinquency migration, and post-filing restatements.
3. **Institutional Credit-Risk & Compliance Desks (Family Offices, Pension Allocators, Multi-Family Offices):** Analysts performing monthly post-filing credit reviews on structured receivables funds.

### Concrete Buy-Side Question Answered
> *"Across our monitored FIDCs, which vehicles experienced a delinquency spike, subordination cushion erosion, elevated debtor concentration, valuation-smoothing pattern, or regulatory restatement in the latest filing cycle — with exact CNPJ, `competencia`, and document-ID provenance?"*

---

## 2. Workflow Replaced

| Current Manual Workflow | Replaced by Wedge A (`wedges/fidc_monitor/`) |
|---|---|
| Analysts download monthly regulatory ZIP archives, unpack 10+ CSV tabs, and reconcile `CNPJ_FUNDO` vs. `CNPJ_FUNDO_CLASSE` in spreadsheets. | Single versioned SQL view (`api.v_fidc_credit_monitor`) and typed Pydantic v2 adapter (`wedges/fidc_monitor/api.py`) over SILO-BZ's live read-only `api.*` RPCs. |
| Subordination ratios (`cota subordinada / PL total`) are recomputed by hand from tranche tables with inconsistent handling of missing cells. | Automated tranche classification (`senior`, `mezanino`, `subordinada`) preserving `NULL` whenever upstream fields are absent (zero imputation). |
| Debtor concentration (Top-1, Top-5, HHI) and quota-return smoothing checks are run ad-hoc or omitted. | Deterministic Python detectors ported from `PedroDnT/fund-screens` emit standardized `review_lead` records with evidence, caveats, and analyst next steps. |
| Restatements (`reapresentações`) silently overwrite prior monthly CSVs; analysts manually hunt for revised filings by fund name. | Exact CNPJ-linked FNET version lineage (`fnet_id`, `previous_fnet_id`, `modalidade` `RE`/`RC`, `lag_days`, `n_fields_changed`) with narrow-window protection against timeouts. |

---

## 3. Reused `PedroDnT/fund-screens` Components (Explicit Attribution)

All ported logic lives in `wedges/fidc_monitor/detectors.py` (pure Python, zero external dataframe runtime requirement, 100% deterministic):

| Source in `PedroDnT/fund-screens` (`master`) | Ported Target in `wedges/fidc_monitor/detectors.py` | Adaptation Notes for FIDC Credit Monitoring |
|---|---|---|
| `src/analyzers/valuation_smoothing.py::ValuationSmoothingAnalyzer` | `ValuationSmoothingAnalyzer` (`detect_autocorrelation`, `detect_stale_pricing`, `detect_low_volatility_ratio`, `detect_distribution_anomaly`) | Adapted for monthly FIDC tranche quota series (`min_return_observations=12`, `stale_periods_threshold=3`), breaking return chains on `NULL` so missing months are never bridged. |
| `src/analyzers/concentration.py::ConcentrationAnalyzer` & `_is_fund_cota` | `ConcentrationAnalyzer` (`calculate_herfindahl_index`, `analyze_exposures`) & `_is_fund_cota` | Computes HHI, Top-1, Top-5, and Top-10 over anonymized debtor ranks (`cvm_fidc_sacado`, tab VIII); returns `None` (never `0.0`) when no positive exposures exist. |
| `src/analyzers/fraud_schemes.py::FraudSchemeDetector.detect_circular_flow` | `ReciprocalExposureAnalyzer.detect_reciprocal_links` | Retains exact reciprocal-edge requirement (`A -> B` and `B -> A` under the same administrator with `A != B`), strictly reframed as a structural `review_lead` (`reciprocal_fund_link`). |
| `src/explain/signal_registry.py::SignalDefinition` & `SIGNAL_REGISTRY` | `SignalDefinition`, `SIGNAL_REGISTRY`, `ReviewLeadRecord` | Expanded with FIDC-native leads (`subordination_cushion_erosion`, `delinquency_spike`, `restatement_material_change`); every record enforces `framing="review_lead"` and `REVIEW_LEAD_DISCLAIMER`. |
| `config/constants.py` | `AUTOCORRELATION_THRESHOLD` (`0.3`), `VOLATILITY_RATIO_MIN` (`0.3`), `CONCENTRATION_LIMIT_SINGLE_ISSUER` (`0.20`), `HHI_HIGH` (`0.25`), `HHI_CRITICAL` (`0.40`) | Preserved verbatim as default thresholds. |

---

## 4. Live Coverage vs. Known Gaps (Audit Reference: `docs/audit/DATA_READINESS_AUDIT.md`)

### Live Readiness (~92% — Ready for Immediate Pilot)
- **All 7 FIDC Datasets Fresh:** `funds_fidc`, `fidc_aging`, `fidc_cedentes`, `fidc_sacados`, `fidc_scr`, `fidc_sectors`, `fidc_tranches` are live through `2026-11-30` (`complete_through: 2026-10-31`, last landed `2026-12-10 03:17 UTC-3` / `06:17Z`).
- **FNET Register & Diffs Fresh:** `fnet_documents` is live through `2026-12-10` (`complete_through: 2026-12-09`, last landed `2026-12-10 03:47 UTC-3` / `06:47Z`).
- **Live RPCs & MCP Surface:** `api.screen_delinquency_drivers`, `api.screen_evergreen_aging`, `api.fidc_tranches`, `api.fidc_aging`, `api.fidc_sacados`, `api.fidc_cedentes`, `api.fund_restatements`, and `api.fund_restatement_diff` are live in PostgREST (`api.catalog()` v97) and `silo-mcp` (100 tools).

### Known Gaps & Wedge A Mitigations
1. **In-Place Overwrite on Monthly FIDC Landing Tables:** Monthly FIDC CSVs carry no version column, so re-ingested restatements overwrite `cvm_fidc_*` in place.
   - *Mitigation:* Wedge A pairs `cvm_fidc_*` (latest-as-revised) with `fnet_document` / `fnet_document_pair` / `fnet_document_diff` (exact version lineage and XML field diffs).
2. **`ID_SUBCLASSE` Multi-Subclass Drift Risk (P1 tracked by `@pipeline-fix`):** Monthly FIDC CSVs through 2026-07 shipped no `ID_SUBCLASSE` column; if added in future filings, `(cnpj, period)` keys would need a drift guard.
   - *Mitigation:* Tracked in `@pipeline-fix`; Wedge A's SQL view and adapter read `cvm_fidc_tranche` by `(cnpj, period, classe_serie)` without assuming synthetic keys.
3. **`api.fund_restatements` 30-Day Unfiltered Timeout (`57014`):** Unfiltered 30-day calls exceed PostgREST's anonymous statement timeout.
   - *Mitigation:* `MonitorQuery.restatement_window_days` enforces `<= 7` days for market-wide queries and always passes `p_cnpj` for fund-level queries.
4. **FNET Fortnightly Fund-Link Lag:** Newly delivered FNET filings appear in `fnet_document` immediately, while `cnpjFundo` links populate on the fortnightly sweep.
   - *Mitigation:* Never join on `fund_name`; unlinked rows stay `cnpj = NULL` and are surfaced transparently.

---

## 5. Governance, Integrity & Compliance Contract

- **Review Leads Only:** Every output object carries `framing: "review_lead"` and an explicit disclaimer stating it is a statistical/structural lead for analyst verification, never an allegation of fraud or misconduct.
- **No Fabrication / NULL Preservation:** Missing upstream values remain `NULL` / `None`. No zero-filling, no forward-filling across missing months, no name-based entity matching.
- **1,000-Row Hard Cap (`22023`):** `assert_row_cap()` refuses any RPC payload exceeding 1,000 rows with `RowCapExceededError` (`sqlstate="22023"`) — never silently truncates.
- **Credential Hygiene:** `safe_tool_error()` strips keys (`sb_publishable_*`, `sb_secret_*`, `sk-*`), Bearer tokens, Postgres URIs, and URLs before returning or logging any error.
- **Privilege Hygiene:** `wedges/fidc_monitor/sql/v_fidc_credit_monitor.sql` grants `SELECT` only on `api.v_fidc_credit_monitor` and never grants `anon` access to `public.*` landing tables.
- **UTC-3 Reporting:** All timestamps shown in reports and CLI output use UTC-3 (Brasília), with UTC in parentheses when matching a UTC source.

---

## 6. 7-Day Pilot Validation Checklist

| Day | Milestone | Concrete Verification / Acceptance Criteria |
|---|---|---|
| **Day 1** | **Portfolio Onboarding (20–50 Pilot FIDCs)** | Collect pilot buyer's 14-digit FIDC CNPJs; validate 100% presence in `api.fidc_tranches` and `api.fidc_sacados` with zero name-matching fallbacks. |
| **Day 2** | **Baseline Calibration** | Run `python -m wedges.fidc_monitor.run_demo` across pilot CNPJs; review default thresholds (`subordination < 15%`, `delinquency >= 10%`, `HHI >= 0.25`, `autocorr > 0.3`) and document mandate exceptions (e.g., FIDC-NP or mono-cedente funds). |
| **Day 3** | **Tranche Label Audit** | Verify `SubordinationCushionMonitor.classify_tranche()` against every pilot fund's `classe_serie` labels as filed; confirm zero misclassified senior/mezzanine/subordinate series. |
| **Day 4** | **FNET Restatement Drill-Down** | Inspect at least 3 historical `RE`/`RC` restatements via `api.fund_restatements` + `api.fund_restatement_diff`; confirm analysts can trace every changed XML field back to `fnet_id` and `previous_fnet_id`. |
| **Day 5** | **Compliance & Legal Sign-Off** | Review `SAMPLE_OUTPUT.md` and `ReviewLeadModel` JSON with buyer's compliance officer; confirm review-lead framing, caveats, and absence of allegation language meet internal governance standards. |
| **Day 6** | **Alerting & MCP Integration Check** | Wire `silo_mcp_tool_definition()` or scheduled read-only CLI run into the buyer's monthly review workflow; verify `22023` refusal and `safe_tool_error` behavior under fault injection. |
| **Day 7** | **Pilot Sign-Off & Go/No-Go** | Compare time-to-triage against manual spreadsheet baseline (target: >= 70% reduction in monthly review prep time) and capture threshold/view refinements for v1.1. |

# Wedge A: FIDC Delinquency, Subordination & Restatement Monitor — Sample Output

**Executed:** `2026-12-10 23:49:14 UTC-3` (`2026-12-11T02:49:14Z`)  
**Mode:** `live_readonly`  
**Row Cap Enforced:** `1000` rows (SQLSTATE `22023` refusal, never silent truncation)  
**Command:** `.venv/bin/python -m wedges.fidc_monitor.run_demo --max-funds 5 --restatement-days 3`  

> **Compliance Framing:** Review lead only — deterministic statistical/structural signal for analyst verification; not a verdict, rating, or allegation of misconduct.

## Evaluated Funds Summary

| CNPJ | Latest Period | NAV (BRL) | Delinquency % | Delta (pp) | Subordination % | Sacado HHI | Top-1 % | Restatements | Review Leads |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `32321307000180` | `2026-10-31` | 2,796,465,426.46 | 79.10% | 79.10 pp | 100.00% | 0.6805 | 81.47% | 0 | 4 |
| `53300525000109` | `2026-10-31` | 1,221,506,987.45 | 90.43% | 86.18 pp | 100.00% | 0.3635 | 56.66% | 1 | 4 |
| `61157943000117` | `2026-10-31` | 371,729,567.50 | 118.48% | 118.48 pp | 46.13% | NULL | NULL | 10 | 2 |
| `52714676000140` | `2026-10-31` | 836,853.44 | 50,052.51% | 50,052.51 pp | 0.00% | 1.0000 | 100.00% | 0 | 5 |
| `54114034000136` | `2026-11-30` | 147,501,531.31 | 171.16% | 171.16 pp | NULL | 0.2135 | 43.36% | 0 | 3 |

## Review Leads Detail

### `32321307000180` — CITY - 02 FUNDO DE INVESTIMENTO EM DIREITOS CREDITÓRIOS NÃO-PADRONIZADOS RESPONSABILIDADE ILIMITADA

- **[HIGH] `stale_pricing`** (`framing=review_lead`, period=`2026-10-31`): Consecutive flat quota periods (review lead)
  - *Evidence:* `{"observations": 12, "stale_periods": 11, "threshold": 3}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/valuation_smoothing.py, src/explain/signal_registry.py)
  - *Caveat:* Subordinate or closed tranches may legitimately carry unchanged unit values between valuation dates.
- **[CRITICAL] `delinquency_spike`** (`framing=review_lead`, period=`2026-10-31`): Elevated or rising FIDC delinquency ratio (review lead)
  - *Evidence:* `{"delinquency_pct": 79.1, "delta_pp": 79.1, "floor_pct": 10.0, "overdue_90d_plus_share_pct": null, "prior_delinquency_pct": 0.0}`
  - *Attribution:* Wedge A FIDC Credit Monitor over SILO-BZ cvm_fidc_aging / cvm_fidc_mensal
  - *Caveat:* Distressed/NPL FIDCs (FIDC-NP) structurally hold high overdue balances by mandate.
- **[CRITICAL] `concentration_hhi`** (`framing=review_lead`, period=`2026-10-31`): Elevated debtor/originator concentration (HHI review lead)
  - *Evidence:* `{"hhi": 0.6805, "num_positions": 4, "threshold": 0.25, "top1_pct": 81.47, "top5_pct": 100.0}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)
  - *Caveat:* Single-originator (FIDC mono-cedente) or captive-supply-chain structures are common and explicitly disclosed.
- **[HIGH] `concentration_top1`** (`framing=review_lead`, period=`2026-10-31`): Single-counterparty exposure above review threshold (review lead)
  - *Evidence:* `{"hhi": 0.6805, "is_feeder_fund": false, "num_positions": 4, "threshold_pct": 20.0, "top1_pct": 81.47}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)
  - *Caveat:* Qualified/professional FIDCs may legally hold concentrated positions when disclosed in the regulamento.

### `53300525000109` — IBCB-AF01 FUNDO DE INVESTIMENTO EM DIREITOS CREDITÓRIOS

- **[CRITICAL] `delinquency_spike`** (`framing=review_lead`, period=`2026-10-31`): Elevated or rising FIDC delinquency ratio (review lead)
  - *Evidence:* `{"delinquency_pct": 90.43, "delta_pp": 86.18, "floor_pct": 10.0, "overdue_90d_plus_share_pct": null, "prior_delinquency_pct": 4.25}`
  - *Attribution:* Wedge A FIDC Credit Monitor over SILO-BZ cvm_fidc_aging / cvm_fidc_mensal
  - *Caveat:* Distressed/NPL FIDCs (FIDC-NP) structurally hold high overdue balances by mandate.
- **[HIGH] `concentration_hhi`** (`framing=review_lead`, period=`2026-10-31`): Elevated debtor/originator concentration (HHI review lead)
  - *Evidence:* `{"hhi": 0.3635, "num_positions": 19, "threshold": 0.25, "top1_pct": 56.66, "top5_pct": 91.95}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)
  - *Caveat:* Single-originator (FIDC mono-cedente) or captive-supply-chain structures are common and explicitly disclosed.
- **[HIGH] `concentration_top1`** (`framing=review_lead`, period=`2026-10-31`): Single-counterparty exposure above review threshold (review lead)
  - *Evidence:* `{"hhi": 0.3635, "is_feeder_fund": false, "num_positions": 19, "threshold_pct": 20.0, "top1_pct": 56.66}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)
  - *Caveat:* Qualified/professional FIDCs may legally hold concentrated positions when disclosed in the regulamento.
- **[MEDIUM] `restatement_material_change`** (`framing=review_lead`, period=`2026-03-01`): FNET restatement filing detected (review lead)
  - *Evidence:* `{"fnet_id": 1166127, "lag_days": 7, "modalidade": "RE", "n_fields_changed": 25, "previous_fnet_id": 1159254, "versao": 2}`
  - *Attribution:* Wedge A FIDC Credit Monitor over SILO-BZ fnet_document / fnet_document_diff
  - *Caveat:* Most RE filings correct minor formatting or administrative fields; always inspect the diff before escalating.

### `61157943000117` — JEITTO FUNDO DE INVESTIMENTO EM DIREITOS CREDITÓRIOS  GUARDIAN RESPONSABILIDADE LIMITADA

- **[CRITICAL] `delinquency_spike`** (`framing=review_lead`, period=`2026-10-31`): Elevated or rising FIDC delinquency ratio (review lead)
  - *Evidence:* `{"delinquency_pct": 118.48, "delta_pp": 118.48, "floor_pct": 10.0, "overdue_90d_plus_share_pct": null, "prior_delinquency_pct": 0.0}`
  - *Attribution:* Wedge A FIDC Credit Monitor over SILO-BZ cvm_fidc_aging / cvm_fidc_mensal
  - *Caveat:* Distressed/NPL FIDCs (FIDC-NP) structurally hold high overdue balances by mandate.
- **[MEDIUM] `restatement_material_change`** (`framing=review_lead`, period=`2026-06-01`): FNET restatement filing detected (review lead)
  - *Evidence:* `{"fnet_id": 1294603, "lag_days": 0, "modalidade": "RE", "n_fields_changed": null, "previous_fnet_id": 1294573, "versao": 2}`
  - *Attribution:* Wedge A FIDC Credit Monitor over SILO-BZ fnet_document / fnet_document_diff
  - *Caveat:* Most RE filings correct minor formatting or administrative fields; always inspect the diff before escalating.

### `52714676000140` — PROUST FUNDO DE INVESTIMENTO EM DIREITOS CREDITÓRIOS - RESPONSABILIDADE LIMITADA

- **[CRITICAL] `subordination_cushion_erosion`** (`framing=review_lead`, period=`2026-10-31`): Subordination cushion below floor or eroding (review lead)
  - *Evidence:* `{"delta_pp": -100.0, "erosion_threshold_pp": 3.0, "floor_pct": 15.0, "prior_subordination_ratio_pct": 100.0, "subordination_ratio_pct": 0.0}`
  - *Attribution:* Wedge A FIDC Credit Monitor over SILO-BZ cvm_fidc_tranche
  - *Caveat:* Tranche labels are parsed as filed in CVM tab X; non-standard naming can affect automated classification.
- **[MEDIUM] `stale_pricing`** (`framing=review_lead`, period=`2026-10-31`): Consecutive flat quota periods (review lead)
  - *Evidence:* `{"observations": 11, "stale_periods": 9, "threshold": 3}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/valuation_smoothing.py, src/explain/signal_registry.py)
  - *Caveat:* Subordinate or closed tranches may legitimately carry unchanged unit values between valuation dates.
- **[CRITICAL] `delinquency_spike`** (`framing=review_lead`, period=`2026-10-31`): Elevated or rising FIDC delinquency ratio (review lead)
  - *Evidence:* `{"delinquency_pct": 50052.51, "delta_pp": 50052.51, "floor_pct": 10.0, "overdue_90d_plus_share_pct": null, "prior_delinquency_pct": 0.0}`
  - *Attribution:* Wedge A FIDC Credit Monitor over SILO-BZ cvm_fidc_aging / cvm_fidc_mensal
  - *Caveat:* Distressed/NPL FIDCs (FIDC-NP) structurally hold high overdue balances by mandate.
- **[CRITICAL] `concentration_hhi`** (`framing=review_lead`, period=`2026-10-31`): Elevated debtor/originator concentration (HHI review lead)
  - *Evidence:* `{"hhi": 1.0, "num_positions": 1, "threshold": 0.25, "top1_pct": 100.0, "top5_pct": 100.0}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)
  - *Caveat:* Single-originator (FIDC mono-cedente) or captive-supply-chain structures are common and explicitly disclosed.
- **[HIGH] `concentration_top1`** (`framing=review_lead`, period=`2026-10-31`): Single-counterparty exposure above review threshold (review lead)
  - *Evidence:* `{"hhi": 1.0, "is_feeder_fund": false, "num_positions": 1, "threshold_pct": 20.0, "top1_pct": 100.0}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)
  - *Caveat:* Qualified/professional FIDCs may legally hold concentrated positions when disclosed in the regulamento.

### `54114034000136` — BRAVANO FUNDO DE  INVESTIMENTO EM DIREITOS CREDITÓRIOS

- **[HIGH] `stale_pricing`** (`framing=review_lead`, period=`2026-11-30`): Consecutive flat quota periods (review lead)
  - *Evidence:* `{"observations": 13, "stale_periods": 10, "threshold": 3}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/valuation_smoothing.py, src/explain/signal_registry.py)
  - *Caveat:* Subordinate or closed tranches may legitimately carry unchanged unit values between valuation dates.
- **[CRITICAL] `delinquency_spike`** (`framing=review_lead`, period=`2026-11-30`): Elevated or rising FIDC delinquency ratio (review lead)
  - *Evidence:* `{"delinquency_pct": 171.16, "delta_pp": 171.16, "floor_pct": 10.0, "overdue_90d_plus_share_pct": null, "prior_delinquency_pct": 0.0}`
  - *Attribution:* Wedge A FIDC Credit Monitor over SILO-BZ cvm_fidc_aging / cvm_fidc_mensal
  - *Caveat:* Distressed/NPL FIDCs (FIDC-NP) structurally hold high overdue balances by mandate.
- **[MEDIUM] `concentration_top1`** (`framing=review_lead`, period=`2026-06-30`): Single-counterparty exposure above review threshold (review lead)
  - *Evidence:* `{"hhi": 0.2135, "is_feeder_fund": false, "num_positions": 25, "threshold_pct": 20.0, "top1_pct": 43.36}`
  - *Attribution:* Ported from PedroDnT/fund-screens (src/analyzers/concentration.py, src/explain/signal_registry.py)
  - *Caveat:* Qualified/professional FIDCs may legally hold concentrated positions when disclosed in the regulamento.

## Recent Market-Wide FIDC FNET Restatements (Narrow Window)

| FNET ID | Prev ID | CNPJ | Modalidade | Versao | Reference | Lag (days) | Fields Changed | Diff Status |
|---:|---:|---|---|---:|---|---:|---:|---|
| `1406293` | `NULL` | `NULL` | `RE` | 2 | `10/2026` | NULL | NULL | `unpairable_no_link` |
| `1406292` | `NULL` | `NULL` | `RE` | 2 | `09/2026` | NULL | NULL | `unpairable_no_link` |
| `1406290` | `NULL` | `NULL` | `RE` | 2 | `08/2026` | NULL | NULL | `unpairable_no_link` |
| `1406289` | `NULL` | `NULL` | `RE` | 2 | `07/2026` | NULL | NULL | `unpairable_no_link` |
| `1406287` | `NULL` | `NULL` | `RE` | 3 | `06/2026` | NULL | NULL | `unpairable_no_link` |
| `1406267` | `NULL` | `NULL` | `RE` | 3 | `11/2026` | NULL | NULL | `unpairable_no_link` |
| `1406131` | `NULL` | `NULL` | `RE` | 2 | `06/2026` | NULL | NULL | `unpairable_no_link` |
| `1406130` | `NULL` | `NULL` | `RE` | 2 | `11/2026` | NULL | NULL | `unpairable_no_link` |
| `1406116` | `NULL` | `NULL` | `RE` | 2 | `10/2026` | NULL | NULL | `unpairable_no_link` |
| `1406091` | `NULL` | `NULL` | `RE` | 2 | `09/2026` | NULL | NULL | `unpairable_no_link` |

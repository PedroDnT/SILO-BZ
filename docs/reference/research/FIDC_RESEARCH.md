# FIDC research data guide

The [Neuro experiments](https://github.com/PedroDnT/Neuro-Symbolic-World-Model-for-Brazilian-Market/blob/research/fidc-temporal-evidence/docs/FIDC_RESEARCH.md)
use SILO to identify public filings and their delivery times. The researchers
read monthly balances from the corresponding XML files and contractual terms
from the fund's own regulations. **SILO's subordination tracker reports an
observed ratio. Computing the distance to a contractual minimum also requires
the applicable clause.**

This guide describes the data available at [revision dd05c90](https://github.com/PedroDnT/SILO-BZ/tree/dd05c90e0b67c676ce03dd21bacc48312a6cbf92)
and the research extract checked on 27 December 2026. The counts below describe
one fixed cohort. The research adds no production fields, scores or alerts.

## Which data answer each question?

| Question | SILO records | Additional evidence needed |
| --- | --- | --- |
| How much exposure is past due? | The [aging map](../../../src/parsers/field_maps/fidc_aging.py) loads table VI into `cvm_fidc_aging` by CNPJ and period. | The combined measure needs tables V and VI. The [configured monthly imports](../../../src/fetchers/cvm_config.py) lack a matching table V aging series. The study read both blocks from each selected XML. The VI-only experiment has its own eligibility rules and outcomes. |
| How much protection is visible? | The [tracker](../../../src/store/analytical/46_api_fidc_subordination_tracker.sql) calculates tranche shares using implied tranche values. It returns `NULL` for `cushion_vs_min_bps`. | Match the clause's numerator and denominator to the same fund and share classes. Use reported net asset value (NAV) for limits expressed as a share of NAV. |
| Which version was public? | The [document register](../../../src/store/schema.sql#L1490-L1564) records a filing ID, delivery time, reference date and version. The filter table links that ID to the fund queried. | Verify the fund and period inside the original filing. A register entry alone cannot establish the clause, its effective date or a rating grade. |
| Which funds share an entity? | The [originator map](../../../src/parsers/field_maps/fidc_cedente.py) keys rows by fund, period, block and position. | Resolve corporate identifiers from the selected filing. Date manager and custodian links to the relevant regulation version and hash. A shared administrator can reflect common operating arrangements without implying common credit exposure. |

The versioned study retained 13,889 of 13,979 selected monthly reports. It
excluded 63 for identity mismatches and 27 for ambiguous share series. In the
slack experiment, 4,214 test observations had a peer through an administrator
and only 402 had a peer through a corporate originator. These channels can
overlap. The researchers excluded each fund from its own peer set.

## Check document coverage

The cohort contains **239 funds** with March 2021 NAV of at least R$10 million,
positive senior and subordinated balances, and total tranche values within 1%
of NAV. The following read-only query scopes the register to those funds.
Bind `$1` to the cohort's array of 14-digit CNPJs as text, preserving leading
zeros. The join uses the recorded search filter and avoids fund-name matching.

```sql
SELECT count(DISTINCT d.fnet_id) AS regulation_filings,
       count(DISTINCT f.filter_value) AS funds,
       count(DISTINCT b.fnet_id) AS matching_body_records
FROM public.fnet_document_filter AS f
JOIN public.fnet_document AS d USING (fnet_id)
LEFT JOIN public.fnet_document_body AS b USING (fnet_id)
WHERE f.filter_name = 'cnpjFundo'
  AND f.filter_value = ANY ($1::text[])
  AND d.categoria = 'Regulamento'
  AND d.delivered_at >= TIMESTAMP '2020-01-01'
  AND d.delivered_at <  TIMESTAMP '2026-05-01'
LIMIT 1;
```

The extract returned **1,624 regulation filings for 217 funds and zero
matching body records**. This result applies only to the selected filings.
A body record stores evidence such as a digest, byte count and parse status.
Its presence would still require checking the underlying text.

| Evidence stage | Count | Distinct funds |
| --- | ---: | ---: |
| Accepted readings, including the wider sensitivity sample | 534 versions | 112 |
| Fund CNPJ confirmed in text and numeric limit confirmed on the cited page | 488 versions | 109 |
| Strict versions applicable to at least one scored test month | 182 versions | 70 |
| Test observations with measurable contractual slack | 908 of 4,349 fund-months | 70 of 175 |

The researchers reconciled 497 prior readings against the filing register and
accepted 37 of 63 additional documents selected without using outcomes. Partial
coverage can change who competes for a review slot. Rebuilding the queue inside
the covered subset answers a different question from adding slack to the
full queue.

Of 821 training-period observations with measurable slack, 809 had enough
future observations to enter the labeled training set. In testing, all 908
covered observations compete for slots, including five with unknown outcomes.

## Reconstruct a decision without future information

1. **Freeze the filing for each reporting month `m`.** Select the latest
   delivery from the start of `m` through the end of `m+1`, breaking ties by
   version and filing ID. Keep that vintage for historical features. Later
   status changes and future revisions cannot change the observation.
   Delivery time approximates public availability. To reproduce what SILO
   itself held at the time, a separate ingestion history is needed.
2. **Apply the regulation in force.** Select the latest regulation delivered by
   the end of `m` before checking whether anyone read it. Delivery, reference
   and any identified effective date must precede `m`. Reject references more
   than 90 days before delivery. Suspend the rule after an unresolved amendment
   or when a relevant filing in `m+1` may apply retroactively or lacks a
   reference date. Leave the value missing if the selected version fails
   these checks. Never revive a superseded floor.
3. **Measure the signed margin.** For a minimum subordinated share `s`, use
   `subordinated / NAV − s`. For a minimum NAV-to-senior multiple `k`, use
   `1/k − senior / NAV`. For a maximum senior share `a`, use
   `a − senior / NAV`. Require both balances to be positive and reconcile
   tranches to NAV within 1%. Multiply by 100 for percentage points.
   A negative month-end estimate alone cannot establish a contractual breach.
4. **Build the queue before inspecting outcomes.** Score funds with at least
   R$10 million in receivables and delinquency observed in `m` and `m−3`.
   Each month, take the highest scores up to `ceil(0.10 × eligible funds)`,
   breaking ties by ascending CNPJ. Keep unknown outcomes in the competition
   for slots and exclude them from the Gini calculation.
5. **Measure subsequent deterioration.** Divide past-due receivables by
   past-due plus unmatured receivables across V and VI. An entirely missing
   balance or zero denominator leaves the ratio unknown. A rise of at least
   five percentage points versus `m` in any month from `m+2` to `m+7`
   counts as an event if at least three of those months are observed.

The January 2024 through March 2026 test produced **446 review slots**, 4,267
known outcomes and 998 event observations. Adjacent months can refer to the
same deterioration. The [companion results and methods](https://github.com/PedroDnT/Neuro-Symbolic-World-Model-for-Brazilian-Market/blob/research/fidc-temporal-evidence/docs/FIDC_RESEARCH.md)
separate this filing-based cohort from the broader historical benchmark and
the synthetic demonstration.

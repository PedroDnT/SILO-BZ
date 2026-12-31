# Coverage and data integrity after F1–F5

**28 December 2026 · Brasília · owner approved work on an isolated branch under [#1541](https://github.com/PedroDnT/SILO-BZ/issues/1541).** Freeze feature expansion. Continue incident response. The branch may be pushed for review. Deployment, replay, production changes and merging remain on hold.

| Order | Keep, fix or defer | Exit condition |
| --- | --- | --- |
| 0 · Keep operations first | #1532 and #1533 cover the failed scheduled cycle. #1544 closed #1543 on recovery routing. | Reconcile each slice, then verify green scheduled runs. |
| 1 · Fix filing chronology | #1541, ingestion and serving. Eliminate look-ahead and stale comparisons. | PostgreSQL, dashboard and clients agree. Review legacy impact before release. |
| 2 · Verify identity | #1541 with #1515, #1486 and #1510. Reconcile editions and native occurrences. | Every row has a disposition. Reordering preserves identities and counts. |
| 3 · Test existing readers | Transfer tests for demonstrated failure modes. | Preserve unresolved evidence. No new model, feed, graph, endpoint or scheduled job. |
| Defer expansion | #1513, #1523–#1526, #1527, automatic debtor attribution and new monitoring. | Separate owner decisions for each pilot and any production work. |

Use the [inventory](docs/reference/DATA_INVENTORY.md#6-coverage-and-entity-links), [gap register](docs/reference/DATABASE_MAINTENANCE.md#coverage-gaps-2026-12-25) and [open items §29](docs/planning/OPEN_ITEMS.md#29-coverage-and-data-integrity). Preserve prior dates. Keep individual records and research material private.

**24 December 2026 · Brasília.** All five parts of [#1413](https://github.com/PedroDnT/SILO-BZ/issues/1413)
shipped in code. The issue is closed. The [original wave plan](https://github.com/PedroDnT/SILO-BZ/blob/2adbe12dbaf7a6824bcfe1f6eb730f336222ebdd/plan.md)
is historical. Do not dispatch the waves or use their migration reservations.
[Open items §29](docs/planning/OPEN_ITEMS.md#29-coverage-and-data-integrity)
tracks outstanding work. This plan defines the evidence needed before expanding coverage or adding features.

## Coverage manifest for this expansion

Reference [main at cb90a4d9](https://github.com/PedroDnT/SILO-BZ/tree/cb90a4d9816e58c18bff78a24b7b7eb6ec2122c4). Checks on 28 December use bounded read-only samples, receipts and deployed definitions. A record proves presence only in its stated scope. Completeness requires a source denominator for each period.

| Scope | Delivered | Observed coverage and remaining evidence |
| --- | --- | --- |
| [F1 · Research metadata](docs/waves/specs/F1.md) | #1455 → #1461 | Live catalog v102 has 39 research keys. The audited checkout was at v103. Compare definitions and routes by version before claiming parity. |
| [F2 · Bank financials](docs/waves/specs/F2.md) | #1456 → #1464, migration 108 | Of 51 quarter-end keys from Q1 2014 to Q3 2026, only Q2 and Q3 2026 returned a value and a corresponding institution. Reconcile expected report releases by institution code. Revisions can overwrite values. |
| [F3 · Insider filings](docs/waves/specs/F3.md) | #1457 → #1463, migration 109 | #1511 needs revalidation. Successful receipts exist for both members in 2018–2026. One movement per month matched its exact filing and had one current version in all 72 months of 2019–2024. Verify all issuer-months, revisions and source totals before closure or replay. |
| [F4 · Governance](docs/waves/specs/F4.md) | #1458 → #1467, 110–111, #1476, #1485, #1487, #1500 | All 22 tables in 110, 112, 113 and 114 have 2026 rows (4 + 7 + 8 + 3). Three 113 members still have partial reads. A four-member freshness check cannot certify 22. #1517 also stores opinions in 115. The 2025 annual slice has 3,784 rows, 677 eligible first items. Both report types have 2019–2026 witnesses only in the tested years. Separate this update to #1512 from its 36 additions. |
| [F5 · Read contracts](docs/waves/specs/F5.md) | #1459 → #1477, #1479, subsequent client changes #1530, #1529 and #1535 | All three SQL samples returned rows. Both v2 registries contain all 92 standard endpoint names, including the three F5 names. No as-of input on these functions. Authentication, response parity and historical availability remain unverified. #1052 still owns rollout. |

Migrations 104–107 already belong to other work, including 105 in #1432.
Check the [migration directory](src/store/migrations/) and open PRs before assigning
any new number. Leave historical migrations unchanged.

Keep the historical start years in #1514 and #1516. For 112, committees, pay ranges and both management ties start in 2010. Variable pay, share-based pay and delivered shares start in 2023. The [service evidence register](docs/reference/DATABASE_MAINTENANCE.md#service-map-gaps-checked-2026-12-25) retains the earlier observation. Check each member's receipt and grant separately.

Track [CNJ to CNPJ](docs/reference/DATA_INVENTORY.md#cnj-to-cnpj) under [#1537](https://github.com/PedroDnT/SILO-BZ/issues/1537). The 26 December audit counted 4,280 cases, 4,043 with links and zero direct debtor IDs. The 1,481 cases with a name and recorded HTTP success are review leads. Keep all cases in the denominator. The 27 December inventory left the blind pilot and automatic attribution on hold pending a dated population, role evidence, registry history and independent labels. [#841](https://github.com/PedroDnT/SILO-BZ/issues/841) covers links only. Keep new collection on hold.

## Acceptance criteria by work package

### 0 · Operations and evidence

- **Operations (#1532, #1533).** Three 2026 reads on v9 failed for share positions by class, foreign markets and security holders. Reconcile 1, 1 and 19 document exceptions by filing and version. Preserve valid scopes and the incomplete-document guard. The cash-dividend recovery covers one slice.
- **Maintenance.** #1540 closed #1536. The [diagnostic](scripts/health_diagnostics/20_revision_pair_audit.sql) examines comparisons among the 25,000 highest stored IDs. It detects a late or simultaneous predecessor. It misses two earlier candidates tied with each other.
- **Other incidents.** #1404, #1435 and #1482 are closed. The six clean parser captures in #1482 leave three absences unexplained and one layout tested only offline. Do not carry these forward as active incidents.

### 1 · Filing order and safe reads (#1541)

PostgreSQL reproduced a six-day inversion and a same-day inversion with zero day lag. In v1 comparisons from 1 September through the 28 December inspection, nine predecessors were later and two were simultaneous. Six later pairs returned 132 fields. A negative-day check found only 50.

Of 13,018 comparisons, the proposed selection keeps 12,987 IDs, changes 9 and withholds 22. The 22 comprise the two simultaneous deliveries and 20 ties between earlier candidates. The latter account for 326 ambiguous fields. Rejects stay separate. This estimate covers 66 indexed reference dates in today's register. It cannot reconstruct prior knowledge.

**Approved local contract**

1. **Identity.** Preserve per-link list rows and null-linked events. Require a unique matching fund on both sides, null-safe category, type and species, and identical nonblank raw reference. Multiple links get no asserted predecessor. Never join by name, root or normalized month.
2. **Order.** Recover source precision from `raw.dataEntrega` and check `delivered_at` in Brasília. Represent a second, minute or day as a half-open interval. A lower version qualifies only if it ends by the current interval's start. Rank by version, then latest delivery. Abstain if a potentially winning interval overlaps another or the current delivery, or precision is unknowable. Never break ties by ID or bypass a tied v2 to reach v1. Ignore provably later candidates.
3. **Gaps and waits.** Use the highest eligible lower version when one is missing. Report the gap or ambiguity in a private diagnostic. Withhold ambiguous comparisons without persisting a new status, downloading a body or clearing prior evidence. Preserve missing-link, missing-reference, no-predecessor, rejection and valid zero-change states.
4. **Cutoff K.** An event needs its delivery, register and link evidence by K. A change also needs both documents, relevant links, body observations and completed comparison by K. Separate delivery windows from operational availability. Refresh timestamps cannot prove first observation. A tranche overwrite changed 10 to 20 at the same K in isolation. Numerical history remains unverified.
5. **Legacy records.** Use `group_key_v2` for selection only. Revalidate the fund, both IDs, rule, field algorithm, status and counts before serving or reusing a receipt. Preserve v1 provenance. Block implicit mass retries. Measure all statuses and unpaired events before any rollout.

| Responsibility | Existing surface | Required regression |
| --- | --- | --- |
| Ingestion | [Queue, waits and compare](src/pipeline/fnet_diff.py), [transactions](src/store/pg_client.py) | Fetch outside the transaction. Serialize per filing, lock shared bodies in stable order, recheck hashes and selection. Publish bodies, fields and receipt atomically. Protect waiting writes too. Test interruption, concurrency, retry and reversed order. |
| SQL | [List and detail](src/store/analytical/24_api_fnet.sql), [field version](src/parsers/fnet_xml.py) | Keep the event, return only exact selected fields. Test late links, ties, gaps, zero changes, rejects and stale versions. Preserve refusal 22023 above 1,000 rows. Three comparisons exceed this individually. |
| Tracker | [Subordination](src/store/analytical/46_api_fidc_subordination_tracker.sql), [screens](src/fidc_subordination_screens.py) | Gate evidence first. Six ordered controls with 182 fields produced zero tracker events. All 70 study months have only month-end tranche dates. Join on reporting month on both sides, preserve tranche dates and count distinct events. Test adjacent months, two tranches, multiple links, session zones, cutoff boundaries and metadata disabled. |
| Consumers | [Portfolio](src/portfolio/restatements.py), [gateway](src/portfolio/gateway.py), [SDK](sdk/silo_client/client.py) | Refuse mixed pairs, funds, editions, paths or counts. Mark coverage incomplete on mismatch or error. Test same-count switches and empty detail. Keep fund/date v2 requests with exact client filtering and explicit legacy access. |
| Dashboard | [Latest](dashboard/sources/supabase/filings_restatements_latest.sql), [fields](dashboard/sources/supabase/filings_fidc_diff.sql), [by type](dashboard/sources/supabase/filings_restatements_by_type.sql) | All three direct queries exposed a stale comparison in isolation. Apply the same validity rule before limiting or counting. Preserve events, bounds and empty results. |

**Release gate.** Check new pair and body dependencies, execution plans, signatures, grants, row policies and caps. Run targeted, full offline and isolated PostgreSQL tests on one candidate revision. Reconcile [document semantics](docs/planning/DOCUMENTS.md), [catalog](serve/catalog.py), SDK, registry, generated contracts, dashboard, tests, docs and changelog together under `AGENTS.md`. On failure, stop, withhold uncertain reads and preserve the last consistent evidence. A code revert cannot recover overwritten data.

**Decision record and remaining gates**

- Keep each filing ID, version, delivery, modality and status. A re-filing is evidence of a submission. Only a verified pair establishes a changed field. Preserve unchanged comparisons, rejected bodies and ambiguous filings separately. Never infer an error, a legal correction or a cause from the version number.
- Keep gaps visible internally. Consecutive-only pairing remains a sensitivity check. Keep nullable comparison fields and private reasons. Count all revision events in the tracker. Enabled false means no confirmed field, disabled null means unrequested.
- Reuse exact, validated v1 results with their original rule. Hold stale legacy comparisons for separate review. The owner chose to retain each filing edition and only the current comparison per filing. An archive of prior calculations is out of scope. Keep the existing public statuses.
- The branch starts at `3702a3f5`, including the #1542 pilot safeguards. As of `445feb4e`, main includes #1545, #1549 and #1552 for incident response and #1546 for v2 guidance. #1550 closed #1548. #1532 and #1533 remain open. Track environment-dependent tests under #1547. #1527 remains on hold. The original 99 PostgreSQL checks reproduced 40 failures on this base and passed after the local fix. The [synthetic suite](tests/sql/fnet_chronology.py) also covers interrupted writes, shared bodies, equivalent retries, grants and caps. Require separate approval for production, historical repairs and merging.

### 2 · Identity, versions and parser evidence

| Owner and dependency | Verified boundary | Test and stop rule |
| --- | --- | --- |
| Filing index (#1541, #1473) | 1,382 matched headers. Of 7,246 projected rows, 17 across 16 keys were nonunique. Nine filing groups had multiple document IDs, one at the highest version. | Keep both editions, native IDs or ordinals, receipt and role. Repeat in reverse order. Count exact, repeated, rejected and unmatched rows. Never infer control or a signatory. |
| Identifier parsing (#1515) | A synthetic identifier containing letters still becomes a different padded number on two paths. | Preserve the raw value privately and reject unsupported input with a counted reason before coercion. Test mixed IDs, leading zeros, shared roots, names and roles at K. Keep the approved numeric policy scoped to the intended fields. Hold changes to identifier domains or keys. |
| Governance parsers (#1486) | #1495 and #1509 shipped. Stored counts and successful receipts agree with the corrected totals for eight cited member-years. | Check leading quotes, widths, text, rejects, ordinals and version sets for the three members. Preserve the shareholder dialect. Stop on stale or shifted rows. Do not repeat a broad replay. |
| Debt issues (#1510) | #1518 and #1522 shipped. Historical receipts for 2010–2025 still use v8. In 13 flagged years, 24 stored rows have 76 embedded record starts. One group crosses issuers. | Exclude suspect text from attribution. Compare source and stored composite keys, including obsolete hashes. The 2026 v9 receipt cannot clear old keys. No blanket literal parsing, deletion or replay. |
| Events and roles | Keep report close, register reference and filed date distinct. | Recover a date-only filing as specified by [event SQL](src/store/analytical/26_api_events_macro.sql). Do not infer intraday order from midnight storage. Keep role, event time and knowledge time separate. |

**Local evidence.** The [FRE reader](src/pipeline/fre_filings.py) retains tied IDs and withholds selection when the highest version and receipt day cannot distinguish them. Reordered fixtures preserve native interests, auditor IDs and repeated opinion ordinals. The [event regression](tests/sql/filing_event_behaviour.sql) separates the report title, register reference and date-only delivery. The existing citation readers reject missing or conflicting parents, pages and passages. These checks cannot certify all historical data.

Check [identifiers](src/cnpj.py), [coercion](src/parsers/mapping.py), [member dialects](src/fetchers/cvm_config.py), [scope validation](src/pipeline/ingest_fre_governance.py) and [debt-issue ingestion](src/pipeline/ingest_cia.py). Preserve raw evidence privately.

### 3 · Reuse and deferred work

- Use the existing [provenance](tests/test_filing_source_graph.py), [page](tests/test_filing_page_evidence.py), [score](tests/test_filing_benchmark_score.py), [unit](tests/test_cia_eps_scale.py) and [cutoff](tests/test_as_of_fundamentals_contract.py) suites. Adapt synthetic orphan, wrong-party, unit, prior-period, missing-page, conflict and abstention cases to existing evidence and scoring tests. Check reversibility to page and span. Keep refusals visible. Transfer no answer keys or research artifacts.
- Check each source claim against the existing inventory, exclusions, receipt, terms status, denominator and cutoff. A candidate or typed relationship does not authorize collection. Preserve historical coverage as unknown until independently checked.
- Observed tranche ratios remain separate from a dated legal minimum. Suspend any unsupported rule on an ambiguous amendment. Hold table V and related additions (#1524) until the archived experiment (#1501), offline fixtures (#1531), version semantics and migration collisions are reconciled. The 70 observed months of VI prove nothing about V.
- Keep the four #1527 pilots and any historical replay on hold. Before any later request, size storage, runtime and recovery cost, reconcile exact keys, rehearse bounded batches and require a verified restore path. After data acceptance, compare SQL, REST, SDK and MCP on the same bounded inputs, including identity, row limits, redaction, grants, revisions and retractions.

### How to record a slice

Identify the source artifact, interface, consumer, entity key, grain and first
applicable period. Record the expected universe, observed keys, rejects by reason,
stored keys, receipt or checksum, parser version and check date. Track code,
live schema, ingestion, serving and historical verification independently.
Use **unknown** for an unverified denominator. Distinguish unpublished data,
out-of-scope periods, fetch errors, parsing loss, unresolved joins and data held
privately. A green job or skipped download alone cannot prove completeness.

Keep reference, publication, first observation and ingestion times separate.
Reconcile whole filing versions and preserve receipts. Stop on unexplained
losses, key collisions or permission changes. Validate with offline fixtures
and an isolated database. Never use a schema application script as a help check.

**FI CDA bank credit, August 2026** · [Slice receipt and checks](docs/reference/research/blc5-acceptance.md)
(#1523, part of #1513). #1528 and #1539 merged the local parser, migration 116,
look-through and safeguards. Both target tables were absent in the schema check.
Draft #1542 proposes additional safeguards and migration 117. Historical publication
remains unknown. Approval for any pilot stays in #1527.

**FII tenant sectors and rental contracts, 2025 archive** · [Slice receipt and checks](docs/reference/research/fii-rental-acceptance.md)
(#1525, part of #1513). Local reader, migration 123 and internal SQL readers. 38,934
rows reconcile and none is rejected. Expected filings and historical publication are
unknown. Not applied, loaded, served or scheduled in production. Approval stays in #1527.

**Share buybacks, one daily snapshot** · [Slice receipt and checks](docs/reference/research/share-buybacks-acceptance.md)
(#1526, part of #1513). Local reader, migration 124 and internal SQL readers. 8,747
rows reconcile and none is rejected. Executions, publication times and the number of
programmes expected are unknown. Not applied, loaded, served or scheduled in
production. Approval stays in #1527.

## Sentinel coverage dependencies

On 25 December the owner [approved step 1 only](https://github.com/PedroDnT/SILO-BZ/issues/1489#issuecomment-8076194937).
The [service map](docs/reference/DATA_INVENTORY.md#5-which-code-calls-which-service) links interfaces
to readers, datasets and [evidence gaps](docs/reference/DATABASE_MAINTENANCE.md#service-map-gaps-checked-2026-12-25).
Track the [existing public reader](docs/planning/OPEN_ITEMS.md#27-api-v2-rollout-and-agent-activation-1061-1065-1079) separately from new monitoring.
Expansion stays at P2. Steps 2–5, activation and permission changes remain outside
this decision. Keep [#1413](https://github.com/PedroDnT/SILO-BZ/issues/1413) closed.

| Planning step | Evidence and dependency |
| --- | --- |
| Establish the baseline | Reuse [Data inventory §§1–4](docs/reference/DATA_INVENTORY.md) for ingested, excluded, held and served data and [Known gaps §11](docs/reference/DATABASE_MAINTENANCE.md#11-known-gaps-register) for resolution criteria. Use [§6](docs/reference/DATA_INVENTORY.md#6-coverage-and-entity-links) for measured coverage. Per-service monitoring remains unverified. |
| Reconcile dataset names | F1 (#1455, merged PR #1461) provides [research metadata](serve/catalog.py). Recheck the 39 keys against [api.coverage()](src/store/analytical/19_api_contract.sql) using the [existing parity check](tests/test_catalog_research.py). Record unserved datasets and unresolved relationships explicitly. |
| Review the offline case | Use the BCB SGS notice and acceptance criteria in [#1489](https://github.com/PedroDnT/SILO-BZ/issues/1489). A fixture replay can proceed independently of live access once authorized. Preserve the actual observation time. |
| Extend coverage | Before enabling each service, reconcile interface, consumer, dataset, relationship, evidence date and exclusion reason with the inventory and gap register. For #841, [document coverage](src/store/analytical/36_rj_coverage.sql) measures links per court and source. Verify entity linkage separately. |
| Review activation | Verify [Sentinel](.claude/agents/sentinel.md) against the [registry](docs/planning/AGENTS.md) and current provider evidence. #1079 records historical execution. Require explicit outcomes for every due critical check and owner review before activation. |

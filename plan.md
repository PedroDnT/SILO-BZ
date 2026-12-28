# Coverage and data integrity after F1–F5

**25 December 2026 · baseline.** See the [coverage manifest](docs/reference/DATA_INVENTORY.md#6-coverage-and-entity-links)
and [gap register](docs/reference/DATABASE_MAINTENANCE.md#coverage-gaps-2026-12-25).
These observations supersede the earlier counts and deployment assumptions below.

1. Track [CNJ to CNPJ](docs/reference/DATA_INVENTORY.md#cnj-to-cnpj) under [#1537](https://github.com/PedroDnT/SILO-BZ/issues/1537). The 26 December audit counted 4,280 cases, 4,043 with links and zero direct debtor IDs. The 1,481 cases with a name and recorded HTTP success are review leads. Keep all cases in the denominator. The 27 December inventory left the blind pilot and automatic attribution on hold pending a dated population, role evidence, registry history and independent labels. [#841](https://github.com/PedroDnT/SILO-BZ/issues/841) covers links only.
2. Reconcile other [entity relationships](docs/reference/DATA_INVENTORY.md#other-entity-relationships) by date and version. All seven migration 112 tables now contain rows. The eight from 113 are empty and the three from 114 are absent. Resolve #1486 before governance replay. Verify the filing index before inferring ownership.
3. Treat F5 as SQL delivery. The deployed REST and MCP v2 registries lack bank financials, insider trades and governance. Verify approved exposure and point-in-time behavior before relying on them.

**24 December 2026 · Brasília.** All five parts of [#1413](https://github.com/PedroDnT/SILO-BZ/issues/1413)
shipped in code. The issue is closed. The [original wave plan](https://github.com/PedroDnT/SILO-BZ/blob/2adbe12dbaf7a6824bcfe1f6eb730f336222ebdd/plan.md)
is historical. Do not dispatch the waves or use their migration reservations.
[Open items §29](docs/planning/OPEN_ITEMS.md#29-coverage-and-data-integrity)
tracks outstanding work. This plan defines the evidence needed before expanding coverage or adding features.

## Coverage manifest for this expansion

Checks refer to [main at 2adbe12](https://github.com/PedroDnT/SILO-BZ/tree/2adbe12dbaf7a6824bcfe1f6eb730f336222ebdd) and read-only observations on 24 Dec unless stated otherwise. Counts measure records
stored. Completeness requires an independently verified denominator for each period.

| Scope | Delivered | Observed coverage and remaining evidence |
| --- | --- | --- |
| [F1 · Research metadata](docs/waves/specs/F1.md) | #1455 → #1461 | Catalog v102. All 39 research keys matched on 25 Dec. A metadata flag alone cannot establish historical availability. |
| [F2 · Bank financials](docs/waves/specs/F2.md) | #1456 → #1464, migration 108 | 10,073 institution-quarter records across 2026 Q2–Q3. Check published report slices from 2014 Q1. Use the published institution code. An eight-digit root cannot identify an establishment. Revisions can overwrite values. |
| [F3 · Insider filings](docs/waves/specs/F3.md) | #1457 → #1463, migration 109 | 10,813 filings across 23 reference months, Jan 2025–Nov 2026. Check archives from 2018. Preserve versions and verify one current filing per issuer and month, including after partial failures. |
| [F4 · Governance](docs/waves/specs/F4.md) | #1458 → #1467, migrations 110–111, #1476 | Four original members observed for 2026 only on 22 Dec. The shareholder table had 34,837 rows on 24 Dec. Three members need reconciliation under #1486. |
| [F5 · Read contracts](docs/waves/specs/F5.md) | #1459 → #1477, #1479 | Three SQL functions exist. Their signatures lack an as-of cutoff. Verify deployed REST and MCP routes separately. Treat results as latest-known until historical availability is proven. |

Migrations 104–107 already belong to other work, including 105 in #1432.
Check the [migration directory](src/store/migrations/) and open PRs before assigning
any new number. Leave historical migrations unchanged.

Seven additional members shipped in #1471 / #1485. None of the seven tables in
migration 112 appeared in the live schema check on 24 Dec. Verify application,
grants, receipts and loaded data separately. Committees, pay ranges and both
management ties start in 2010. Variable pay, share-based pay and delivered shares
start in 2023. Earlier years for those three are outside scope.

**25 December update.** PR #1487 added migration 113 for eight more members
under #1472. PR #1500 added the filing index, auditors and signatories in
migration 114 (#1473). The [service evidence register](docs/reference/DATABASE_MAINTENANCE.md#service-map-gaps-checked-2026-12-25)
separates the 22 members in code from the four used for freshness.

## Acceptance criteria by work package

| Package and owner | Boundary and dependency | Evidence required |
| --- | --- | --- |
| 0 · Manifest, data quality | Reconcile the inventory, gap register, catalog and receipts. Include court documents. | Record the fields below. Separate document coverage by court from verified case-to-company links. Keep ambiguous and unmatched identifiers visible. |
| 1 · Governance integrity, parser (#1486) | Pay, related-party transactions and directors. Preserve the shareholder dialect. | A leading quote preserves both records and their ordinals. Count malformed widths. Compare source, parsed and stored rows by year and filing version. Check shifted text, retries and partial documents before replay. |
| 2 · Filing index, ingestion (#1473) | After package 1, link company, reference period, filing ID and version to the index, auditor and signatory records. | Preserve availability evidence for each version. An amendment must never affect a result for an earlier cutoff. Keep unknown dates explicit. |
| 3 · Historical coverage, platform | Plan in parallel with package 0. Measure storage per slice, headroom, runtime and recovery cost. Reconcile migration 112 receipts before any replay. | Provide bounded batches, stop conditions, receipts, repeatable counts and a rollback plan. Governance replay depends on package 1. Production runs require owner approval. |
| 4 · Entity links, modeling (#1472) | Reuse #1487. Check the filing index before deriving relationships. | Preserve filing dates, classes, percentages, provenance and unresolved links. Never infer control from an unmatched name or complete a partial identifier. Keep personal identifiers private. |
| 5 · Serving and point-in-time checks, contracts | Compare the catalog, SQL, REST, SDK and MCP on the same bounded requests after data acceptance. | Confirm row limits, grants, RLS, redaction and parity for bank, insider and governance queries. Test revisions and retractions at historical cutoffs before enabling backtests. |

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
(#1523, part of #1513). Parser, migration 116, replay and portfolio look-through
verified locally. Historical publication remains unknown. No production load
or deployment. Approval for any pilot stays in #1527.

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

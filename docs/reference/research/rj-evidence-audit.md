# Batch 04 · Debtor identification evidence

**28 December 2026 · HOLD.** Keep [#1537](https://github.com/PedroDnT/SILO-BZ/issues/1537)
open. The review of existing records found no eligible set of inputs for a
blind pilot. The [earlier 500 selections](../DATA_INVENTORY.md#cnj-to-cnpj)
were synthetic. No real cases were drawn, labelled or scored. Precision,
recall, weighted coverage and review cost remain unknown.

## Four inputs

| Required input | What the audit established | What is still missing |
| --- | --- | --- |
| Dated cases and links | Current rows reconcile in one database statement. Eight daily physical backups were listed for 21–28 December. Only their metadata was inspected. | A recoverable, authorized population with identifiers, unlinked cases, source receipts, observation times and a manifest digest. |
| Filing evidence | Separate company reports mention four matching case numbers. One text item also prints the issuer’s full identifier and contains recovery language. | A verified passage binding the exact case, affirmative debtor or co-debtor role, full CNPJ, scope and version lineage available by cutoff K. Withhold unresolved corrections. |
| Establishment history | The reviewed issuer, fund and group records cannot establish the exact debtor branch at the event date. | An eligible registry edition for that establishment, valid at event time T and known by K. |
| Blind review | No eligible completed review records were found in the authorized locations checked. | Two independent labels per draw with predictions hidden, third-party arbitration, explicit unknowns, complete roster and elapsed review times. |

The 11 research snapshot manifests covered eight financial datasets. The two
retained workflow copies matched the corresponding manifests and dataset hashes.
Of 735 archived raw versions, the review verified 111 by hash, comprising 67
company register and disclosure files and 44 financial report archives.

The 25 December backup time falls before one surviving link first appeared.
Filtering today's records by first observation yields 40,128 links then,
against the original 40,129. The corresponding 26 December count is 40,131.
These are **survivor counts**. They cannot tell us what either backup contains,
recover deleted rows or rewind changes to names, URLs or status.

## Historical report leads

Across 85,244 report items for 2019–2026, 50 editions contained 134 mentions
of four distinct cases. The one matching disclosure subject repeated a case
in that set. These are separate from the link-only case archive.

A search within 600 characters on either side of each mention found no
combination of a full numeric CNPJ and the tested debtor-role terms. Reading
the whole item found one lead with the issuer’s own identifier. This shows
why distance alone cannot resolve identity. The stored copy was fetched
after the original baseline. A dated filing header alone cannot verify the
exact passage or its correction history at the cutoff.

The latest 2025 quarterly archive contained 7,075 text items against 7,081
in the database. The fingerprints of all 36 items matching the court-number
pattern agreed, as did all 123 items from the same 26 editions. The cause
of the six-item difference remains unknown. The other three latest annual
and quarterly archives for 2025–2026 matched the full stored item fingerprints.

## Live reconciliation

The [read-only query](../../../scripts/audit_rj_evidence.sql) at 16:29
São Paulo time counted 4,972 case-source rows, 4,280 distinct cases and
40,131 links. No case had a direct debtor CNPJ. An independent lookup by
case number reproduced the six counts below.

| Link observation | Name present | Name absent | All cases |
| --- | ---: | ---: | ---: |
| Recorded HTTP 2xx | 1,481 | 1,272 | 2,753 |
| Links without a recorded 2xx | 145 | 1,145 | 1,290 |
| No links | 173 | 64 | 237 |
| **All cases** | **1,799** | **2,481** | **4,280** |

- Of 1,441 cases with a name and a recorded 2xx from the same source,
  1,410 had a completed success on that source's latest run. The other 31
  had an earlier success followed by a skipped run. A recorded success
  requires an OK status and a finish timestamp. An inverted interval or
  future finish is counted separately. Neither appeared in this read.
- The remaining 40 leads combine two sources. Seven lack a matching receipt
  for the source of the name. Across the full population, 43 case-source
  rows lack a matching site receipt. Timing alone cannot tie a row to a
  resolver run. A successful run cannot authenticate an individual filing.
- Of all links, 35,083 lack a publication date and 2,097 lack a recorded
  status. Only 2,993 links across 1,571 cases have both a date and a
  recorded 2xx.

## Reproduction and decision

Inspect the query plan for indexed access before any authorized read.
The statement returns counts and three SHA-256 fingerprints of the selected
fields in row ID order. Identical fingerprints on four reads support
repeatability over that interval. They cannot reconstruct the rows.
Active row security, an empty case population or exceeding 20,000 case rows,
100,000 links or 50,000 receipts suppresses the inventory. A missing link
or receipt stays visible in the counts.

Run the [regression test](../../../tests/sql/rj_evidence_audit.sql) from the
repository root on an empty, disposable local PostgreSQL 15+ database over a Unix socket.
Use the schema in `src/store/schema.sql` and a local owner with role creation
rights. The fixtures and temporary reader roll back. The existing
[RJ SQL suite](../../../tests/sql/rj_listed_documents_behaviour.sql)
also runs this test on the disposable CI database.

```sh
psql -X -d silo_rj_audit_test -f tests/sql/rj_evidence_audit.sql
```

If the original population is recovered, verify its manifest before using
the allocation in #1537. Otherwise the owner must designate a replacement
and recompute inclusion probabilities and weights before anyone sees labels.
Preserve unknowns in the denominator and keep challenges separate. Leave
automatic attribution and Batch 05 on hold. No source field was inferred.

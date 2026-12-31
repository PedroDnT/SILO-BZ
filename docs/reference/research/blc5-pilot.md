# August 2026 bank disclosure pilot · HOLD

[Owner decision #1527](https://github.com/PedroDnT/SILO-BZ/issues/1527)
covers one first release of FI `cda_bancos` in August 2026. The decision is
pending. A merge, a rehearsal or a successful check grants no permission to
load, withdraw or widen the period. No pilot workflow exists. The backfill
selector still requires loopback and `silo_blc5_test`.

## Before approval

1. Review the exact merged commit, the [archive evidence](blc5-acceptance.md)
   and the SHA-256 of the private plan. Use a clean checkout. Keep the ZIP,
   plan, connection and operational evidence outside the repository. An
   independently authorized schema and reader rollout must already have
   applied migrations 116 and 117 and the matching analytical reader.
   Verify the gateway-only client access from migration 118, including
   the pinned eight-second reader timeout and the internal reader grant.
   A load also requires migration 125, a separately authorized complete
   August FI daily revision and a successful monthly fact rebuild.
   The pilot performs none of these steps. Check the writer can set
   `temp_file_limit`, create a temporary table, take the scoped locks and
   read the daily receipt, daily rows, ETF registry and monthly facts.
   Confirm the revision and history tables retain RLS and exclude client
   grants. A missing receipt or a stale fact cannot be waived in the plan.
2. Confirm no August bank release exists, even a withdrawn one. Run the
   [NAV comparison](blc5-nav-preview.md) with the pinned ZIPs and current
   private exports. Resolve every difference for all 3,119 holders and
   3,177 last non-null subclass observations. Review missing,
   nonpositive and exceeded NAV separately. Leave undefined weights null.
   Document both individual holders above the 1,000-row cap without
   changing the cap. Check issuer coverage and confidentiality dates.
   Review earlier quota history for each fund whose stable subclass would
   change on rebuild, including funds outside block 5.
3. Obtain a current recovery point, verify at least 512 MiB of spare
   physical space, inspect the latest DB Health run and reserve a quiet
   window in the shared `supabase-ingest` queue. Recheck before starting.
   Stop on a pending writer or a health failure. An estimate of database
   size cannot establish spare space. These checks require operator evidence.
   The script validates the attestation, its age and the database contract.
   It cannot inspect the provider's disk, scheduler or backup system.
4. Obtain the owner's explicit decision for the exact action, scope, receipt,
   limits and recovery method. Use an owner-controlled runner with separate
   custody of the approved digest and the plan. Never generate an approval
   from the input file in the execution step. The digest binds bytes to the
   decision. Anyone able to supply both credentials and the digest could
   bypass that separation, so keep them out of untrusted jobs and PRs.

Verify the effective writer's schema access to `public` and `api`, ability
to measure relation sizes and WAL, and permission to start and finish the
audit, including sequence use. Check the actual bank table privileges
and RLS visibility. PostgreSQL 16 requires existing authority for the
bank tables' `SHARE ROW EXCLUSIVE` locks. For a load, also verify authority
for `SHARE` on `cvm_fi_diario_revision`, `cvm_fi_diario_2026` and
`cvm_etf_registry`. These locks require ownership or table-level `UPDATE`,
`DELETE` or `TRUNCATE` privileges. Use a reviewed role that already has the
required access. Rehearse with an equivalent role on a disposable database.
The pilot grants no privileges.

## Exact operator inputs

The isolated operator entry point is `python -m scripts.blc5_pilot`. It accepts
`load --plan FILE --archive ZIP` or `withdraw --plan FILE`. No URL, date range,
receipt override, schema or automatic retry flag is available. It reads only
`BLC5_PILOT_URL` for the database. Use the approved single host, explicit
user, port 5432, database `postgres`, TLS `verify-full` and a trusted root.
Remove inherited service, host address and session options. Never log the URL.

The owner-controlled setting is `BLC5_LOAD_APPROVAL_SHA256` for a load or
`BLC5_WITHDRAW_APPROVAL_SHA256` for recovery. Supply only the applicable
setting for one run. It must match the exact private JSON file bytes. Remove
it after the attempt. Use a fresh approval UUID per attempt. A started attempt
consumes that UUID even when its data rolls back.

| JSON field | Required value |
| --- | --- |
| `action`, `scope` | `load` or `withdraw`, and `fi/cda_bancos/2026-08` |
| `approval_id`, `commit` | Canonical UUID and full reviewed 40-character commit SHA |
| `host`, `user` | Exact approved database host and role |
| `archive_sha256` | `b03b2a8dd7eb02613570077c8509e156b1fc0c3970914c53ab138b6f933e7aa2` |
| `budget` | `{"relation_mib":80,"wal_mib":128,"stage_mib":64,"spill_mib":32,"seconds":300}` |
| `checked_at`, `free_bytes` | ISO timestamp with offset, at most five minutes old through the final check, and measured integer bytes |
| `health_run`, `health_ok`, `queue_clear` | Positive run ID, `true`, `true` |
| `recovery_point` | Verified backup or restore reference |
| `release_id` | 0 for load, exact sole August release ID for withdrawal |
| `nav` (load only) | Array of three `[holders, lots, "BRL with two decimals"]` triples, ordered missing NAV, nonpositive NAV, bank value above positive NAV |
| `daily_revision_id` (load only) | Positive integer ID of the latest reviewed August row in `public.cvm_fi_diario_revision`. Read again after any revision, even a return to identical bytes. |
| `daily_archive_sha256` (load only) | `f5e1e3e8e005b125cd343e18b8dc1e4b4e4535e8caf7359fb14d509c971e6f52` |
| `nav_sha256`, `subclass_sha256` (load only) | Exact [comparison](blc5-nav-preview.md) digests for the two ZIPs. Both must match the independently pinned values in [blc5_nav.py](../../../src/store/blc5_nav.py). |
| `reason` (withdraw only) | Nonempty incident reason without credentials or sensitive values |

## Commit, verification and recovery

The writer checks the exact 27,191,012-byte ZIP before decompression, the
31,382,439-byte member and parser 1. It takes a nonwaiting bank month lock and
locks the three bank tables against competing writes. It checks keys,
RLS, grants, audit safety and the reader before starting the attempt. It
stages one member, verifies 95,884 lots, 179 issuers, zero unresolved rows,
BRL 941,137,119,277.69, the lot and embargo counts and approved NAV exceptions.
An existing August release blocks another load, including the same ZIP.

The pilot rechecks the storage and reader contract before recording a
successful load or withdrawal. A committed change to the reader or its
grants during staging can invalidate the attempt. Keep schema changes
and permission updates out of the entire window through commit.

For a load the writer also takes the August FI daily writer lock. It
checks the latest daily receipt before staging and on both sides of the
NAV comparison, including both hashes, the member name, daily parser 11,
538,690 source and current rows and 25,594 filing identifiers. It holds a
read lock on the indexed monthly materialized view through commit and
rejects a concurrent refresh detected at any check.

Immediately before comparing NAV, the writer takes the three `SHARE` locks
without waiting and checks the 2026 partition's attachment and bounds.
These locks prevent edits to the receipt, daily values or ETF membership
between comparison and commit. Writes to the shared receipt table and ETF
registry may briefly wait even for other periods.

An ordinary read of monthly facts permits a concurrent refresh, even
from an older snapshot. On PostgreSQL 16 an empty transaction-local table
created with `AS SELECT … FOR SHARE WITH NO DATA` acquires a `RowShareLock`
on the view without executing a row lock. The pilot verifies the granted
relation lock in `pg_locks`. If the server does not provide that lock, the
pilot stops. The lock excludes a refresh through commit. The pilot also
compares the view's `pg_class` identity and version (`oid`, `xmin`) on
both sides of verification. Keep the queue quiet and exclude older
refresh transactions that could write a stale snapshot after commit.

In that transaction the pilot verifies each stored ordinal, source hash,
holder and amount against the original bank member. It compares every
holder's lot count, gross BRL and exact monthly FI NAV with the independent
digest. It also checks the last non-null daily value and date of each
subclass, including blanks. Exception counts alone can miss ordinary
positive NAV changes. The four undefined weights remain null and the
four gross exposures above NAV stay uncapped. A mismatch rolls back the
bank release. A withdrawal remains available under its own approval if a
later FI revision changes NAV.

The precommit measurements cover bank relations with indexes, cluster-wide
WAL since admission, staging and elapsed time. Parallel workers are off.
Temporary spill is limited to 32 MiB in addition to the 64 MiB stage check.
Concurrent WAL can force a conservative rejection. Thresholds reject a
commit after a measured overrun. Rollback cannot refund WAL or disk already
used. Capture actual disk and WAL again after commit.

Record the decision, commit, evidence references, attempt UUID, release ID,
timestamps in Brasília time, measured costs, counts and verification in #1527.
Compare the receipt and stored lots with the original. Verify an authorized
reader before and at observation, embargoes, cap refusals, NAV exceptions,
and unchanged sibling datasets. Preserve unknown publication time.

- Before commit, a failed reconciliation rolls back the member and records an
  error on the same attempt. On a lost connection or ambiguous commit, stop
  and inspect the receipt and attempt UUID before deciding anything further.
- After commit, stop on discrepancies. Get a separate withdrawal decision
  naming the exact release. Recovery verifies the original receipt and
  appends one dated marker. The log entry uses `cda_bancos_withdrawal`.
  No receipt, lot or observation time changes. Verify no current bank rows,
  unchanged earlier cutoffs, withdrawn health and a gap for August. A
  replacement requires a new decision and lies outside this pilot.

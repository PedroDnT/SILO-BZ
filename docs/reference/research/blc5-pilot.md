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
   The pilot cannot perform that rollout. Check the writer can set
   `temp_file_limit`, create a temporary table and take the scoped locks.
2. Confirm no August release exists, even a withdrawn one. Compare all
   3,119 holders with the same-month FI NAV facts. Review missing,
   nonpositive and exceeded NAV separately. Leave undefined weights null.
   Document both individual holders above the 1,000-row cap without
   changing the cap. Check issuer coverage and confidentiality dates.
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
| `reason` (withdraw only) | Nonempty incident reason without credentials or sensitive values |

## Commit, verification and recovery

The writer checks the exact 27,191,012-byte ZIP before decompression, the
31,382,439-byte member and parser 1. It takes a nonwaiting month lock and
locks only the three bank tables against competing writes. It checks keys,
RLS, grants, audit safety and the reader before starting the attempt. It
stages one member, verifies 95,884 lots, 179 issuers, zero unresolved rows,
BRL 941,137,119,277.69, the lot and embargo counts and approved NAV exceptions.
An existing August release blocks another load, including the same ZIP.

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

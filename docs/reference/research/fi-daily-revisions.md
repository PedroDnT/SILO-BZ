# FI daily revisions

The [August bank pilot](blc5-pilot.md) remains on HOLD. Applying migration
125 creates private tables. It does not change any FI observation, rebuild
facts or authorize a historical load.

## Why the day key matters

The natural key is `(cnpj, dt_comptc, id_subclasse)`. A blank subclass is a
valid pool. Older rows can also carry a named subclass in the residual
`raw` object while the typed key is blank. A later upsert of the named key
leaves the old blank intact. Any key omitted by a revised file has the same
problem. A shared key can also receive a revised amount or a later report.

The monthly fact takes the latest non-null NAV per subclass, then adds
those NAVs. Flows include every day, even days with a null NAV. The quota
series follows one stable subclass, and registry ETFs remain excluded.
Filtering blank keys globally, matching on amounts or keeping only the
last date of the whole fund would lose valid observations. The landing
projection has to reflect the complete daily edition first.

## Admission

1. The monthly path in `CVMIngestor.ingest_fi_diario` reads the preceding
   receipt before fetching a fresh ZIP. With no receipt, it fingerprints the
   unversioned month first, including an empty month. HIST chunks are confined
   to their requested pre-2021 month. They never authorize retirements.
2. The parser reads the one expected member through its CRC, checks the
   layout, identities, dates and exact decimal fields, then streams all
   records to a temporary table. A bad record fails the whole month.
   Signed NAVs and reported nulls are preserved. A duplicate pair must
   agree exactly or be a recognized legacy/class pair. The class row wins
   across all batches. Any other collision fails.
3. A monthly advisory lock and a predecessor check reject competing or
   stale attempts. A changed edition needs a later HTTP modification time
   if one was previously verified. A future validator fails. A missing
   previous validator requires independent review of a changed edition.
   A 304 cannot publish. A byte-identical replay verifies the projection,
   writes no new version and may only advance the HTTP watermark.
4. The writer locks the annual partition for publication, compares the
   complete requested slice and checks its pre-download fingerprint. A
   legacy write during download stops even a reviewed first adoption. One
   transaction saves the original rows, publishes the exact differences,
   checks the resulting values and records the receipt and successful
   terminal audit. Unchanged rows keep their IDs and observation times.
   The audit counts current unique rows and retirements separately.

Scheduled runs have no removal plan. A closed month with no existing
baseline, a missing key or a populated measurement becoming null needs an
independently reviewed edition. An open month cannot retire keys or
measurements. Loss of a whole fund, reporting day or populated measure
column stops even a reviewed replacement. A shrink alarm also blocks
publication. Investigate each failure before retrying.

## Preparing evidence for an authorized correction

Keep the evidence, identifiers and complete archive bytes outside the
checkout. Use a consistent read-only snapshot and the
[August preview](blc5-nav-preview.md) for this pilot. Verify both source
hashes, the member hash and counts, prior receipt, complete daily delta,
bank comparison and remaining exceptions. Check that the export covers
every residual field. Reconcile unexpected fields separately before
review. A count alone cannot distinguish truncation from a correction.

Check the stable quota subclass across the full history of affected funds,
including those outside block 5. The monthly fact uses the largest NAV
among positive quotas in the latest eligible month. Retiring a superseded
blank can therefore change the selected subclass. A previous month without
that subclass will show a null quota on rebuild even though its daily rows
and NAV are unchanged. Compare each such month before authorizing the
revision and rebuild. Do not splice the old and new quota series.

The internal `review` argument takes a `CompleteRevision` with these
independently verified fields.

| Field | Meaning |
| --- | --- |
| `period` | First day of the one month as a date |
| `previous_id` | Latest receipt ID, or zero on first adoption |
| `archive_sha256` | Lowercase SHA-256 of the original ZIP |
| `source_rows`, `fund_count` | All source records before duplicate selection and distinct normalized filing identifiers |
| `removed_keys` | Frozen set of every stored-only `(cnpj, date, subclass)` in the month, including non-bank funds. Preserve blank subclasses as the empty string. |

The object conveys reviewed data within the caller's trust boundary.
It confers no authority. Never build it from the writer's live delta.
There is no scheduled removal or repair switch. Obtain separate owner
approval for the exact revision, archive, fresh baseline, execution role,
recovery point and fact rebuild. Review storage and spill for the entire
FI month separately from the bank budget. Confirm the writer has full
visibility, temp space and required partition, receipt, sequence, history
and audit privileges. Other writers to the annual leaf can briefly wait.
Drain old writers before rollout.

## History and recovery

`cvm_fi_diario_revision` records the observed edition, predecessor, URL,
ZIP and member hashes, parser version, counts and projection hash.
`cvm_fi_diario_history` keeps each superseded original row including raw
fields and `fetched_at`. A return from edition B to A receives a third
receipt. This distinguishes a new observation from an identical replay.

For a private historical read, `daily_as_of(client, cnpj, period, cutoff)`
uses an offset-aware cutoff. A version becomes visible at observation
and ceases at supersession. Before the first receipt it returns no rows.
Preserved legacy rows cannot establish which historical ZIP was available
when. An HTTP modification time cannot establish publication time either.

Resolve an uncertain commit by inspecting the exact run ID, receipt and
projection before proceeding. Do not replay blindly. After an authorized
change, check every prior image and unchanged row, rebuild the analytical
facts under separate change control and rerun the independent comparison.
The portfolio cutoff selects the bank release and withdrawal. FI monthly
facts and other blocks still use their current definitions. The private
daily history reader does not change that API contract.

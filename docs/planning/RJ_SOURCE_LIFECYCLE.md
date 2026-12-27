# RJ source lifecycle

The owner suspended three sites on 25 December 2026 (#1404, #1506).
The collector first enforced that decision through #1508 on 26 December.
The [incident record](https://github.com/PedroDnT/SILO-BZ/issues/1404#issuecomment-8094679107)
reports 70 sites read, six skipped and no errors. DB Health passed. A green
run says nothing about the current contents of the three excluded sites.

## Dispatch

All dates below refer to Brasília. The start day is inclusive and the end day
exclusive. Keep the record and fill in `ended_on` after approval. A new interval
can start that same day. Overlaps raise before dispatch. Only the collector
makes a website receipt. Its CLI uses one timestamp even across midnight.
`ADAPTERS` retains all 73 parsers. Use `collection_plan(day)` for dispatch.
`SITES` and `KNOWN_DEAD` are compatibility snapshots at import.

| Kind | Collector | Resolver | End |
| --- | --- | --- | --- |
| ACCESS | Skip without HTTP for the three legacy access restrictions | Skip | Dated end and a usable adapter |
| HOLD | Skip without HTTP for the three owner suspensions | Skip | Dated end after human review |
| OUTAGE | Only if separately authorized, try the adapter without writing cases or documents | Skip | Review within 30 days. Alert on an answer or after the deadline until explicitly ended |

There is no OUTAGE entry. For the three HOLD entries, even a healthy fixture
cannot trigger automatic reactivation. The last good reads were 9, 10 and
16 December respectively for FLY, EC and Fator Fiscal. See the [inventory](../reference/DATA_INVENTORY.md)
for the incident evidence. Keep stored cases, document keys and first-seen times.

## Recovery

1. Verify the operator, registration, redirects and robots rules independently,
   especially after a domain expires. Verify the CNJ numbers and document links
   against retained examples before authorizing an end date. A copy can pass a parser.
2. Record the approval in the issue and set the end date in the registry.
   Preserve the old interval. Use a new source key if the domain changes.
3. An active adapter with previous cases must still find cases. For guarded
   sources, losing every link after storing documents fails before either upsert.
   Verify the first completed `ok` and inspect document counts. A skip or failed
   probe never resets the seven-day grace period (#1376).
4. If an active adapter fails again, retain its error and investigate. A new
   suspension requires another decision.

## Historical reads

Run `python -m src.pipeline.rj_lifecycle --as-of 2026-12-25` to inspect completed
receipts through the end of the local day. The query orders ties by receipt id.
The report includes domains with receipts by the cutoff. Replaying a decision
against today's adapters would misstate past observations.

An `ok` is active. A skipped unreachable attempt is in grace. A decision skip is
suspended. An unreachable error is down. Other errors are failing. A gap longer
than two days is unobserved. The first success following non-success marks
recovery. Old receipts retain their original limitations, including successes
that predate the document-loss guard. The internal view
`public.rj_source_observation` shows the latest receipts and current holdings.
Do not use mutable last-seen values or undated HTTP status to reconstruct history.

The SQL test uses synthetic rows and rolls back. There is no client grant,
health threshold change, scheduled probe or Sentinel activation.

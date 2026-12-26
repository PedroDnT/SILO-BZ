# RJ source lifecycle (#1404)

Status: proposed, for review. Evidence date: 2026-12-25. Times are UTC-3.
No source is suspended here, and #1404 stays open.

## 1. Reconciliation

The handoff of 2026-12-25 was written on `1efde616`. `main` is now `24568599`.

| Handoff | Now |
| --- | --- |
| ARZ recovered through #1492 | Confirmed: 3 `ok` runs on 2026-12-25 (04:33, 08:01, 08:30), 12 cases and 389 links per run, 613 links held. Nothing to apply again. |
| 3 of 73 sites fail | Confirmed. They are the only unhealed errors of the last 26 hours. |
| Keep alerts and history until recovery or a human decision | Kept. The three stay in `SITES` and log `error`. |

## 2. The three outages

| | flyrec.com.br | ecconsultoria.com.br | fatorfiscal.com.br |
| --- | --- | --- | --- |
| Last good read | 2026-12-09 04:36 | 2026-12-10 08:30 | 2026-12-16 08:54 |
| Failing since | 2026-12-09 09:27 | 2026-12-11 08:29 | 2026-12-17 04:30 |
| Answer on 2026-12-25 | `robots.txt` HTTP 500, sometimes a timeout | HTTP 525: the CDN cannot complete TLS with the origin | NXDOMAIN |
| Domain registration | active to 2027-03-02 | active to 2027-05-15 | **expired 2026-12-02, `inactive`**, last change 2026-12-16 11:32 |
| Held | 2 cases, 2 links | 1 case, 3 links | 3 cases, 90 links (88 were 200 when checked) |
| Cases no other source lists | 0 | 1 | 3 |
| Official replacement | none found | none found | none found |

- **Replacement search.** Web search, the likely `.adm.br`, `.adv.br` and `.com` names and
  this repo's inventory gave no official new domain. `ecconsultoria.com` resolves, but nothing
  shows who owns it, so it is not used. The archive query for Fator Fiscal failed (archive offline).
- **EC.** The first failure was a 404 on the list page. The 525 came later.
- **Fator Fiscal.** Last good read 2026-12-16 08:54, registry change 11:32, first failed run
  2026-12-17 04:30. The exact stop time is unknown. This fits a lapsed registration, but the
  cause is not confirmed. A third party can register the name later.
- **FLY was already unstable.** It timed out on 2026-10-14, 10-15, 10-16 and 12-08.
- **Our own gap.** No RJ site was read from 2026-10-19 to 2026-12-06 (#877). That period says
  nothing about any site. All three were first read on 2026-10-13, so there is no older history.
- `http_status` is one undated check. It does not show that a link works today.

## 3. Design

**Receipts supply the facts. A dated human decision is the only suspension.**

| State | Rule, from `cvm_ingest_log` | Audit row | Alarm |
| --- | --- | --- | --- |
| `active` | last run `ok` | `ok` | no |
| `grace` | down, 7 days or less since the last `ok` (#1376) | `skipped` | no |
| `down` | no answer or a 5xx, for longer than that or past a review date | `error` | yes |
| `failing` | it answers, but the run failed (4xx, robots, lost cases or links) | `error` | yes |
| `suspended` | the row names a decision | `skipped` | no; an `OUTAGE` one returns after `review_by` |
| `unobserved` | no receipt for 2 days | none | staleness check |

- **Decisions** are entries of `DECISIONS` in `src/fetchers/rj/sites.py`: who, when, why, which
  issue. The list is append-only; `ended_on` ends an entry. Git and review are the audit trail.
  `ACCESS` holds the three existing exclusions, unchanged, with no request sent. Two pull
  requests by agents added them (#953, #1349). Their issues record no owner decision.
  `OUTAGE` needs a `review_by` of 30 days or less. It has no entry today.
- **A suspended site is still tried.** Down: `skipped`, then `error` after `review_by`.
  Answering: `error` with the count of known cases, and nothing is written. It never logs `ok`,
  because an `ok` would restart the 7 days.
- **Recovery of an active site is automatic.** Every run tries it. The first `ok` after a
  failure is `recovered_at`. A page with no case, or with cases but no link, is an `error`
  before any write. The link guard of #1492 is now on for these three sites.
- **History.** Nothing is deleted or re-keyed. A new domain is a new `Site` with its own
  `source`; the old rows keep theirs.
- **Point in time.** `state_at(receipts, as_of)` reads only the receipts up to `as_of`. The row
  holds the decision the run obeyed, so a decision added or dated later changes no past day.
  `first_seen_at` is the day we learned of a link, not its publication date.
  `last_seen_at` is overwritten on each run, so it cannot describe the past.
- **#1376 is unchanged**: 7 days, robots obeyed, `health.yml` not touched.
- `PARSER_VERSION` stays 8: no stored value changes its meaning.

Known limits:

1. A copy of the old site on a re-registered domain, or a redirect to another host, would pass
   as a recovery of an active site. Check the owner by hand when Fator Fiscal answers again.
2. FLY's errors of 2026-12-09 and 12-10 read `failing`, although #1334 shows a robots HTTP 500.
   Rows from before #1376 do not separate that from a real robots bar.
3. `active` repeats the receipt. ARZ logged `ok` with 0 documents on 2026-12-15, before its guard.

## 4. Coverage manifesto and #1489

- `public.rj_coverage` groups the sites, so it cannot show one site's outage.
  `public.rj_source_observation` adds one row per site. It is internal, with no client grant.
- The manifesto rows change in the files of #1504. They are on the branch
  `claude/1404-manifesto-rows`, on top of that pull request.
- Report the held cases as "as of the last good read", never as current coverage.
- **The Sentinel does not change.** #1489 approved the mapping only. A site that is down belongs
  to DB Health, not to a drift ticket. A later Sentinel step can use these cases as fixtures:
  ARZ is drift (the site answers, the layout changed); the other three are outages.

## 5. To record an outage decision

Only after the owner decides, with the issue number:

```python
Decision("<domain>", OUTAGE, date(2027, 1, 4), "#1404", "<reason>", "owner", review_by=date(2027, 2, 3)),
```

DB Health becomes green for that site until `review_by`. The outage itself does not end.

## 6. After a merge

1. The new view exists after the next analytical apply.
2. DB Health stays red for the three sites. That is correct.
3. Close #1404 only with a scheduled `ok` or a recorded decision for each site.

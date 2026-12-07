# Prospective CRI filing trial

The research question is whether a verified certificate-to-filing link finds a material decision affecting a previously disclosed holding earlier than an exact identifier and keyword search on the same docket. The unit of value is a source-verified decision on a specific instrument. Repeated publications of that decision count once. The trial also measures the effort required to verify an alert.

## Frozen cohort and clock

The two previously checked portfolio layouts yielded 66 distinct direct CRIs, 41 from SNCI11 and 25 from JPPA11. The latest eligible Portuguese reports had reference dates of October 30 and September 30, 2026. These are historical disclosures of exposure. Each holding has its printed code, original filing and page. The 30-day window starts at 2026-12-06 18:48:01.779150 UTC inclusive and ends at 2027-01-05 18:48:01.779150 UTC exclusive. These times correspond to 15:48 in Brasília. Fund choice was based on layout availability. Generalization to other managers requires a separate cohort.

There are 62 unambiguous instrument identities, two conflicting register mappings and two printed codes absent from both archives. Exactly 45 of the unambiguous identities have a frozen public certificate catalog match. All 66 remain in the cohort. Code-only cases remain eligible for direct printed-code matches. The frozen byte hashes include the public register responses, PDF originals and the lookup outcomes. [Selection and reproduction](../../research_examples/cri_shadow/selection.md) · [Frozen watchlist](../../research_examples/cri_shadow/watchlist.json)

## Paired comparison

- Acquire the global daily CRI filing register and reconcile pagination. Exclude the exact recurring monthly CRI report type from this event experiment. Preserve original bytes, source URL, filing version, delivery date, receipt time and per-page native text. Surface download failures, unreadable pages and incomplete register data in receipts.
- On every eligible filing, apply the same event terms. The baseline looks for a watchlist code or its validated ISIN in the original text. The graph arm also accepts an exact official certificate label or membership in a frozen certificate catalog. The catalog query must agree with the global docket on the filing and version. A name alone cannot resolve a link. The shared comparison clock gives no speed credit for branch execution order.
- Record a supplemental cheap control alongside the original two arms. It adds exact ISINs already visible in the public register label to the baseline. Split incremental candidates into label matches and cases that required the scoped certificate lookup. This tests what the graph adds beyond reading a free field.
- Queue every candidate plus a reproducible sample of filings missed by both arms, stratified on native-text readability. Review original pages first, including scans. Record the resolution, outcome, meeting date, instrument and page quote. Judge arm outputs only after recording source truth. Distinguish proposals, approved actions, rejections and deferrals. Report the inspected negatives as a sample.
- Score unique verified decisions, single-arm detections, ties, actual paired lead times, wrong ownership attributions, and dated ownership evidence. Keep missing times null. Report human review savings only from matched independent, measured human sessions. Keep unit counts alongside rates. File publication controls cohort eligibility. Observations made during recovery keep their actual time. Report post-window discoveries separately from on-time wins.

A decision found only by the graph merits investigation if its source, dated exposure and incremental route survive review. Before paying to expand, check whether that advantage repeats on independent decisions, or whether paired reviews demonstrate time savings at acceptable attribution quality. If both methods cover the same decisions at similar effort, retain the simpler method. If filings are too few or source review incomplete, report the sample as inconclusive. A sourcing advantage, verification time and willingness to pay are separate questions.

## Operation and recovery

Daily checks are scheduled at approximately 20:00 Brasília from December 7 through January 5. The launch read on December 6 records the start. The workspace runner revisits open days and incomplete earlier reads, locks concurrent runs and timestamps retries. The last run collects through the fixed boundary. Private state holds source bytes, query receipts, comparisons, reviews and the current score; preserve it across checkouts. A successful empty intraday register is still open for subsequent filings. Historical dry runs stay in their own directory.

From the repository root, with the project Python dependencies and Poppler available, refresh an initialized state with:

```sh
python -m src.pipeline.cri_shadow_daily --state /workspace/shared/cri-shadow-trial/state
```

Read `coverage.json`, `review-queue.json` and `scorecard.json` under the state directory. Append reviews using the [review protocol](../reference/CRI_SHADOW_REVIEW.md). To restore, copy the intact state directory (including its frozen inputs, catalog query evidence and content-addressed history) before running the same command. The runner enforces its frozen bounds. A later backfill cannot recreate the time a live observer would have seen a filing. Source access is public. This exercise uses local PDF extraction and exact matching.

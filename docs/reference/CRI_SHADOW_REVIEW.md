# Reviewing the CRI shadow trial

The trial asks whether the document reader finds additional verified decisions on the frozen CRIs or reduces human verification time at comparable accuracy and coverage. Both methods see the same source captures and frozen portfolio. A candidate asks a reviewer to open a filing. One candidate can lead to multiple decisions.

## Work one review

From the repository root, point `STATE` at the same durable trial state used by the daily collector. The named trial is frozen in `research_examples/cri_shadow/watchlist.json`.

```bash
STATE=/workspace/shared/cri-shadow-trial/state
trial=(--trial-id silo-cri-shadow-2026-12 --comparisons "$STATE/comparisons" --reviews "$STATE/reviews" --watchlist research_examples/cri_shadow/watchlist.json)
python -m src.pipeline.cri_shadow_score queue "${trial[@]}"
python -m src.pipeline.cri_shadow_score append "${trial[@]}" --record /path/to/completed-source-review.json
python -m src.pipeline.cri_shadow_score append "${trial[@]}" --record /path/to/completed-paired-review.json
python -m src.pipeline.cri_shadow_score score "${trial[@]}"
```

1. Give the source reviewer only the queue's original URL, frozen instrument list and captured PDF that matches the SHA-256. Read all relevant pages, including scanned pages. Inventory each decided matter for the identified certificate. Use the meeting date and a consistent agenda-item identifier across summary, minutes and corrections. Require an explicit vote outcome or explicit decision to defer. A notice of convocation, proposed term or failure to install an assembly alone supplies no decision. Record page and verbatim quote. A term change authorizing a transfer supplies evidence of authorization. Actual payment requires separate evidence.
2. Freeze that review before showing either arm's results to the source reviewer. Record an empty facts array for a fully examined negative. Give an incomplete review a scope note and revisit after recovery. If a queue record asks to recover an original, obtain the source bytes and capture a new paired receipt before attempting source verification.
3. For every receipt with candidates, give each arm reviewer the same question, source access and scope. Give each reviewer only that arm's supplied evidence. Before revealing the answer, have them independently record the matter, outcome and requested holder facts. For measured human time, use separate people with no prior exposure to that filing or its answer, rotate arm assignments across filings and record actual working intervals with UTC timestamps. Both reviewers may perform the same manual public-source lookups. If either time was unmeasured, use null. Automated processing time and agent review are separate from analyst labor.
4. Have an adjudicator map each arm's answer to the locked original. A match requires correct certificate and evidence that led the reviewer to the specific decided matter. An assembly keyword or title by itself supplies only a candidate. Check each suggested fund against a dated holding disclosure available at detection time. An omitted name in a partial disclosure is unresolved. A wrong-owner verdict requires decisive evidence. Compare the final sourced holder answers for time comparisons that include ownership work.
5. Audit the seeded sample of neither-arm filings the same way, including those needing visual inspection. Report sample completion and unique decisions missed within that sample. Additional manual audits should be identified as such. Source dates and study inclusion come from immutable receipts. Material amendments need their own cited adjudication. Where the same meeting, item and instrument records disagree, resolve the source version before interpreting counts.

## Append-only JSON records

Every record carries `kind`, `trial_id`, numeric FNET `id`, original `sha256`, `reviewer`, `reviewer_role` (`human` or `agent`) and actual ISO `reviewed_at` with offset. A new review has no `supersedes`. A correction names the current digest in `supersedes`. The append command prints the new immutable record path; only content hashes belong in the reviews directory. A corrected source review requires fresh paired adjudications referring to its new digest.

| Record | Required contents |
| --- | --- |
| `source` | `blinded: true`, `complete`, explanatory `notes`, and `facts`. Each fact has `cetip`, `meeting_date` (YYYY-MM-DD), stable `motion`, `outcome` (approved, rejected or deferred), `page` (one-based), verbatim `quote`, and `source_url` matching the captured original. |
| `pair` | `comparison_sha256`, `truth_sha256`, `timing_task` (decision_only or decision_and_owners) and `arms` with keys `baseline` and `silo`. |
| Each arm | `reviewer`, `role` (human or agent), `started_at` and `finished_at` (both ISO instants with offset, or both null), arrays `matches` and `owner_checks`. A match names zero-based `fact` and `candidate` indices and gives a `reason`. Empty arrays explicitly report no confirmed matches or completed checks. |
| Owner check | Zero-based `candidate`, full 14-digit `fund_cnpj` string and `verdict` (supported, contradicted or unverified). Decisive verdicts additionally require `source_url`, `page`, `quote`, holdings date `as_of`, and actual `evidence_published_at` with offset. |
| Completed owner lookup | Each arm may record `verified_owner_answers` as an array of `cetip`, `fund_cnpj`, `source_url`, `page`, `quote`, `as_of` and `evidence_published_at`. Matching nonempty answers from both reviewers and supported proposed owners are required for a comparable decision_and_owners timing. |

The receipts retain every revision. Concurrent corrections must name the latest review head. `queue` hides candidate origin from the person reading the original. A source reviewer can store one review for the same filing and binary across repeated snapshots. Paired verdicts are attached to the specific detection receipt.

## Read the score

Count one verified decision per CETIP, meeting date and matter. Aggregate repeated captures of the same PDF and disclose duplicate filings separately. Lead measures the baseline's first verified receipt time minus SILO's for the same decision. A positive interval favors SILO. Simultaneous receipts tie. Earlier open reviews for the same instrument censor lead. Publication dates are separately visible. Only detections made before the frozen closing instant earn prospective credit. Later adjudication can establish the correctness of a recorded on-time detection. Catch-up counts show what each arm first found after close on filings published during the window. Historical replay and filing dates outside the prospective window stay outside these counts.

Use all observation days, including empty days, and the docket and membership completeness fields. Report reviewed candidate coverage, false positives, wrong or unresolved holder claims, unresolved earlier receipts, and the audited neither sample alongside any method comparison. Reviewed candidate relevance and sampled misses have different denominators. Null time or lead means that no comparable measurement exists. Agent reviews can establish sourced facts, while labor measurements require comparable, independently timed human pairs. This study measures discovery and review economics. Portfolio economics require separate evidence from a real workflow.

For each verified SILO-only decision, the supplemental public-label control reports whether a free register-label or body lookup surfaced its CETIP on an on-time adjudicated filing covering that matter. The three counts distinguish surfaced, absent on reviewed filings with controls, and unknown control evidence in older receipts. Missing control data or unreviewed filings cannot establish exclusivity. This control measures that lookup's ability to find a filing, rather than independently verifying a vote or measuring reviewer effort.

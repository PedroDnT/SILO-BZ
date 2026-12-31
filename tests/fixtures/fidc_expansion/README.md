# FIDC V / VII / IX / X_5 input fixtures (#1524)

**Synthetic rows only**. The four CSVs preserve the exact current-month headers
observed on 27 December 2026 BRT. The names, identifiers and numeric values
are artificial test tokens, not identified funds or estimates of actual
positions. Do not import any fixture into routine ingestion or research data.

The source audit is a separate aggregate-only receipt for the November 2026
archive and dictionary. It pins the member names, field counts and SHA-256
hashes. These hashes identify the observed artifacts, not filing availability
in November. No historical archive or universe completeness is established.
The current source candidate key (fund/class type, filed identifier,
reference date) is unique in these four members; the sets agree for this
archive only. Do not use the display name as a key.

## Evidence and semantic guardrails

- V: maturity, arrears and early-settlement bands. All 4,613 rows reconcile
  separately by the three totals vs ten sub-buckets. Neither tab VI nor its
  published delinquency total is changed; the population relationship must
  be proved before any cross-tab summation.
- VII: separate quantities, monetary amounts and book values. 19 absent
  book values in the repurchase column are not reported zeros. Use a
  compatible outstanding denominator for ratios; missing/zero denominator
  remains unknown.
- IX: dictionary calls the triplets acquisition **discount rates**, with
  weighted means, not prices. Preserve filed scale; annualization or yield
  interpretation would need separate evidence. 150 of the 110,712
  triplets violate min <= mean <= max; retain raw evidence, flag invalid
  analytical triplets rather than sort, clip or fabricate them.
- X_5: dictionary uses "up to" maturity labels but 2,017 of 4,613 actual rows
  are nonmonotonic if read as cumulative bands. Do not force monotonicity,
  sum bands or compute 30/90-day coverage without confirming incremental
  versus cumulative semantics. Preserve values and unknown interpretation.

The tests exercise the existing ZIP extractor on true member names and
synthetic sibling data, and verify fixture expectations. They do **not**
claim implementation of the new member config, parser, storage, replay,
PIT, quantitative signal, or API. A future selector must also reject
non-exact prefixed basenames rather than rely on substring matching.

## Integration gate for #1501

The draft adds a per-distinct-payload revision table with uniqueness on
(source_table, cnpj, period, natural_key_extra, payload_sha256).
That identity cannot, on its own, represent the last A in A -> B -> A.
A future revision implementation needs a separate observation/event
identity with atomic complete-member receipt and cutoff semantics, including
simultaneous versions, incomplete archive and corrected/retracted records.
Migration numbers 94/95 are already occupied on main; re-number only in an
agreed implementation against latest main. Do not edit old migrations or
modify the existing FIDC reader until the overlapping draft is reconciled.
The current main uses different ingestion/header contracts, v2 registry and
SDK artifacts; port changes selectively rather than merge the archival
wedge wholesale. No historic version evidence is inferred from today's
rolling CSV.

## Historical header transition — independent January 2013 probe

The 2013 yearly HIST archive was downloaded read-only. Its January member
headers use `CNPJ_FUNDO` (no `TP_FUNDO_CLASSE`); the remaining metric columns
match the November 2026 headers in order for each tab. The respective member
counts are V 323, VII 412, IX 357, X_5 326, with unique candidate keys per
member, but only 299 common keys out of 412 in their union. Missing member
coverage must be represented as unknown, not zero or silently lost through
an inner join. The five new historical fixture files contain synthetic
records plus aggregate receipt only. This spot check does not verify every
history month, authorize a backfill, or establish PIT publication history.

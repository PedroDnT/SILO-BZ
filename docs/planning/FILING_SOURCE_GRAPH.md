# Filing evidence for structured credit

An analyst should be able to open a series, see which filing reported a position, read the exact decision language, and find the original act behind the report. The first release is a local replay and review tool. Coverage and interpretation are separate questions.

## Implemented pilot

Capture a bounded register batch and its original PDFs. The file receipts retain delivery and observation times, register metadata, source URLs and content hashes. The graph links filing → page → literal CETIP code → filed certificate → dated corporate debtor or assignor. A fund filter edge records the register query that returned the document. The SNCI11 and JPPA11 holdings readers preserve the reported NAV column and cite the page period when present. Other layouts yield literal mentions. Multiple codes can identify distinct series in the same certificate. Corporate roles attach at certificate level.

Scans with no native text, a readable page with no codes, ambiguous registry matches and failed downloads each leave different evidence. An unrecognized layout can still contain positions. Model or analyst proposals live in a separate review queue. A quotation establishes what a report says. The original minutes, signatures and terms may establish different facts.

Run from the repository with its Python dependencies and Poppler's `pdftotext` on PATH. Both public captures print the path to an immutable JSON receipt. A delivery-day capture needs no database credentials.

```sh
DOCS=$(python -m src.pipeline.capture_filing_evidence --public-day 2026-10-23 --ids 1358111 --output ./captures/fnet)
CRI=$(python -m src.pipeline.capture_cri_registry --year 2026 --output ./captures/cri)
GRAPH=$(python -m src.pipeline.filing_source_graph build --manifest "$DOCS" --registry-receipt "$CRI" --output-dir ./captures/graphs)
python -m src.pipeline.filing_source_graph lookup --graph "$GRAPH" --code 25L3104624
python -m src.pipeline.filing_certificate_sources --graph "$GRAPH" --code 25L3104624 --capture-ids 1325935,1326460 --output ./captures/primary
```

The certificate command follows the registry evidence to a unique public certificate listing. It records all listed filings and can retrieve selected originals. Omit `--capture-ids` to discover document IDs first.

Use `--ids` without `--public-day` for the warehouse register with its stored fund filter evidence. Use a day without IDs for discovery by filing type. Inspect the discovery counts, rejected rows, remaining IDs and per-body status before advancing the cursor. Retain both the report and the registry receipt. A plain `--registry path/to/archive.zip` permits an offline replay with unknown registry acquisition time. A new download today cannot reconstruct what the registry looked like last year.

## Sequence to production

| Gate | Build | Evidence required to advance |
| --- | --- | --- |
| 1. Populate the evidence set | Sample delivery windows before keyword filtering. Include managers with different layouts, routine reports, amendments, mirrors, scanned pages and unreadable bodies. Designate the latest months and entire managers as held out. | A reconciled register denominator for each day and source type, including failures. Every accepted fact must reopen at its source page or registry row. |
| 2. Recover more series and primary acts | Prioritize signed assembly minutes and official machine-readable holdings annexes. Use a bounded layout/OCR worker only when native extraction fails or misses a table. Follow explicit references to retrieve an original act. Store page crops, OCR engine and version, spans and input hashes. | Each added layout passes a blind row-and-column comparison on a separate filing. An OCR substitution or alias alone cannot produce an exact identity. Compare two reports citing one act and two separate series sharing an alias. |
| 3. Extract decisions and obligations | A specialist proposes subject, decision, polarity, effective date, due date and exact passage. A separate reviewer checks party role, third-party events, conditions, amendments and source authority. Keep reported, proposed, approved, waived, due and fulfilled distinct. | Blind reviewers label both accepted and missed facts. Evaluate per relationship against rules alone, then rules plus one model, then a verifier. Promote a relation only when its measured precision, recall, review cost and abstention justify it. |
| 4. Operate continuously | Use the existing register as queue input. Store immutable originals and page artifacts in object storage. Postgres holds naturally keyed observations, evidence links, review decisions and a read-only projection. Key extraction jobs by body hash, parser version and schema version. Bound concurrency per source, lease jobs, retry with backoff and retain exhausted failures for replay. | Archive checksum matches on replay. Retries do not duplicate facts. Same-ID byte changes, superseded filings and model upgrades produce distinct observations. One auditable ingest record per production slice. |
| 5. Serve the desk | The first view takes a series or corporate CNPJ and shows exposure observations, dated decisions, open obligations and conflicting evidence. Notifications follow approved facts and link to the original. | On unseen public cases, measure the time to identify the affected series, decision and next obligation using ordinary search and the graph. In a design-partner session, record whether the result changed a real diligence step. |

For historical evaluation, retain filing reference period, event date, filing delivery, first successful capture, reviewer acceptance and registry snapshot acquisition as distinct fields. Any desk-visible timeline uses only evidence available by the cutoff. Keep revisions and corrections addressable. A missed deadline is an open question until a later source establishes the outcome.

## Promotion and economic test

Build the evaluation sample from the register. Stratify by manager, filing category, month, extraction method and cases where no event occurred. Withhold whole managers and later months. Independently label the pages before showing reviewers system output. Report exact-series accuracy, wrong polarity and party-role counts, citation precision, missed material events, unresolved rates, reviewer minutes and costs per verified fact. Report denominators for each relationship. A duplicate translation is one underlying event.

As an initial operating policy, manually review all decision and deadline proposals. To consider automation for one relation, target at least 150 independently sampled accepted facts with zero material mislinks and adequate recall on an independently labeled filing sample. Under an independent binomial model, zero errors in 150 gives a one-sided 95% upper error bound of about 2%. Manager and template clustering reduces that assurance. Keep rare relations in review and assess them separately.

Compare minutes saved per question and incremental compute plus review cost. Compare discovery latency to the earliest public primary act and the team's current alert timestamp. Willingness to pay requires a buyer test. A larger graph or a plausible historical anecdote cannot answer either question.

## Measured examples

On the October 23, 2026 delivery day the public register returned 557 filings. The run captured all 27 classified as manager reports. Across 475 pages, 473 yielded native text. The reader found 194 distinct CETIP-shaped codes and the captured annual registry uniquely resolved 173. Seventeen were ambiguous, two had incomplete evidence and two had no match. The initial adapter extracted 39 holdings from one report. Adding the JPPA11 table brought that to 64 rows across two reports. Another 306 code occurrences remain mentions. Of the 144 distinct certificates reached through resolved codes, 70 had at least one valid filed corporate debtor in the captured annual member. The delivery day was chosen from a known case. These counts measure extraction coverage and do not estimate precision or market share.

Before testing the JPPA11 adapter on the prior month's amended report, a separate reviewer transcribed every CRI code, NAV weight and PDF page from its three holdings tables. All 25 tuples matched the frozen parser, with zero extra rows. Appendix mentions stayed separate. This tests a new month of the same layout. The register and printed report use different fund names. [Held-out report, pp. 17–19](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=1316214#page=17)

Across three monthly reports the same page-11 line identifies CETIP `25L3104624` at 5.84%, 5.89% and 5.97% of NAV. The certificate is `BRRBRACIR168`. The party member records CNPJ `39.493.510/0001-83` as debtor and assignor at four reference dates. The middle report describes waiver of early maturity and a reserve replenishment deadline. A validated proposal points to the exact Portuguese text on page 5. The proposal has no automatic cross-page instrument association. The certificate register supplies a direct route to the primary act. [August report](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=1331275) · [September report](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=1358111) · [October report](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=1392010) · [CRI registry](https://dados.cvm.gov.br/dados/SECURIT/DOC/INF_MENSAL_CRI/DADOS/inf_mensal_cri_2026.zip)

A lookup of that exact ISIN returned one catalog entry and 28 certificate filings. The September 22 assembly summary identifies the CETIP and debtor CNPJ on page 1, records the vote to waive early maturity, and sets the replenishment deadline on page 2. The issuer filed the summary at 15:49 Brasília time on September 22. The full minutes followed at 11:32 on September 23. The summary preceded the October 23 manager filing by 31 calendar days. This observed interval compares two public documents. It does not measure lead time over a commercial alert. The ordinary day search for funds missed both certificate filings. [Issuer summary](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=1325935) · [Full minutes](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=1326460)

To check proposed event fields, provide the graph digest, page and review-passage line range, an outcome, and literal field spans. The validator checks offsets and anchor identity. It emits a separate queue and returns a nonzero exit code if a proposal is rejected. Human review covers semantic accuracy, instrument identity, source authority and duplicate events.

```sh
python -m src.pipeline.filing_event_proposals --graph "$GRAPH" --proposals proposals.json --output-dir ./captures/review
```

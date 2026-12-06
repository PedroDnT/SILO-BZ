# Filing reader benchmark

Use this experiment to choose a reader for Brazilian credit filings. It runs against local copies of public PDFs. Candidate relationships retain their filing, page, source passage or table-cell evidence. The runner has no production write path.

## Corpus and reference

The development set contains 27 manager reports delivered on 23 October 2026. Calibration uses one of these reports (1358111) and one earlier decision summary (1325935). The holdout consists of 12 reports and 12 assembly filings delivered on 23–27 November 2026. Freeze the selection before opening the documents. The register selector excludes development report labels, four known fund families and the OPEA register prefix. At least one register alias hid a real issuer overlap. November filing 1393286 is registered as RBCAPITALRES. Its first page prints the same issuer CNPJ as calibration filing 1325935, 02.773.542/0001-22. Source-dated CNPJs established ten issuer-disjoint assemblies, one overlapping issuer and one unresolved case. None of the 12 held-out reports can be certified as manager-disjoint against all 27 development reports. The current registry identifies five overlapping manager assignments. It cannot establish those assignments at filing date. Keep amendment and adverse-vote examples discovered through targeted search in a separate challenge set.

Two independent agent reviewers label the original physical pages. An adjudicator resolves differences against the PDF and records unresolved tasks as partial. Freeze the reference before scoring a reader. Label direct positions, look-through holdings, narrative mentions and proposed versus adopted decisions separately. A printed allocation percentage needs a proven denominator before it can enter the NAV field. An unfamiliar instrument without a code still counts as a holding when the source identifies its role. An agent-reviewed reference supports an engineering comparison. Desk publication requires separate validation.

## Replay

Unpack the private benchmark archive, run its `materialize.py` and set `RUN` to the resulting `replay/` directory. This verifies all expected hashes and writes source-only manifests with paths for the current computer. Install Poppler and the repository Python requirements. Install the optional extraction engine with `pip install -r requirements-extract.txt`. Keep the optional OCR environment separate using `pip install -r requirements-benchmark-ocr.txt`. The initial OCR run downloads model weights. Subsequent runs use cached weights and page-level results. The benchmark accepts the immutable capture format for native readers and a source-only document manifest for model comparisons.

```sh
python -m scripts.benchmark_filing_corpus --output "$RUN/corpus"
python -m src.parsers.benchmark_holdings --manifest "$RUN/corpus/holdout.json" \
  --out-dir "$RUN/holdout-tables" --cache "$RUN/reader-cache" \
  --ocr-python "$OCR_PYTHON" --max-ocr-pages 6
```

The first command captures a new date-bounded register snapshot. For the frozen cohort, use the materialized `$RUN/holdout.json` directly. Run `python -m scripts.benchmark_filing_ocr_routes --manifest "$RUN/holdout.json" --out-dir "$RUN/full-route" --cache "$RUN/reader-cache" --ocr-python "$OCR_PYTHON"` for every routed table or scan and every prespecified skipped-page audit. Audit-only rows stay separate from the selective result. Set the OCR page allowance to the number intended for a bounded pilot. Inspect the route and completion counts alongside the results. A successful native pass can leave an image table unread on a page that also contains text.

For semantic routing, install `onnxruntime==1.23.2 tokenizers==0.22.1 numpy==2.2.6` alongside the repository dependencies. Download `tokenizer.json` and `onnx/model_quint8_avx2.onnx` from the pinned revision below and place both in `$WEIGHTS` using their basenames. The router checks both SHA-256 values. Three Portuguese queries retrieve pages about positions, votes and credit events. The runner adds adjacent pages, a seeded audit of skipped report pages and every assembly page. Whole-document vision receives every page image. [Model snapshot](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/e8f8c211226b894fcb81acc59f3b34ba3efd5f42)

```sh
for phase in calibration holdout; do
  python -m src.pipeline.filing_semantic_routes --corpus "$RUN/$phase.json" \
    --weights "$WEIGHTS" --cache "$RUN/embedding-cache" --output "$RUN/routes-$phase.json" || exit 1
  python -m src.pipeline.filing_prose_ocr --manifest "$RUN/$phase.json" --output "$RUN/prose-$phase.json" || exit 1
  python -m src.pipeline.run_filing_reader_benchmark --phase "$phase" --corpus "$RUN/$phase.json" \
    --semantic-routes "$RUN/routes-$phase.json" --prose-ocr "$RUN/prose-$phase.json" --ledger-dir "$RUN/meter" --output "$RUN/models" --per-type 12 --offline || exit 1
done
```

The prose OCR supplement uses Portuguese Tesseract on physical pages with no native text. It records the rendered page, word boxes, confidence and original TSV. Provide `--traineddata` to supply a local copy of the pinned Portuguese model. OCR-backed citations require visual verification. Omit `--prose-ocr` and choose a separate output directory to run the native-only comparison.

The model arms are Astra structured extraction from routed text, Astra with whole-document images, Luna with LangExtract, and Luna Decisions on independently located motions. Decisions answers a fixed-choice question for a supplied motion. Its evaluation depends on whether the inexpensive motion detector found the motion and whether the supplied passage supports the vote. LangExtract aligns literal spans to the document. A citation still needs to establish the asserted role and outcome.

For paid execution, configure `OPENAI_API_KEY` in the job's secret environment. Run the same model commands in calibration-then-holdout order without `--offline`, using the same ledger and selected document count. The runner checks whether the matched request set fits the budget before submitting inference. Reservations and results share a durable SQLite database. Reservations survive ambiguous transport failures. The standard short-context price table reserves up to the maximum cache-write price and output-token limit. Reported spend uses provider token counts and the conservative cache-write rate. Treat it as a budget estimate until reconciled to an invoice. If a provider rejects authentication or a calibration arm fails, retain the error receipt and withhold that comparison.

For a separate assembly-only or report-only comparison, add `--document-type assembly` or `--document-type report` to both phases, choose a fresh output directory and keep the same budget ledger. Inference reads default to 600 seconds. `FILING_BENCHMARK_READ_TIMEOUT_SECONDS` overrides this timeout. A previously timed-out request retains its reservation and is protected against replay.

The optional `--allow-visual-review-calibration` diagnostic admits an Astra vision call to cost estimation when the provider completed the request, every planned page was supplied, no item was rejected and the remaining partial status comes from visually grounded citations. The runner checks the cached response against the prediction file and ledger. Those predictions remain partial and retain the original review flags during scoring.

## Scoring

```sh
python -m src.pipeline.filing_benchmark_score --holdout "$RUN/holdout.json" \
  --reference "$RUN/reference.jsonl" --predictions "$PREDICTIONS" \
  --scope holdings --type report --output "$RUN/score.json"
```

Use `--scope decisions --type assembly` for assembly outcomes. Record exact numerators and denominators, whole-report completeness, unidentified rows and evidence grounding. Report known observations on partial reference tasks separately. Decision lexical matching can penalize an accurate paraphrase. A mechanically matching quote alone cannot certify the meaning of a vote. Use the filing-level bootstrap for row precision and recall and the Wilson interval for whole-filing recovery. In the bootstrap, the denominator can be zero for a method that returns few rows. The result gives the number of defined draws for each metric. Run `python -m scripts.audit_filing_reader_routes --plan "$RUN/models/holdout/plan.json" --reference "$RUN/reference.jsonl" --output "$RUN/route-audit.json"` to see reference claims on skipped, audited or textless pages. The proposed targets of 95% material-event recall and 99% precision for published claims require population-relevant testing and sufficient sample sizes. Measure reviewer labor and publication-to-alert latency in a timed operational pilot.

## December 2026 run

The 12 later reports contained 263 adjudicated direct holdings. Templates extracted zero. Native geometry returned 74 rows and matched 40, for 54.1% precision and 15.2% recall. No report had every holding recovered. The selective table OCR run processed all 59 prespecified pages, found 35 tables and added zero qualifying rows. Median time per OCR page was 22.62 seconds. Thirty-two of the 34 false positives were master positions attributed to a feeder. For the next reader iteration, require evidence that the reporting fund directly holds the asset, and account for each visible table row even when NAV or an identifier is absent. [Feeder disclosure, p. 7](https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id=1391980#page=7)

The 12 later assembly documents contain 21 adjudicated motions, including three decisions in a six-page scan. Portuguese OCR produced 2,064 word records for that scan. Vote accuracy requires a separate measurement. The first paid preflight returned HTTP 401. A later environment credential authenticated both models. The original 20-page report timed out in both Astra modes. An additional report calibration used the median of the 27 development documents, ordered by page count and filing ID. The November holdout and its answers remained frozen. Assembly comparisons used the original calibration assembly. Luna LangExtract failed calibration on literal alignment. In the calibration assembly just four of its 22 proposed fields aligned exactly. The two agent reviews, adjudication, frozen input plans, score files, page receipts and source PDFs are in the private replay bundle.

Across the 12 held-out reports Astra text matched 100 of 263 holdings in 187 proposals ($4.43). Whole-document vision matched 136 in 210 proposals ($10.87). Vision’s 36 additional matches all came from one image table. Both methods attributed 33 master positions to the feeder. Only one visual result recovered the complete filing with no extra rows. On assemblies, Astra text and vision each matched 16 of 21 recorded motions on a unique native clause and disposition. Decisions matched 15 with 45 candidates. Only 18 reference motions had a native clause suitable for this test. The 93 holdout requests cost an estimated $19.79. Completed calibration requests brought total metered estimated spend to $20.90, with $2.74 reserved for the original two timeouts.

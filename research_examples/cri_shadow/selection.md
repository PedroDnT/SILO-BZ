# Prospective CRI watchlist

Before collecting prospective events, we chose the two fund CNPJs whose Portuguese portfolio layouts had already been verified. The cohort measures a document-linking workflow on those two layouts. The funds were not sampled to represent the FII market. The funding vehicle is the FNET register's exact `cnpjFundo` request key. These registers routinely return null in the per-row CNPJ field.

For each full, count-reconciled fund history, we retained the active Portuguese `Relatório Gerencial` with the latest reporting date. Within that date we chose the highest active version, then the latest delivery time. A tie fails review. Delivery uses São Paulo local time. A structured monthly return, an English translation and a corporate announcement each have a distinct register type. Holdings are as reported for the selected period, with no assumption of continued ownership on the date of a later event.

| Selection | FNET ID | Reporting date | Physical pages | Direct CRI rows |
| --- | ---: | --- | --- | ---: |
| SNCI11 · 41.076.710/0001-82 | 1392010 | 2026-10-30 | 11–12 | 41 |
| JPPA11 · 30.982.880/0001-00 | 1358294 | 2026-09-30 | 14–16 | 25 |

The review file lists every printed direct-position code in table order and binds the table to the PDF digest. Two Rede Duque rows in the SNCI portfolio lack the CRI label required by the native reader. Their printed codes and NAV percentages were checked against the table and each maps to the official CRI register. The repo collateral schedule repeats those two securities and Esatas. FII and fixed-income fund units, summaries, appendices and repo collateral are itemized in the exclusions. All 66 direct rows have a printed security code.

The yearly CVM class file supplies the issuer (securitizer), certificate, class, series and validated security ISIN. A certificate identifier may span multiple security ISINs. We abstain when the current archive supplies incompatible series, even where both alternatives share an ISIN. We check missing current-year CETIP codes against the previous year and retain the printed code when neither contains it. Each retained mapping cites the archive, source member, one-based data record, period and filing version. The register date identifies the filed period. The receipt separately establishes when the entire archive was observed.

The SHA-bound source pack contains the exact CNPJ queries, PDF originals and both yearly archive receipts. Replay verifies the same register, security rows, NAV cells and complete watchlist bytes.

```sh
python -m src.pipeline.cri_shadow_freeze replay --evidence /workspace/shared/cri-shadow-trial/freeze-evidence --watchlist research_examples/cri_shadow/watchlist.json
```

For a new exercise acquire a fresh directory with `capture --evidence PATH`, review the newly selected PDF bytes, place the completed exact-ISIN catalog snapshot in `PATH/catalog/`, and use `freeze --evidence PATH --review REVIEW --watchlist NEW_PATH`. A published target cannot be overwritten. The trial window is half-open and lasts exactly 30 days.

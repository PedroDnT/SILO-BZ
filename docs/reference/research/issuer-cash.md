# Confirming a distribution while full history is late

On 2026-12-28 the full cash history for PETR4 stopped at 2026-08-21.
The listing carried four later payments under the preferred-share ISIN
`BRPETRACNPR6`. The three company notices below corroborate their terms.
The amounts are gross reais per share at declaration. Interest accrual and
withholding at payment are outside this series.

| Last entitled | Ex session | Declared payment date | Type | Gross | Ex close |
| --- | --- | --- | --- | ---: | ---: |
| 2026-12-07 | 2026-12-08 | 2026-12-23 | Dividend | 1.21035949 | 40.59 |
| 2026-12-21 | 2026-12-22 | 2027-02-22 | Interest on equity | 0.59366387 | 40.80 |
| 2026-12-21 | 2026-12-22 | 2027-03-22 | Interest on equity | 0.23172427 | 40.80 |
| 2026-12-21 | 2026-12-22 | 2027-03-22 | Dividend | 0.36193960 | 40.80 |

## Evidence

Each document is version 1. Page 1 applies to both ordinary and preferred
shares. Use the Brazilian trading dates. The issuer gives other dates for
depositary receipts. The ISIN and prices come from the listing and the tape.

| Filed | Evidence | Download number | SHA-256 of the linked file |
| --- | --- | ---: | --- |
| 2026-11-10 | [December 21 entitlement and installment dates](https://www.rad.cvm.gov.br/ENETCONSULTA/frmDownloadDocumento.aspx?CodigoInstituicao=1&Tela=99&descTipo=IPE&numProtocolo=1587545&numSequencia=1112251&numVersao=1) | 1587545 | `6190d10efc4e7d37b8a45bcfa78eb50e8efaa1bfec8a8bda0c0315cab3972aff` |
| 2026-11-23 | [Extraordinary dividend and December 7 entitlement](https://www.rad.cvm.gov.br/ENETCONSULTA/frmDownloadDocumento.aspx?CodigoInstituicao=1&Tela=99&descTipo=IPE&numProtocolo=1592677&numSequencia=1117383&numVersao=1) | 1592677 | `cf6674026d95229fa257566a9bc255994d513ad9830ec151832ae8a85d646666` |
| 2026-12-10 | [February payment and March breakdown](https://www.rad.cvm.gov.br/ENETCONSULTA/frmDownloadDocumento.aspx?CodigoInstituicao=1&Tela=99&descTipo=IPE&numProtocolo=1599431&numSequencia=1124137&numVersao=1) | 1599431 | `db4faa11344994af4834fc3e191e4106bde2c3a69962a1af3a9839a58be6bc05` |

The March components sum to 0.59366387. Together with February they equal
the originally declared 1.18732774. Reinvestment follows the existing
per-distribution rule. Each component enters once on its ex session.

## Reconciliation

[File 18](../../../src/store/analytical/18_cash_review.sql) holds the reviewed
terms. Its refresh checks the filing index, including the delivery protocol,
issuer, edition and download identifiers. A reviewer checks the linked PDFs
and records their checksums when adding evidence. Refreshes use the stored
index and do not download PDFs.

Each action needs an exact set of payment dates and amounts in the supplement.
Two identical publications count once. Different payment dates remain separate.
The last entitled and first ex prints must be unambiguous, positive, in reais
per share and for the same ticker, ISIN and class. The existing full-history
coverage requirement still applies.

[File 22](../../../src/store/analytical/22_b3_tape_matviews.sql) refreshes the
review and underlying events together. Once the full history supplies the
same amounts with the same multiplicities it takes over. Partial or conflicting
history, missing evidence, and an unconfirmed price keep the level null.
No raw event or quote is inserted by the review.

The [SQL regression](../../../tests/sql/issuer_cash_behaviour.sql) covers the
transition and failure cases. An independent replay through 2026-12-23 matched
all 1,987 closes and total-return levels at six decimals. A later ex session
can change earlier levels, so compare like-for-like anchors.

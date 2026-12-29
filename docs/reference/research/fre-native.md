# When an annual export omits a section

The [21 matched editions](fre-native-2026.csv) explain the December 2026 failures in [#1532](https://github.com/PedroDnT/SILO-BZ/issues/1532) and [#1533](https://github.com/PedroDnT/SILO-BZ/issues/1533). Each row gives the company, reference date, edition numbers and SHA-256 of each original XML file. The [annual export](https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_2026.zip) published on December 27 had SHA-256 `0d7737a865a7492fc7396cfe17483c619c517138d2bba3eb9d619c73b4849f37`. The publisher replaces this ZIP.

| Section | Missing editions | What the later filings contain |
| --- | ---: | --- |
| Security holders | 19 | 25 rows. Counts changed in 163207 and 163230. Thousands separators account for the apparent change in 163279. |
| Foreign markets | 1 | The listing remains in 163211. |
| Shareholder classes | 1 | The two class rows in 162355 disappeared in 163203. Both submissions have 32 parent positions. |

The old filings match the stored holder count triples, the share quantities and the foreign listing. The comparison uses the original submissions and the retained database rows. The previous annual ZIP was unavailable. The inventory records source evidence and does not control ingestion.

## How to check a gap

Look up the old and new `ID_DOC` in the same annual index. Match the company, registration code and reference date. The highest published version must be unique and present in the capital file. Download each submission using the official index link over HTTPS and hash the FRE XML member, excluding the ZIP wrapper. Match the filename, company, registration, version and reference date inside the XML.

Migration 121 stores verified sections separately in `cvm_fre_native_section`. Source codes, repeated rows and ordering survive. The export has human-readable labels and can order securities differently. Use `dt_receb` for publication and `fetched_at` for when SILO observed the evidence. The annual archive and XML hashes distinguish revisions. The native record supplements a gap only. Never add its counts to an export covering the same edition.

A damaged CSV, an ambiguous successor or an unavailable submission still fails the slice. Existing versions stay in place. A verified empty class section requires actual parent positions. A failed evidence write rolls back all sections in that slice and the audit records how many CSV rows committed.

To roll back, revert the reader and retain the private evidence table. The normal missing-document alert then applies to every unresolved gap.

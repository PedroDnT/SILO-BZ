# FII tenant sectors and rental contracts · 2025 archive

Checked 29 December 2026, Brasília. Part of #1513 and #1525. The archive years
2019, 2024, 2025 and 2026 were parsed. Only 2025 was loaded, locally. Base `df4633f5`.

| Track | State |
| --- | --- |
| Implemented | Reader, schema (migration 123), one-year selector, health check, internal SQL readers |
| Schema applied | Disposable PostgreSQL 16.16 only |
| Loaded | 2025 locally: 38,934 rows accepted and stored, none rejected |
| Served | No. See [Why this is not in schema `api`](#why-this-is-not-in-schema-api) |
| Point in time | Cutoffs tested on synthetic revisions. The time each version was first public is unknown |
| Production | Not touched. Approval stays in #1527 |

## Source

Each yearly ZIP holds one `..._imovel_renda_acabado_inquilino_<year>.csv` and one
`..._imovel_renda_acabado_contrato_<year>.csv`. The text is Latin-1, separated by
semicolons, with no quoting: a quotation mark is part of a name. The identifier
header is `CNPJ_Fundo` in 2019 and `CNPJ_Fundo_Classe` from 2024. The members
do not say if an identifier is a fund or a class.

| Archive | ZIP bytes | ZIP SHA-256 | Tenant rows | Contract rows | Filings | Rejected |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| 2019 | 978,416 | `533551809790a518b2948993088aeaa249c5ddca741606293a253c98602db2fe` | 12,990 | 2,961 | 967 | 0 |
| 2024 | 2,276,887 | `11673bc019d71eb5ed2f10a8011d8148101ebc36bb17dbcabebd50efca66db89` | 26,033 | 6,599 | 1,901 | 0 |
| 2025 | 2,557,088 | `8ededfd38c8520a0f1db479080ce6e83d74471d861c25ab986b593afdd811811` | 31,335 | 7,599 | 2,188 | 0 |
| 2026 | 2,207,783 | `7da4019cd15f285e1ce58b94cabc38ef83fc86e5c612061e64a00e57f09a0cfe` | 28,070 | 6,353 | 1,846 | 0 |

2025 members: tenant 2,068,682 bytes,
`64beb7395ffb89a02936469c054ab5d08ef3d91e1cdf6730734fe732f15afe36`. Contract
708,649 bytes, `3e93d38b903f6acc45eb45b9d8cd8ad683e47a6a0b26cdfd04b7ac0950807eca`.
Dictionary ZIP: `dfab2ea5b2ec706b30a8cce92dc4b564a95930de4f7518561ed79a166cefacff`.

| 2025 reference date | Tenant rows | Contract rows |
| --- | ---: | ---: |
| 31 March | 6,943 | 1,893 |
| 30 June | 8,178 | 1,915 |
| 1 September (as filed) | 1 | 1 |
| 30 September | 7,332 | 1,789 |
| 31 December | 8,881 | 2,001 |
| **Total** | **31,335** | **7,599** |

**First period and completeness are 2 different facts.** The first reference date
found is 29 March 2019. 2019 is the owner's start (#1514). The count of filings
that should exist is unknown. In 2025, 1,901 filings have both members, 11 have
tenants only and 276 have contracts only. An absent member is not evidence of no
tenant or no contract.

## Versions and late reports

Each archive holds one version per filing, the latest. The version never
disagrees between the 2 members. An earlier version is lost unless it was observed.
The source has no line or property identifier. In 2025, 604 tenant lines and 252
contract lines repeat an earlier line in full. All are kept, by ordinal. A row
hash is a digest of content and never an identity.

The register of the same report gives a delivery date. In the 2025 archive, 3,294
reports arrived in 2025, 1,168 by the end of March 2026 and 121 later in 2026. In
the 2024 archive, 12 arrived in 2026 or later. The source rewrote the 2022 to 2026
archives on 26 December 2026. The existing rule keeps the previous year open only
until March, so it misses these reports. `revision_years` lists this year and the
4 before it. It does no I/O and no schedule calls it.

## Storage rules

A person reviews the output of `python -m scripts.audit_fii_locacao <zip> --year 2025`.
The load recomputes every value of that receipt from the bytes before it writes.
One transaction stores the release, both member hashes, the changed filings and
the rejects. An advisory lock orders the writers of one year.

- An identical replay writes no source row. A correction needs the current
  release as `previous_id`.
- A new version can withdraw lines or a whole member. The same version cannot:
  fewer lines stop the load. So does a filing that disappears from the archive.
- One bad version or percentage holds back that filing in both members. The
  previous accepted version stays current. A row with no usable fund or date, or
  with a date outside the archive year, stops the load.
- A reject keeps a reason and a hash, never the filed text.
- `first_observed_at` is the database clock. `published_at` stays NULL.

## What the measures support

The dictionary has a blank description for the sector, both percentages, the
property name and the contract text. The contract member is free text: no
maturity, no area, no amount. So no expiry schedule and no weighted lease term
can be computed, and none is.

| 2025 filings by share of fund revenue | Filings | Tenant rows |
| --- | ---: | ---: |
| Reported | 987 | 12,527 |
| All zero | 879 | 18,136 |
| No tenant rows | 276 | 0 |
| Inconsistent (negative, or above 1 beyond rounding) | 46 | 672 |

Concentration is NULL unless the status is `reported`. Among those 987 filings,
the median unreported share is 15.3%, and 396 report at least 95% of revenue.
20,939 tenant rows have no sector: most keep the form's template text (`Setor1`,
`SetorN`). 5,774 contract rows have text that is not a blank or a template answer.
Nothing is rescaled to 100%. Sector labels stay as filed.

| 2025 link to the property register, by exact name in the same version | Tenant rows | Contract rows |
| --- | ---: | ---: |
| Unique | 29,892 | 5,191 |
| Ambiguous, the name repeats | 1,423 | 167 |
| Unmatched, no such name | 0 | 1,205 |
| Unmatched, no usable name | 20 | 913 |
| Unresolved, no register for that version (109 filings) | 0 | 123 |

Vacancy and delinquency appear only on a unique link. The register keeps no
observation history, so a reader with a cutoff links no property. With a cutoff,
or with no register for that version, the summary returns NULL link counts and a
NULL linked share. A zero always means that the comparison found nothing.

## Cost of one year

| Step | Seconds | WAL bytes | Relations with indexes |
| --- | ---: | ---: | ---: |
| First load | 4.06 | 14,026,984 | 9,134,080 |
| Identical replay | 1.56 | 1,720 | unchanged |
| Correction of 1 filing (synthetic) | 2.62 | 46,152 | unchanged |

Tenant rows use 5,300,224 bytes and 999,424 of indexes. Contract rows use
1,499,136 and 253,952. No temporary file was written. Local bytes and local
disk: the download and a remote database are not in these times. Each run
reads the whole ZIP. The largest fund summary took 36 ms.

## Why this is not in schema `api`

The readers are `public.fii_rental_summary`, `fii_rental_sectors` and
`fii_rental_properties` in
[57_fii_rental.sql](../../../src/store/analytical/57_fii_rental.sql). No client
role can call them. Reasons to stop there:

1. Production has no rows, and the pilot is on hold (#1527). A public endpoint
   would return an empty answer that looks like "no tenants".
2. The dictionary does not define the percentages. In 879 of the 1,912 filings
   with tenants, every share is zero.
3. The contract member has no field to measure.

The 2 list readers refuse a page above 1,000 rows (`22023`).

## Repeat the checks

Use a disposable database named `silo_fii_test` on loopback. The selector refuses
any other target.

```bash
python -m pytest tests/test_fii_locacao.py -q   # SILO_TEST_FII_DATABASE_URL enables the storage tests
python -m src.pipeline.run_backfill --cvm-only --entity fii --doc-type trimestral_locacao \
  --start-year 2025 --end-year 2025 --fii-receipt "$(cat receipt.json)" --fii-archive 2025.zip
```

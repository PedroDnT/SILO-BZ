# Bank credit held through funds · August 2026

Checked 27 December 2026, Brasília. Part of #1513 and #1523. Base
`15d3937bde768ec3da17f08b0fb7d6a2fa33cfbb`. The draft PR records the tested commit.

| Check | Result |
| --- | --- |
| Reader and schema | Monthly FI CDA from 2023, parser 1, migration 116. Tested on isolated PostgreSQL 16.2. |
| Loaded locally | 95,884 accepted occurrences, zero rejected, zero excluded within the member. All stored. |
| Served locally | 3,117 holders returned. Two exceeded the existing RPC cap. |
| Historical evidence | Observation and revision cutoffs tested locally. Original public availability and earlier August revisions are unknown. |
| Production | No schema application, data load, deployment or scheduled change. Owner approval for each production slice belongs in #1527. |

## Source and reconciliation

The [monthly ZIP](https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/cda_fi_202608.zip)
contains exactly one `cda_fi_BLC_5_202608.csv`. An independent Latin-1 CSV read
matched the set of 29 column names against `meta_cda_fi_BLC_5.txt` from the
[field dictionary](https://dados.cvm.gov.br/dados/FI/DOC/CDA/META/meta_cda_fi_txt.zip).
The same URL can later contain a revision. Re-audit before considering another load.

| Object | Bytes | SHA-256 |
| --- | ---: | --- |
| Monthly ZIP | 27,191,012 | `b03b2a8dd7eb02613570077c8509e156b1fc0c3970914c53ab138b6f933e7aa2` |
| Uncompressed member | 31,382,439 | `eba51fb2c35fffd9d0c8db027429c1188b8043864970078e42c63f9a66a8bb1c` |
| Dictionary ZIP | 10,094 | `2726a3d5ef66e25fb2a010ab63f8068c0f998e834db0438be73c9459301bdfcd` |

All 95,884 records report 31 August. There are 3,119 distinct fund or class
identifiers and 179 issuer establishments. Every issuer passed numeric CNPJ
validation. The 401 zero valuations are explicit. No market value or maturity
was missing. The upstream universe beyond this file is unknown.

| Filed instrument | Records | Closing market value (BRL) |
| --- | ---: | ---: |
| Letra Financeira | 58,966 | 775,801,976,915.89 |
| CDB / RDB | 15,909 | 140,965,744,821.96 |
| Outros | 19,749 | 15,918,094,956.99 |
| DPGE | 1,193 | 8,384,680,935.41 |
| CDB Vinculado | 26 | 60,409,584.05 |
| Letra de Câmbio / Hipotecária / Imobiliária | 41 | 6,212,063.39 |
| **Total** | **95,884** | **941,137,119,277.69** |

Cumulative maturities from the reporting date, inclusive, are BRL 36,656,855,053.11
within 30 days, 118,651,799,387.18 within 90 and 223,284,558,906.38 within 180.
DI1 covers 87,986 records. Another 3,559 have no index code and 347 report OUT.
Keep unknown codes unclassified. Rates retain their original percentage fields.
Balances alone cannot establish sales or investment performance.

There are 62,417 distinct holder × issuer × maturity combinations. Using that
key would discard 33,467 lots. No two complete source rows were identical.
Neither a security code nor an ISIN identified these lots. Each release retains
the ordinal and a hash of each record, including identical repetitions when
present. No historical archive, sibling holding block, PL or CONFID record
enters the ingestion path.

## What was knowable

A reviewed receipt pins the exact month, archive and member hashes, parser,
holder and occurrence counts and decimal sum. The database serializes writers
by month. A replay of the current member reconciles the existing release.
A correction requires the current release ID as `previous_id`. A stale writer,
missing holder, broken ZIP, malformed filing or count mismatch fails the slice.
An accepted complete filing can withdraw individual lots. A whole holder
disappearing requires separate investigation. One transaction commits both
the receipt and all occurrences. The generic attempt log is separate.

The first local observation of the original was on 27 December at
16:39:20.472841 BRT in the measured run. Publication remains unknown.
59,687 records carry a confidentiality date of 29 November, 1,985 carry
30 September and 34,212 have no such date. Neither a confidentiality date
nor the reporting month establishes first observation. The SQL reader selects
one release for the entire tree and respects observation, verified publication
when present and the individual disclosure date in São Paulo. Withheld
positions stay unexplained. Unsupported issuer IDs retain the financial
position with a null issuer. No names are used to infer IDs.

The public RPC returns the latest known disclosures. For a local historical
check use `SET LOCAL silo.blc5_as_of` inside a transaction with an offset-aware
timestamp. Only block 5 has this cutoff. Other holdings and same-month NAV
remain latest-known. An earlier August portfolio cannot be reconstructed from
this one archive.

## Portfolio checks

A local call one microsecond before observation returned no bank rows for the
changed holder. At observation it returned 154 rows totalling BRL 2,947,107,262.51,
also under the existing silo_api role. A synthetic one-cent change to one lot
raised the later result to BRL 2,947,107,262.52. Replaying the original through
the CLI against that new predecessor restored the original total in a third
release. Only the first release is source evidence for this comparison.

| Local SQL check on the original | Holders | Rows | BRL |
| --- | ---: | ---: | ---: |
| Within the cap, served in bounded batches | 3,117 | 71,699 | 939,454,404,623.33 |
| Explicit SQLSTATE 22023 at depth 1 | 1 | 19,478 | 1,632,683,050.45 |
| Explicit SQLSTATE 22023 at depth 1 | 1 | 4,707 | 50,031,603.91 |

Those two roots individually exceed 1,000 rows. Smaller batches cannot make
either root fit. The engine reports unavailable coverage for a refused root.
The isolated archive database contained no daily NAV facts. All returned weights
therefore remained null. As an independent check, an in-memory comparison to
the ZIP's PL member on the same identifier and 31 August date found 3,117
positive NAVs and two nonpositive values. Four holders reported bank values
above NAV. No PL values were written, substituted for daily NAV or used to
rescale weights.

The deterministic engine test uses BRL 2,000 across two funds and three direct
lines. Explaining BRL 500 directly and BRL 450 through block 5 moves explained
weight from 25% to 47.5%, leaving BRL 1,050 unexplained. Of BRL 950 in valued
bank exposure, BRL 675 matches one establishment (BRL 300 direct plus BRL 375
through funds) and BRL 275 remains unidentified. Match rate is 71.0526%.
Two bank rows lack weights. Cumulative maturities at the statement date are
BRL 375, 375 and 450 at 30, 90 and 180 days. BRL 500 lacks maturity.
These are fixture outcomes. The two-path SQL test independently checks
the product of same-month NAV weights, 0.0265. Cycle and depth guards remain.
No issuer-root conversion, IFData group linkage, guarantee or direct price
is implied.

## Local cost per operation

PostgreSQL 16.2, one disposable cluster, one audited request at a time.
Relation deltas include indexes and both new tables. WAL uses cluster LSN
differences including audit traffic. Staging size was measured inside the
transaction before commit. Sort spill is the largest sampled total in
`base/pgsql_tmp` at 10 ms intervals and may miss a shorter peak.

| Operation | Seconds | Relation bytes added | Of which indexes | WAL bytes | Stage bytes | Sampled spill bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 16.96 | 57,114,624 | 4,112,384 | 74,892,912 | 53,002,240 | 4,685,824 |
| Identical replay | 0.25 | 0 | 0 | 592 | 0 | 4,685,824 |
| Synthetic +BRL 0.01 | 16.91 | 57,016,320 | 4,063,232 | 75,306,912 | 53,002,240 | 4,685,824 |

Each correction stores another full month. The replay adds one audit attempt
and no holdings or version. These measurements describe this isolated run.

## Reproduction

Use a disposable loopback database named `silo_blc5_test` with the repository
schema, migrations through 125 and analytical reader. Supply its URL as
`SILO_TEST_BLC5_DATABASE_URL`. The [August pilot procedure](blc5-pilot.md)
also requires a [reviewed FI revision](fi-daily-revisions.md) and the
[independent NAV comparison](blc5-nav-preview.md). It is separate from
the local backfill command.
Use separate local credit, debenture and SGS test databases per their fixtures.
The latter two start empty. The SQL behavior suite uses a separate local
database with the analytical layer and test roles installed.

```bash
python -m scripts.audit_cda_bancos cda_fi_202608.zip --month 2026-08 > receipt.json
# Review the receipt against the pinned source before this local rehearsal.
POSTGRES_URL="$SILO_TEST_BLC5_DATABASE_URL" python -m src.pipeline.run_backfill \
  --cvm-only --entity fi --doc-type cda_bancos --months 2026-08 \
  --start-year 2026 --end-year 2026 --blc5-archive cda_fi_202608.zip \
  --blc5-receipt "$(cat receipt.json)"
python -m pytest tests/ -v -rs --tb=short
psql "$LOCAL_ANALYTICS_URL" -v ON_ERROR_STOP=1 -f tests/sql/portfolio_behaviour.sql
POSTGRES_URL="$LOCAL_ANALYTICS_URL" python scripts/gen_contracts.py --check --with-db
```

For recovery, stop the isolated run, review the last accepted receipt and
retry from the verified archive. Never delete earlier observations to undo a
correction. The optional twelve-month revision planner performs no I/O.
Scheduled CDA windows and production backfills remain unchanged.

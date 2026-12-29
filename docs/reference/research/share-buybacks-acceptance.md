# Share buyback programmes · snapshot of 29 December 2026

Checked 29 December 2026, Brasília. Part of #1513 and #1526. Base `445408eb`.

| Track | State |
| --- | --- |
| Implemented | Reader, schema (migration 124), snapshot selector, health check, internal SQL readers |
| Schema applied | Disposable PostgreSQL 16 only |
| Loaded | One snapshot locally: 8,747 rows accepted and stored, none rejected |
| Served | No. See [Why this is not in schema `api`](#why-this-is-not-in-schema-api) |
| Point in time | Cutoffs tested on synthetic revisions. Nothing before the first observation is known |
| Production | Not touched. Approval stays in #1527 |

## Source

One ZIP holds every programme, open and closed. It has no year and no history
folder. The server rewrites it each night at about 02:18.

- Data: `https://dados.cvm.gov.br/dados/CIA_ABERTA/EVENTOS/RECOMPRA_ACOES/DADOS/cia_aberta_recompra_acoes.zip`,
  90,552 bytes, `b287908726eacd283df29ea85c166f16f893baf3b0287b89fb34982907d87c79`
- Dictionary: `.../RECOMPRA_ACOES/META/meta_cia_aberta_recompra_acoes.zip`,
  1,259 bytes, `d23917d661694f99fe2fd263e96990bdfd7244b146f1cee97c350623d99022bf`

The text is Latin-1 with CRLF, separated by semicolons, with no quoting. A
quotation mark is part of the text.

| Member | Bytes | SHA-256 | Rows | Rejected |
| --- | ---: | --- | ---: | ---: |
| `cia_aberta_recompra_acoes.csv` | 376,395 | `69d6bf9f85a78f9be08b3cf464d53f53f741d86bad083e26ac6ba8f1cf316da6` | 1,953 | 0 |
| `cia_aberta_recompra_acoes_quantidades.csv` | 85,086 | `035e1d3350598ef889d6cb173d9145c04ce5771c2b6ba9d8fe516aa71575db45` | 2,419 | 0 |
| `cia_aberta_recompra_acoes_intermediarios.csv` | 255,650 | `e0250b071c04e851579d75bb969dc45ef0c5985b68aa0842fa312ba95efbf955` | 4,375 | 0 |

| Question | Measured |
| --- | --- |
| Identifier | `ID_Programa`, unique, 1 to 2010 with 57 gaps. The reason for a gap is unknown |
| Repeats and orphans | None: no repeated line, no repeated class or broker in a programme, no child without its programme |
| Dates | Decision date and deadline. First decision 10 January 1997, last 17 December 2026 |
| Doubtful deadlines | 3 before the decision date. 1 in the year 2286. The longest of the others is 9.2 years |
| Status | `Encerrado` 1,852 and `Em Andamento` 101. It always agrees with the deadline and the file date |
| Operation | `Compra` 1,647, `Venda` 4, blank 302 (all decided from 1997 to 2000) |
| Not in the file | Version, publication time, quantity executed, cancellation, unit of the quantities |
| Totals | The programme line equals the sum of its quantity lines, per share type, for every programme |
| No quantity line | 19 programmes. Their totals are blank |
| No intermediary | 399 programmes, most of them old |
| Several open programmes | 13 companies, one with 3 |
| Company name | Rewritten to the current name, also on a 1997 programme. It is not historical |

The dictionary leaves the description blank for every field except the company
identifier and name. **A closed status proves no purchase and no early end.** The
number of programmes that should exist is unknown.

## Storage rules

A person reviews the output of `python -m scripts.audit_cia_recompra <zip>`. The
load recomputes every value of that receipt from the bytes before it writes.
One transaction stores the release, the 3 member hashes, each changed programme
with its full set of lines, the rejects and the absences.

- A programme is stored again only when its content changed. A to B to A keeps
  3 states. An identical replay writes no source row. A ZIP rebuilt around the
  same members adds one observation and no programme row.
- Each release keeps its receipt. When the server answers "unchanged" there are no
  bytes to recompute, so the given receipt must equal the stored one in full.
- An "unchanged" answer counts only for its own request and for the file of the
  current release. New bytes drop the stored tag before they are stored. A local
  file is not a check of the source, so `last_checked_at` ignores it.
- Counts and authorised totals are compared for each programme version, so
  differences cannot cancel out between programmes.
- A line that has no single true programme stops the load. The last accepted
  release stays current.
- A bad company identifier, date or quantity, or a total that disagrees, holds
  back that programme in all 3 members. Its last accepted state stays and the
  readers say `latest_held_back`. A programme that was never accepted has no
  state to show. Only `held_programmes` in the health check counts it.
- A programme or a line that disappears stops the load until the receipt names
  that programme in `reviewed_losses`. The readers then say `not_listed`. That
  is not a cancellation: the source gives no reason.
- A broker line with an unusable identifier stays, without identifier or name.
- `first_observed_at` is the database clock. `published_at` stays NULL.

**Limit.** The server kept no older copy, and the public web archive was not
reachable from here. All revisions in the tests are synthetic and say so.

## What the readers give

`public.cia_recompra_programmes`, `cia_recompra_quantities` and
`cia_recompra_changes` in
[58_cia_recompra.sql](../../../src/store/analytical/58_cia_recompra.sql). Each
child set is reduced to the programme before the sets meet, so 3 brokers never
multiply 2 share types. An unknown value is NULL with a reason, also at a cutoff.

Sample, company `73178600000118`, reference date 29 December 2026:

| Programme | Decided | Deadline | Status as filed | Days to expiry | Common | Preferred | Brokers |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: |
| 1998 | 2026-11-12 | 2028-05-13 | Em Andamento | 501 | 24,152,061 | 4,350,050 | 5 |
| 1956 | 2026-06-05 | 2027-12-08 | Em Andamento | 344 | 9,680,000 | 4,800,000 | 5 |
| 1841 | 2024-12-19 | 2025-12-20 | Encerrado | NULL, `passed` | 9,000,000 | NULL | 5 |

After one synthetic correction, `cia_recompra_changes` returns `revised`,
`{deadline}`, 2027-12-08 to 2028-06-05, with a change of 0 shares.

**Size relative to shares outstanding is not computed.** The source gives a
quantity outstanding with no date. It is 0 in 459 lines, all decided before 2001,
and those are returned as NULL.

**Tickers.** A line gets a code only when the registration form of that year
lists exactly one, for the same share type and class, with a trading period that
covers the decision date. The forms of 2010 to 2026 were loaded locally.

| Quantity lines | Decided before 2010 | From 2010 |
| --- | ---: | ---: |
| One code in force | 0 | 669 |
| No code in force | 0 | 734 |
| No registration form by that date | 1,011 | 5 |

Of the 734, 616 are from 2010 to 2017: most forms of those years have no code.
The form also has no observation history here, so a reader with a cutoff gives no
ticker.

## Cost of one snapshot

| Step | Network | Seconds | WAL bytes | Relations with indexes |
| --- | ---: | ---: | ---: | ---: |
| First load | 90,552 bytes | 1.48 | 3,840,368 | 2,719,744 |
| Unchanged, conditional request | headers only (HTTP 304) | 0.58 | 864 | unchanged |
| Unchanged, local replay | none | 0.38 | 704 | unchanged |
| Correction of 1 programme (synthetic) | none | 0.30 | 6,336 | unchanged |

The first step includes a real download. The WAL figures include the audit row.
A changed file is always downloaded in full. Indexes use 761,856 bytes of the
total. The company with most programmes (43) is read in 6 ms after `ANALYZE`.

`snapshot_due` allows one request per Brasília day. It does no I/O and no
schedule calls it.

## Why this is not in schema `api`

No client role can call the readers or read the tables. Reasons to stop there:

1. Production has no rows, and every pilot is on hold (#1527). A public endpoint
   would return an empty answer that looks like "no programme".
2. The source has no execution and no publication time. A public number could be
   read as shares bought, or as known on the decision date.

The 3 readers refuse a page above 1,000 rows (`22023`).

## Repeat the checks

Use a disposable database named `silo_buyback_test` on loopback. The selector
refuses any other target.

```bash
python -m pytest tests/test_cia_recompra.py -q   # SILO_TEST_BUYBACK_DATABASE_URL enables the storage tests
python -m src.pipeline.run_backfill --cvm-only --entity cia_aberta --doc-type recompra_acoes \
  --buyback-receipt "$(cat receipt.json)" --buyback-archive snapshot.zip   # no archive: conditional download
```

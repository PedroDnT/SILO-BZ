# Debenture secondary-market capture: first implementation

This is the B3 observation seam of #662, under [ADR 0004](../../adr/0004-debenture-market-data-sources.md).
It implements capture, validation, retrieval vintages and operator entrypoints.
It is **not deployed and not a research-ready bond→equity dataset**. Two real
one-day exports passed the parser; daily capture remains opt-in. #628 remains a research issue;
this implementation follows the owner's subsequent request to begin building.

## Sources and evidence

The [B3 classifications catalog](https://arquivos.b3.com.br/bdi/table/classifications?lang=pt-br),
read on 2026-10-06 (UTC-3), identifies `ConsolidatedRecords` as Negociação
consolidada, formerly Registros consolidados, with `limitDate = M-18`. It links
dates before 2025-12-11 to [HistoricoRF](https://drp.b3.com.br/Web/HistoricoRF),
described as definitive negotiations by **asset type**. The instrument-level
depth of that legacy history remains unverified; M-18 alone is not proof that
eighteen months of individual-bond observations can be exported.

B3's [Negociação Consolidada glossary, 15/12/2025](https://www.b3.com.br/data/files/E0/10/B2/EB/8E2AB9109B5E99B9AC094EA8/Glossario_Negociacao_Consolidada_balcao.pdf)
defines DEB coverage, grouping by instrument code, settlement date and trade
classification, and the fields below. It says the file is published at the
day's close. Its reference PU may be B3 mark-to-market, while the last PU is
instrument-wide and independent of the row's grouping. Consolidated registrations
can differ from the trade-by-trade file; never add the two as disjoint volumes.

The existing `B3BdiFetcher.fetch_table` is reused, including retry/HTML rejection
and its typed empty response. A public one-day export for 2026-10-05 timed out
after 45 seconds and again after 120 seconds on 2026-10-06 (UTC-3).
On 2026-10-07 (UTC-3), two real exports succeeded through the existing fetcher:

| Session | All source rows | DEB groups | Distinct DEB codes | Dropped rows | Decoded UTF-8 bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2026-10-06 | 167,668 | 1,467 | 775 | 0 | 20,690,933 |
| 2025-12-11 | 3,283 | 1,349 | 821 | 0 | 563,275 |

Both exports delivered only their requested session and passed the unchanged
parser. The actual header places `Código IF` before `Instrumento financeiro` and
uses sentence case; a regression test applies that exact header to synthetic
values. The recent file contains `-`, `EXTRAGRUPO` and `INTRAGRUPO`; all DEB groups
have ISIN and the eight non-oscillation metrics, while 370 lack oscillation.
Its 1,467 groups produce 13,203 long facts. These are source observations, not
validated issuer/equity links or a count of listed companies.

Decoded-payload SHA-256: recent `51c863fe610712779ef8283fd2715a9550c6e4c4e802d640a838e81350066184`;
older `ba1c24a57165b7107b0957db7db1d2e9cdaea9d3908e952cb6ac4ae3086973ad`.
The full exports remain in ignored local `.context/`, with no production writes
or committed market rows. The CSV fixture in `tests/fixtures/b3_credit/` remains
synthetic. Two successful dates verify those dates only: continuity, legacy
depth, revision frequency and original publication times remain unverified.

## Stored contract

| Object | Grain | Meaning |
| --- | --- | --- |
| `b3_credit_capture` | One retrieval, keyed by its ingest-log `capture_id`/`run_id` | Requested dates, response arrival time `observed_at`, UTF-8 payload hash of the whole file, source URL, session census and `captured`/`incomplete`/`complete` status. `raw_csv` holds the decoded CSV inline only for captures stored before migration 102; later ones set `raw_pieces` instead |
| `b3_credit_raw_piece` | One distinct piece of raw bytes, keyed by its SHA-256 (`uq_b3_credit_raw_piece`) | A run of lines of one trade date, or the header lines. A CHECK ties the key to the bytes |
| `b3_credit_capture_piece` | Capture × ordinal (`uq_b3_credit_capture_piece`) | The ordered pieces that rebuild one capture's file, each with its trade date (NULL for the header) |
| `b3_credit_capture_full` (view) | One row per capture | The capture with `raw_csv` always holding the full file: inline, or rebuilt from its pieces. Every reader of the raw file reads it here |
| `fact_credit_market` | Capture × original instrument code × trade date × settlement date × classification × metric | Long DEB observations, with optional original ISIN/issuer name and a complete source-row hash |

Metrics: `quantity` (units), `trade_count` (trades), `volume_brl` (BRL),
`min_price`, `avg_price`, `max_price`, `last_price`, `reference_price` (BRL/unit),
and `oscillation_pct` (percent). A blank source value remains NULL. Prices must
be positive when present; quantities/counts/volume non-negative; count integral.
Every position passes `DataValidator`; invalid rows are dropped and counted.
All four objects remain private, with RLS enabled and client grants revoked.
Migrations 74, 101 and 102 and `schema.sql` carry the same definitions. There is no new API
endpoint, catalog entry or raw-data redistribution.

The parser discovers columns by labels and supports reordered/quoted CSV fields.
Identical duplicate rows collapse; conflicting rows sharing a natural grouping
raise. It retains every classification, including `-`; it never converts missing
classification into extragroup. Unknown headers refuse rather than guessing.

Group-specific quantity/count/volume can be summed across disjoint source groups.
`last_price` and `reference_price` repeat across groups and must **not** be summed
or repeatedly weighted as independent quotes. An average of averages also needs
compatible source weights. No yield, coupon, issuer CNPJ, obligor, outstanding,
bond total return or equity mapping is inferred here.

## Completeness, revisions and point-in-time

The bounded COTAHIST cash-session calendar is compared with dates delivered for
**all source instruments before filtering DEB**. A session with other instruments
and zero DEB rows is a delivered day with no debenture observations. A missing
date or typed empty export for known sessions is unresolved availability, not
proof of zero trades. This is a cross-market calendar check, not an independent
OTC calendar or proof that every trade of a delivered day was published.

Each ingest has one audit identity. After a response arrives, its raw CSV is
saved with status `captured` before parsing. Valid facts land through `pg_client`
in bounded statements. Only after all writes succeed, every expected date is
delivered and no rows were dropped is the capture marked `complete`. Missing
sessions or dropped rows leave `incomplete` and fail the slice, retaining valid
facts and the raw evidence. Parse/DB failure leaves an ineligible `captured`
snapshot and a red audit. Successfully acknowledged batches are counted in the
audit even if a later batch fails.

Replaying rows within the same capture is idempotent. A later HTTP retrieval is
a new vintage, including when the values are unchanged. This intentionally
preserves both revision history and a return from version A to B to A.

The raw file is stored once per trade date, not once per retrieval (#1364). The
daily window moves forward one day per run, so a whole-file hash changes every
day while most of its sessions do not. Each retrieval is cut into consecutive
pieces: the header lines, then one run of lines per trade date. A piece is
stored once, keyed by the SHA-256 of its UTF-8 bytes; a capture keeps its
whole-file `payload_sha256` and lists its pieces in order. A session B3 leaves
unchanged is stored once across every capture that includes it; a session B3
changes gets a new hash and a new piece, so the revision stays as evidence. The
cut is lossless: the pieces joined in order are the exact response, checked
before any write. Pieces and the manifest are written before the capture row,
so a capture exists only once its file can be rebuilt; `b3_credit_capture_full`
also rebuilds a file only when its manifest holds every piece (else `raw_csv`
is NULL, never a partial file). Pieces are cut by CSV record, so a quoted field
spanning lines stays with its record. A
session's last line without a final newline hashes differently from the same
line followed by another session, so at most one extra copy of that session is
kept. Lines whose trade date does not parse form undated pieces; a file without
the expected header is one undated piece.

Captures stored before migration 102 keep their inline `raw_csv` and read the
same way through the view. Moving them to pieces is a one-time rewrite of
stored rows that needs the owner's approval; it is not part of the migration.
Facts in `fact_credit_market` are still stored per capture (its UNIQUE key
includes `capture_id`); that table has no pruning policy.

`observed_at` is SILO's response-arrival time, not B3's original publication
timestamp. A newly downloaded historical file cannot be used as information
known at its original trade date in a strict PIT backtest. The captures support
retrieval-time as-of reads going forward; a retrospective observation-date study
must separately declare its publication-lag and revision assumptions.

For a read at cutoff `:as_of`, select the **whole latest complete capture per
source and trade date before joining facts**. Selecting latest per bond would
resurrect a row removed by a later correction. Example for bounded dates:

```sql
WITH chosen AS (
    SELECT DISTINCT ON (c.source, d.trade_date)
           c.capture_id, c.source, d.trade_date
    FROM public.b3_credit_capture c
    CROSS JOIN LATERAL (
        SELECT value::date AS trade_date
        FROM jsonb_array_elements_text(c.delivered_dates)
    ) d
    WHERE c.status = 'complete'
      AND c.observed_at <= :as_of
      AND c.requested_from <= :to_date AND c.requested_to >= :from_date
      AND d.trade_date BETWEEN :from_date AND :to_date
    ORDER BY c.source, d.trade_date, c.observed_at DESC, c.capture_id DESC
)
SELECT f.*, c.trade_date AS observed_session
FROM chosen c
JOIN public.fact_credit_market f
  ON f.capture_id = c.capture_id AND f.trade_date = c.trade_date
WHERE f.instrument_code = :code
ORDER BY f.trade_date, f.settlement_date, f.trade_classification, f.metric;
```

A complete capture records delivered dates without DEB rows in
`debenture_gap_dates`. Historical captures and incomplete captures leave this
field NULL. `api.credit_market_session_status` returns `not_published_by_source`
for a confirmed gap in the latest audited capture and `published` when the
selected capture has DEB rows for that session, including stored observations
from legacy captures. A corrected export clears the
gap when its audit completes. A failed retrieval preserves the last successfully
audited capture. The observations query returns stored debenture rows only.

## Operator entrypoints

Verify one completed session without DB credentials or writes:

```bash
python -m src.pipeline.b3_credit_pipeline --start 2026-10-05 --end 2026-10-05 --dry-run
```

This reports source/debenture/drop counts, delivered dates, debenture gap dates
and the payload hash. Calendar reconciliation happens during persisted ingestion.
For a single persisted range, omit `--dry-run` after migration rollout is approved.
The single-range entrypoint accepts at most 31 calendar days and refuses today's
or future sessions. Dates are computed in America/Sao_Paulo; timestamps are stored
with a time zone as usual.

Historical capture runs alone, with explicit boundaries, in seven-day slices:

```bash
python -m src.pipeline.run_backfill --b3-credit-start 2025-12-11 --b3-credit-end 2026-10-05
```

This is an operator example, not a verified available range. It stops at the
first incomplete slice. Bounded requests replace #662's provisional single
eighteen-month request: a one-day export already timed out, so a large request
would be unmeasured in duration and storage. Earlier/absent sessions are never
silently relabeled as covered.

If an export fails after the fetcher's two attempts, persisted daily/backfill
runs retry the window as smaller slices, each containing one known COTAHIST
session. Weekend and not-yet-known edge dates remain attached to adjacent
slices; the recovery never silently shortens the requested range. The original
failure remains in its audit row and each child has its own audit identity.
Completed children remain stored if a later child fails; the error reports the
acknowledged fact count. A window with fewer than two known sessions cannot be
split and fails normally. Parse, coverage and database failures do not initiate
this network recovery. The no-DB dry run still makes one export attempt.

Measured continuity/storage and the remaining calendar/latency limits are in
the [validation report](debenture-secondary-market-validation.md).

`python -m src.pipeline.run_b3_events` captures the trailing seven completed
calendar days in the daily B3 step, before the corporate-event sweep. The same
code path is used by watchdog recovery. It runs every night since #1116 (it reads
B3 data only), with no flag. `B3_CREDIT_ENABLED` no
longer gates this capture: it gates only the implied-rate schedule
(`credit_implied.yml`), which reads ANBIMA tables. A credit
failure stays red while other B3 sources still run.

Local verification uses offline parser/pipeline/orchestration tests and
`tests/sql/b3_credit_behaviour.sql` (in the existing ephemeral-Postgres CI job).
The SQL test exercises capture replay, A→B→A changes, row removals, knowledge-time
cutoffs, incomplete-capture constraints and private table privileges. An optional
real-`pg_client` test accepts only a loopback database ending in `_test`:

```bash
SILO_TEST_CREDIT_DATABASE_URL=postgresql://silo_test@127.0.0.1:55441/silo_credit_test \
  python -m pytest tests/test_b3_credit.py::test_real_pg_client_writes_capture_dates_facts_and_single_audit -q
```

The test database must already contain migration 74. This is disposable
verification state, never a local warehouse source of truth.

The active acceptance items and later capabilities are tracked once, in
[OPEN_ITEMS item 18](../../planning/OPEN_ITEMS.md#18-debenture-secondary-market-capture-662).

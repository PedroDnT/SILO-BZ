# silo-client

Thin Python client for the Silo read API — Brazilian public-markets data
(CVM funds, B3 COTAHIST quotes/options/termo, B3 securities lending and
investor flow) served from schema `api` over the Supabase Data API.

```bash
pip install -e sdk/              # from the repo root, or copy sdk/silo_client/
```

```python
from silo_client import SiloClient

silo = SiloClient()   # the public SILO project and its publishable key by default
# override with SiloClient(url=..., key=...) or SILO_URL / SILO_ANON_KEY

silo.catalog()                    # metric map + constraints — read it once
silo.coverage()                   # as_of (elapsed) vs complete_through (served)
                                  # vs newest_period (may be future) vs landed_at
silo.metric_coverage()            # which (family, metric) pairs are filed, since when
silo.lookup("petrobras")          # company rows carry tickers=["PETR3","PETR4"]

df = silo.panel("PETR4", "close", start="2025-01-01", end="2025-02-28")
```

## Routing and completeness

On the default host the SDK uses the v2 gateway. The generated contract covers
direct mappings. The adapters also restore `coverage().as_of` from
`data_through` and translate latest prices, bounded quote, index and forward
history, fund NAV by family, identifier panels, statements and their versions,
bank reports, governance, curve snapshots and history, Focus surveys and
level-one inflation groups. The SDK has a v2 route for at least one request shape for each of
the 89 data functions in this revision. Item-level inflation filters stay on the compatibility path because
the gateway clears the level when given an item. Provide an
explicit start date for series. The SQL default and the gateway calendar
window differ. Statement reads retain `as_of`, scope and filing type.
A statement filter or period kind without an exact translation stays on the
compatibility path. Use `silo.v2.get("coverage/freshness")` for native field
names and metadata. Its `collect(max_pages=...)` is explicit.

Mapped RPCs and iterators collect gateway pages before returning rows. A tier
cap or partial answer raises `SiloTruncated`. A refusal never triggers a retry
over another transport. Anonymous limits include 10 rows per page, 50 per
call and one panel identifier. Portfolio and screens require a user token.

On the default host, signing in alone no longer enables direct SQL views,
SQL cursors or incompatible argument combinations. Prefer explicit windows
and v2 cursors. To request the older semantics deliberately, construct
`SiloClient(token=user_jwt, allow_legacy=True)`. Even then, a gateway refusal
never triggers a retry through the older transport.
Custom hosts preserve the original direct transport for RPCs and views.

## Signed reads

Deploy the matching gateway revision before upgrading clients. These reads
need a user JWT in `SILO_TOKEN`. No gateway secret or integration key is
accepted. Each operation uses POST with a JSON object. The internal RPC
argument names lose their leading `p_` on the wire. An empty request uses
`{}`. Subsequent pages must repeat the same body.

| Data function | POST path under `/v2/` |
| --- | --- |
| `anbima_classes` | `funds/class-statistics` |
| `class_return_distribution` | `funds/class-return-distribution` |
| `portfolio_credit_returns` | `portfolio/credit-returns` |
| `credit_market_history` | `prices/credit-market-history` |
| `credit_market_session_status` | `prices/credit-market-sessions` |
| `credit_implied_rate` | `prices/credit-implied-rate` |
| `get_fidc_subordination_tracker` | `fidc/subordination` |

See the [signed operation schemas](../api-docs/v2/signed-reads.openapi.json).
Use an offset-aware timestamp for capture or filing cutoffs. A month
selects an observation and does not establish when it became available.
The implied yield is calculated. A class distribution uses fund quotas.
Neither is a historical executable quote. The server declines an
inconsistent count or a change in rows during a paginated read.

```python
with SiloClient() as client:  # SILO_TOKEN comes from the environment
    tier = client.rpc("my_tier")
    status = client.rpc("credit_market_session_status", p_from="2026-10-02",
                        p_to="2026-10-08", p_as_of="2026-10-09T05:00:00-03:00")
```

The SDK reads `my_tier` from the gateway's catalog response metadata.
The gateway handles `rate_hit` internally. Clients cannot call it directly
on the default host. These seven signed operations add no anonymous or MCP
tools and change no grants.

## Two things that will bite you if nobody says them

**A capped response raises.** PostgREST stops at **1,000 rows** and answers
HTTP 200 with the first page, oldest first. Six years of daily quotes come back
as three and a half, and the series simply looks like it ended — which is
indistinguishable from a company that stopped trading. The client asks the
server for a true count and raises `SiloTruncated` rather than handing you the
short answer. Range paging does not work on RPC calls — but that is not the
same as RPC being unpageable, and the difference matters: `p_after` is the RPC
cursor, `Range`/`limit`/`offset` the view cursor. Since catalog v24/v26 every
set-returning function **refuses** a call over one 1,000-row page
(`SiloOverCap`) instead of trimming it, and three of them page with the
server's own `p_after` cursor: `panel`, `quote_history` and `fund_nav`. The
other five have no cursor — narrow the window, ask for fewer ids, or take one
metric at a time. `iter_panel()` / `panel_all()` walk the panel, and
`panel_all(None, [...], entity_type="fidc", min_nav=1e7, min_months=12)` walks
a whole family for a signed-in caller.

Prices for research: `prices(tickers, start, end, fields=None)` returns one
polars DataFrame (`ticker`, `trade_date`, then the fields), sorted, from ONE data
revision. It walks every page of every ticker; if a load lands mid-retrieval it
restarts (`SiloRevisionChanged` after three tries), because adjusted levels from
before and after an update must never be combined. The default field is
`close_adj`, split-, grouping- and bonus-adjusted (shares and units only); ask
for `fields=["close"]` for the raw close. A refusal (unknown ticker, window
outside the coverage, a stretch `close_adj` cannot adjust) raises `SiloError`
with the server's reason; nothing is dropped or filled in.

```python
df = silo.prices(["PETR4", "VALE3"], "2020-01-02", "2026-09-29")
raw = silo.prices("PETR4", "2020-01-02", "2026-09-29", fields=["close", "volume"])
```

```python
from silo_client import SiloClient, SiloOverCap, SiloTruncated

try:
    rows = silo.quote_history("PETR4", start="2019-01-02")
except SiloOverCap:
    # Since catalog v26 the server REFUSES rather than trims, and the three
    # long series page. A cursor walk, not a stitched guess:
    rows = silo.quote_history_all("PETR4", start="2019-01-02")

# The research universe on a date (the survivorship rule), and the benchmark
# by INDEX CODE (BOVA11 and IBOV11 are refused, they are not the index).
pairs = silo.research_universe(as_of="2024-06-03")
ibov = silo.index_history_all("IBOV", start="1968-01-02")

# Fundamentals as they were known: only documents CVM had received before T.
silo.financials("PETR4", "DRE", start="2023-01-01", end="2024-06-30", as_of="2024-02-29")

# fund_nav pages within ONE family: its cursor is a bare period, and 385 CNPJs
# file under two families in the same month, so the family is not optional.
nav = silo.fund_nav_all("05754060000113", "fi", start="2019-01-01")

# SiloTruncated still fires on the GET views, which do cut at 1000 rows.
try:
    page = silo.view("funds", entity_type="eq.fidc")
except SiloTruncated as e:
    print(e.returned, "of", e.total)     # 1000 of 4382
    print(e.rows[-1]["cnpj"])            # where the cut fell — inspect, never use
```

`option_history`, `termo_history`, `financials`, `company_financials`,
`anbima_classes`, `inflation`, `inflation_items`, `fidc_tranches`,
`fidc_aging`, `fund_documents`, `fund_restatements` and the `screen_*`
functions have no cursor:
`SiloOverCap` there means narrow the window and call again.

**Views are the one surface that pages**, and the client knows it. `view()`
with an explicit `limit`/`offset` returns that page whatever the total;
`view_all()` walks every page for you (an `order` is required — offset paging
without one can duplicate or drop a row at a boundary without saying so):

```python
fidcs = silo.view_all("funds", entity_type="eq.fidc", order="cnpj.asc",
                      select="cnpj,fund_name,first_period,last_period")
page2 = silo.view("funds", order="cnpj.asc", limit=1000, offset=1000)
```

A `view()` call with no `limit` that lands on the 1,000-row cap still raises:
that is the silent cut, not a page.

**The B3 lending views are a ratchet.** `short_interest`,
`short_interest_by_sector`, `lending_trades`, `lending_participants` and
`investor_flow` have named wrappers, and they take the same PostgREST filters
as any other view:

```python
# Most heavily shorted names. The float_basis filter is NOT optional.
silo.short_interest(trade_date="eq.2026-09-16",
                    float_basis="eq.index_free_float",
                    order="pct_float.desc", limit=25)

silo.lending_participants(ticker="eq.PETR4", order="quantity_borrowed.desc")
silo.investor_flow(reference_date="gte.2026-09-01", order="reference_date.asc")
```

Three things make these easy to read wrongly, and the docstrings repeat each
one at the call site:

- **History starts at first capture.** B3 keeps about **21 business days** of
  the underlying tables and publishes no archive, so a short window is the
  source's retention, not a gap — there is no backfill to run, at any price.
  `coverage()` reports the real span per endpoint.
- **`pct_float` is two metrics.** `float_basis` is `index_free_float` (true
  free float, index constituents only) or `shares_outstanding` (a larger
  denominator, so a smaller percentage). They are never comparable: filter to
  one basis before ranking or you sort index members against non-members on an
  axis they do not share. `pct_float` and `days_to_cover` are `None`, never 0,
  when the denominator is missing or the name did not trade.
- **`doador` / `tomador` are brokerages, not owners.** About three quarters of
  trades carry the same broker on both legs (32,197 of 43,165 on 2026-09-10),
  so a large borrow through a broker is its client book, not its position.
  `internal_legs` / `internal_qty` are what separate churn from conviction.

`investor_flow` is a **first difference** of a month-to-date cumulative
snapshot published T+2, and it never differences across a month boundary.
Check `flow_basis` on every row: `unknown_opening_snapshot` rows carry `None`
flows by construction and must never be read or summed as zeros.

**Underlying SQL limits in compatibility mode.** Pass a user JWT as
`token=` (or set `SILO_TOKEN`) and the request moves from the anonymous role to
`authenticated`:

|                       | anonymous | signed in |
| --------------------- | --------: | --------: |
| `panel` ids per call  |         3 |        50 |
| `search_funds` rows   |        25 |       200 |
| `option_chain` rows   |       200 |     2,000 |
| query budget          |        3s |        8s |
| **rows per response** | **1,000** | **1,000** |

That last row is not a typo. `db-max-rows` is a server-wide setting applied
identically to every caller; no tier changes it. Get a token from the sign-in
page in the docs, and check `silo.tier` if you need to know which ceiling you
are under. The same table, as numbers, is `silo.limits()` — read from the
catalog's `limits` block, which a test pins to the SQL that enforces it.

**The client tells you when it is out of date.** `catalog()` compares the
server's catalog version with the one this client was written against and
warns (`SiloCatalogDrift`) on a mismatch — a newer server has endpoints or
limits the wrappers do not know; an older one lacks some they call. It never
refuses: everything read off the catalog itself keeps working.

**Data functions by name.** `rpc(name, **params)` calls published reads,
including the ones with no named method, with the SQL's own argument names:

```python
silo.rpc("portfolio_fees", p_cnpjs=["05754060000113"])
silo.rpc("termo_history", p_codneg="PETRT100", p_from="2026-01-02")
```

The name and every argument are checked offline, before anything is sent,
against `contract.json`, which ships in the package and is generated from the
repository's `openapi.json` (`scripts/gen_sdk_contract.py`). An unknown
function, an unknown argument or a missing required one raises `ValueError`
naming what the function declares; the server would answer the same typo with
a 404. A `date` is sent as ISO and a `None` is left out. Row caps and tier
ceilings are in `limits()`.

## The contract, in client form

- **Catalog-driven.** Metric names are validated against the live catalog; a
  typo raises `ValueError` client-side instead of returning an empty panel
  that looks like missing data.
- **Nothing fabricated.** Missing observations stay `NaN` — no forward-fill,
  no interpolation, no invented month-ends. Server errors surface with the
  server's own message (`SiloError`).
- **Honest windows by default.** `end=None` on `panel`/`fund_nav` keeps the
  server's clamp: fund metrics stop at each family's latest _complete_
  period. Pass an explicit `end` to see partial months verbatim.
- **Unadjusted prices.** `close` is as published; a 2:1 split looks like
  −50%. `close_return` is null across session gaps > 7 days and quotation-
  factor changes, and across a split, grouping or bonus it divides the
  previous close by the share ratio (a 1:4 split from 100 to 26 is +4%); for
  a continuous level use `quote_history`'s `close_adj`.
- **The panel is the primitive.** Correlation, ranking, spreads, factor
  models are reductions of the DataFrame this client hands you. The API will
  not compute them, and neither will this client.

The publishable key built into the client names the project, not the caller, so
it is public by design. It is anonymous until you pass `token=` (or set
`SILO_TOKEN`). A rotated key is picked up through `SILO_ANON_KEY` without a
release.

## Testing

Offline, via `httpx.MockTransport` — see `tests/test_sdk_client.py` in the
repo root. No network, no fabricated fixtures beyond the documented response
shapes.

## V2 operations and DataFrames

```python
with SiloClient() as silo:
    result = silo.v2.get("macro/series", series="CDI").collect(max_pages=10)
    df = result.to_pandas()  # or result.to_polars()
    print(result.meta["tier"])
```

`SILO_TOKEN` supplies the Bearer credential. Conversion is local and refuses remaining pages or tier-capped results unless `allow_partial=True` is explicit. Dates and identifiers remain strings; decimals retain precision and missing values are not filled. For body operations use `silo.v2.post("portfolio/fees", body={"cnpjs": fund_cnpjs})`.

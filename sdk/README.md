# silo-client

Read Brazilian market data through [SILO API v2](https://octo-98895abd.mintlify.site/api-docs/v2/endpoints).
From the repository root, install the SDK and try a keyless request.

```bash
pip install -e sdk/
```

```python
from silo_client import SiloClient

with SiloClient() as silo:
    price = silo.v2.get("prices/latest", ticker="PETR4")
    print(price.to_pandas())  # or price.to_polars()
    print(price.meta["tier"])
```

Use `SILO_TOKEN` for a Bearer credential. [Sign in](https://silo-wev.vercel.app/signin)
for a user access token. Keep it out of logs and notebooks.

If your network requires `HTTPS_PROXY` and the default connection fails,
try `SiloClient(retries=0)`. This lets the HTTP client use its environment
proxy settings and disables connection retries.

## Migrating to 0.11.0

Remove `allow_legacy` from the constructor. Replace `view`, `view_all` and
`iter_view` with an operation from the [directory](https://silo-wev.vercel.app/api-directory).
The retired methods raise `SiloError(410)` before sending a request.
Use `result.collect(max_pages=...)` in place of offsets and SQL cursors.

## Routing and completeness

Use `silo.v2.get` and `silo.v2.post` with paths relative to `/v2/`.
Inspect `data`, `meta` and `next_page_url`. To continue, use
`result.collect(max_pages=10)`. The first page counts toward the budget.
Local DataFrame conversion refuses an incomplete result unless you pass
`allow_partial=True`. Missing fields stay missing.

On the default host and custom gateways, all 89 data functions have at least one v2 request shape.
Named helpers and `rpc` translate supported inputs and collect pages. Provide
explicit dates, a family for fund NAV and identifiers for panels. Unsupported
inputs fail locally. Tier caps and partial answers raise `SiloTruncated`.

For equity holdings, pass a start date and either the fund CNPJ or the
ticker held. Fund-of-funds lookups and SQL limits have no exact translation.
Use `income_statements` for income summaries or filter `financials` rows
locally for a single statement. For filing events, `fund_restatements`
accepts a dated window and the fund type `FIDC`, `FII` or `ETF`.
A gateway refusal never retries through another transport.

The v2 catalog exposes metric definitions and applicability. Check `meta.tier`
on a data call. `silo.limits()["tiers"]` uses
`anonymous`, `signed_in` and `pro`. The current page ceiling appears in
`limits.page.size` and `limits.rows_per_response.value`.

| Tier | Rows per page | Rows per call | Daily window | Panel IDs | Requests per minute |
| --- | ---: | ---: | --- | ---: | ---: |
| Anonymous | 10 | 50 | 3 months | 1 | 10 |
| Signed in | 100 | 1,000 | 24 months | 3 | 30 |
| Pro | 1,000 | Operation limits | Operation limits | 50 | 300 |

Screens and portfolio require authentication. Only Pro can request a panel
without identifiers. Direct SQL views and `p_after` cursors are retired.
Replace view queries with explicit operations such as
`silo.v2.get("positioning/short-interest", ticker="PETR4", **{"from": "2026-09-10"})`.
Custom hosts must serve v2 at the same path and keep cursor URLs on that host.
The SDK no longer accepts `allow_legacy`.

## Signed reads

These reads
need a user JWT in `SILO_TOKEN`. No gateway secret or integration key is
accepted. Each operation uses POST with a JSON object. The internal RPC
argument names lose their leading `p_` on the wire. Use `{}` only where all inputs are optional. Subordination needs
`cnpjs` or `date_from` and refuses more than `limit` matching rows. Subsequent pages must repeat the same body.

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
The gateway handles `rate_hit` internally. The seven reads require a user
session and have no MCP equivalent.

## Research conventions

Use `silo.v2.get("coverage/freshness")` to check coverage before interpreting
an empty result. `silo.catalog()` returns the metric map and warns on a
catalog version mismatch. Preserve nulls and filing dates.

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
with SiloClient() as silo:
    df = silo.prices(["PETR4", "VALE3"], "2026-11-01", "2026-11-30")
    raw = silo.prices("PETR4", "2026-11-01", "2026-11-30", fields=["close", "volume"])
```

For short interest, lending and flows, use the `positioning` operations.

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

**Data functions by name.** `rpc(name, **params)` calls published reads,
including the ones with no named method, with the SQL's own argument names:

```python
with SiloClient() as silo:
    rows = silo.rpc("portfolio_fees", p_cnpjs=["05754060000113"])  # requires sign-in
```

The SDK checks names against its bundled `contract.json` before sending
a request. A missing required argument or unknown name raises `ValueError`.
The SDK converts dates to ISO strings and omits `None` arguments.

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

## Testing

Run `python -m pytest tests/test_sdk_client.py tests/test_sdk_rpc.py tests/test_sdk_v2.py`
from the repository root. These tests use mock HTTP responses.

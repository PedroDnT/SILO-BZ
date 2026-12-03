# SILO web

The new SILO dashboard: a Next.js app that reads only API v2
(`/functions/v1/silo-api/v2`). It replaces the Evidence dashboard in
`dashboard/`, which is abandoned. Nothing here writes data.

## Pages

| Path | What it shows | API v2 calls |
| --- | --- | --- |
| `/` | Ibovespa, Selic target, IPCA 12 months, PTAX dollar, data freshness, example links | `prices?kind=index`, `macro?kind=series`, `macro?kind=inflation`, `macro?kind=fx`, `coverage?kind=freshness` |
| `/stock/[ticker]` | Latest quote, split-adjusted price chart, headline figures; tabs for the quarterly income statement, cash dividends and share count | `prices?kind=latest`, `prices?kind=history`, `statements?kind=headline`, `statements?kind=income`, `events?kind=dividends`, `statements?kind=shares` |
| `/fund/[cnpj]` | Profile, quota or net-asset chart, quota return, monthly filings; listed holdings for FI; tranches and aging for FIDC | `funds?kind=profile`, `funds?kind=nav`, `funds?kind=holdings`, `fidc?kind=tranches`, `fidc?kind=aging` |
| `/rates` | PRE and DI x IPCA curves today and at one tenor over time, IPCA, PTAX dollar, Focus medians | `curves?kind=snapshot`, `curves?kind=history`, `macro?kind=inflation`, `macro?kind=fx`, `macro?kind=expectations` |

Search (`⌘K` or `/`) calls `search?q=`.

## How data is read

The browser calls API v2 itself. A signed-in visitor sends their own Supabase
token, so each visitor has their own tier and rate-limit bucket. A server-side
proxy would put every visitor in one anonymous bucket of 10 requests a minute.

- Anonymous: 10 rows a page, 50 rows a call, 3 months of daily data, 10
  requests a minute. Daily charts show about 2 months.
- Signed in (GitHub, the same Supabase project the API trusts): 24 months, 100
  rows a page, 30 requests a minute.
- Rows pass through as the API returns them. Null stays null and shows as `–`.
  A refused call shows the API's own message.
- Calculated in the browser, and labelled so: day change from the two newest
  adjusted closes, and fund quota return.

## Run

```bash
cd web
npm ci
npm run dev        # http://localhost:3000
npm run build && npm run start
npx tsc --noEmit && npm run lint
```

`NEXT_PUBLIC_SILO_API_BASE` overrides the API base URL (default: the live v2).

## Deploy (owner, by hand)

1. Create a Vercel project with root directory `web/` (framework Next.js).
   `web/vercel.json` skips builds for commits that do not touch `web/`.
2. Add the site's URL to Supabase Auth, URL Configuration, redirect URLs, or
   sign-in returns to the wrong page.

## Design

Inspired by the LayerZero Builder UI Kit, not copied: black and white, flat
field blocks with a small label over a mono value, underlined text tabs, five
small accents. Inter Tight for text, IBM Plex Mono for numbers and controls.
Dark by default; light follows the system setting.

# SILO web

The new SILO dashboard: a Next.js app that reads only API v2
(`/functions/v1/silo-api/v2`). It replaces the Evidence dashboard in
`dashboard/`, which is abandoned. Nothing here writes data.

## Pages

| Path | What it shows | API v2 calls |
| --- | --- | --- |
| `/` | Ibovespa, Selic target, IPCA 12 months, PTAX dollar, data freshness, example links | `prices?kind=index`, `macro?kind=series`, `macro?kind=inflation`, `macro?kind=fx`, `coverage?kind=freshness` |
| `/stock/[ticker]` | Latest quote, split-adjusted price chart, headline figures; tabs for the risk split, the quarterly income statement, cash dividends and share count | `prices?kind=latest`, `prices?kind=history`, `statements?kind=headline`, `statements?kind=income`, `events?kind=dividends`, `statements?kind=shares`, `prices?kind=risk` |
| `/fund/[cnpj]` | Profile, quota or net-asset chart, quota return, monthly filings; listed holdings for FI; tranches and aging for FIDC | `funds?kind=profile`, `funds?kind=nav`, `funds?kind=holdings`, `fidc?kind=tranches`, `fidc?kind=aging` |
| `/rates` | PRE and DI x IPCA curves today and at one tenor over time, IPCA, PTAX dollar, Focus medians | `curves?kind=snapshot`, `curves?kind=history`, `macro?kind=inflation`, `macro?kind=fx`, `macro?kind=expectations` |

Search (`⌘K` or `/`) calls `search?q=`.

## How data is read

Two modes. `NEXT_PUBLIC_SILO_VIA_SERVER` picks one at build time.

**Server mode** (`NEXT_PUBLIC_SILO_VIA_SERVER=1`, the plan for now). The browser
calls this site's route `/api/v2/<resource>`. The route calls API v2 with the
server-only `SILO_INTEGRATION_KEY` (Pro tier), so every visitor gets Pro limits
and charts show 5 years. The CDN caches each good answer for 5 minutes for all
visitors; errors are not cached. The key never reaches the browser. Sign-in is
hidden. Note: this gives Pro data to every visitor for free. Remove it before
Pro is sold.

**Direct mode** (default). The browser calls API v2 itself. A signed-in
visitor sends their own Supabase token, so each visitor has their own tier and
rate-limit bucket.

- Anonymous: 10 rows a page, 50 rows a call, 3 months of daily data, 10
  requests a minute. Daily charts show about 2 months.
- Signed in (GitHub, the same Supabase project the API trusts): 24 months, 100
  rows a page, 30 requests a minute.

In both modes:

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
`NEXT_PUBLIC_SILO_VIA_SERVER=1` turns on server mode; set `SILO_INTEGRATION_KEY`
with it.

## Deploy (owner, by hand)

1. Create a Vercel project with root directory `web/` (framework Next.js).
   `web/vercel.json` skips builds for commits that do not touch `web/`.
2. Add the site's URL to Supabase Auth, URL Configuration, redirect URLs, or
   sign-in returns to the wrong page (direct mode only).
3. For server mode: create the integration key
   (`docs/reference/SILO_V2_INTEGRATION.md`), deploy `silo-api` and
   `silo-mcp-v2`, then set `SILO_INTEGRATION_KEY` (server only, never
   `NEXT_PUBLIC_`) and `NEXT_PUBLIC_SILO_VIA_SERVER=1` in Vercel and redeploy.

## Design

Inspired by the LayerZero Builder UI Kit, not copied: black and white, flat
field blocks with a small label over a mono value, underlined text tabs, five
small accents. Inter Tight for text, IBM Plex Mono for numbers and controls.
Dark by default; light follows the system setting.

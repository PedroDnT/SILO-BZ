# API documentation reference map

Inspected 2026-11-13 (Brasília). Owner request tracked in #1150.

Sources: [complete page index](https://docs.financialdatasets.ai/llms.txt),
[introduction](https://docs.financialdatasets.ai/introduction),
[prices](https://docs.financialdatasets.ai/api/prices/historical),
[income statements](https://docs.financialdatasets.ai/api/financials/income-statements),
[coverage](https://docs.financialdatasets.ai/market-coverage).
Exa extracted these pages; browser inspection confirmed the prices page's Try it,
editable query fields, authorization field, language selection and response tabs.
No authenticated Financial Datasets request was executed.

| Reference capability | SILO equivalent | Decision |
| --- | --- | --- |
| Task-specific endpoint pages | 92 operations across 14 v2 resources | [Operation pages](../../api-docs/v2/endpoints.mdx) plus [seven session-only reads](../../api-docs/v2/signed-reads.mdx) |
| Historical prices and snapshot | prices history/latest/session/index/forward | Separate navigation; latest is a closing price, not realtime |
| Income, balance, cash flow, as-reported | statements income/balance/cashflow/all/versions/headline | Separate pages; preserve accounting and filing semantics |
| Tickers and company lookup | search any/company/universe | Expose discovery before data reads |
| Holdings and ownership | funds holdings/debentures/properties; positioning | Partial conceptual overlap, not US institutional or insider ownership parity |
| Inflation, rates and macro | macro, curves and derivatives | Expose all existing variants; geography and methodology differ |
| Filing discovery | events company/fund/restatements/restatement_diff | Metadata and existing diffs; do not advertise arbitrary full-text document extraction |
| Screener | screens fixed research screens | Not an arbitrary financial-ratio screener |
| Try it, editable params, generated code | Mintlify OpenAPI playground | Prefill verified request examples, expand optional inputs, offer cURL/Python/JavaScript |
| Coverage and provenance | coverage freshness/metrics/catalog and response metadata | Surface through operation navigation; no copied coverage counts |
| Agent onboarding | v2 MCP, skill.md, llms.txt | Keep existing connection guide and add operation directory |
| IPOs, activist stakes, beneficial ownership | No equivalent v2 resource | Coverage gap; no fabricated equivalent |
| GPU rental prices, US labor and GDP product bundles | Generic Brazilian macro series only | No equivalent dataset or coverage claim |
| News and market-news feeds | No corresponding v2 resource | Product/data gap; requires a separate source and delivery contract |
| Webhooks and event subscriptions | No corresponding v2 resource | Requires delivery infrastructure, retry and signature contracts |
| Realtime prices | Closing prices and observed market history | Requires a realtime feed; page layout cannot provide this |
| Self-service agent billing and x402 | Issued keys, user sessions and the [x402 test network](../../api-docs/v2/payments.mdx) | Session-only POSTs require a user token |
| US-specific insider, congressional and institutional filings | No equivalent v2 resource | Different coverage domain; no invented Brazilian substitute |
| Earnings guidance, company KPIs, normalized metrics and segments | Not equivalent to current statements API | Requires field coverage and accounting contracts before implementation |

The live reference index contains more products than the previous comparison.
This map covers its page families, not commercial API conformance or data accuracy.
This delivery reproduces discovery and native request interactivity. Remaining
data and service gaps above stay explicit; they are not hidden behind empty endpoints.

## Generation and acceptance

Run `python -m scripts.gen_v2_operation_docs` after the base OpenAPI generator.
The operation specs and SDK contract derive from `supabase/functions/silo-api/operations.json`, also imported by the gateway. Existing resource routes retain their full contract; new operation routes use named inputs and compact metadata.
Offline checks reject drift and navigation omissions. Browser checks must verify
named inputs, actual responses, series labels and mobile layout before release.

## Original November checks

- 74 offline registry/OpenAPI tests pass, including drift, preserved routes/security and kind-specific examples.
- Mintlify full build validation passes. An isolated copy containing only published docs has no broken links.
- Desktop and 390px mobile: the latest-price playground selects `latest`; editing id changes the generated cURL; Send returns HTTP 200, one PETR4 row, `meta.kind: latest` and `meta.tier: anonymous`.
- Direct browser CORS preflight accepts GET and Authorization. No credential was entered in the browser.
- The native response schema still has generic row types for many resources. Dataset-specific response contracts remain a documented gap; generated placeholders are not observed data.

## Fund and credit migration

The five missing database reads from November now have bounded v2 POSTs.
They cover class statistics, class return distribution, credit market history,
implied rates and portfolio credit returns. Credit market sessions and FIDC
subordination complete the [seven reads](../../api-docs/v2/signed-reads.mdx).
Use a user session in REST or the [dashboard](https://silo-wev.vercel.app/api-directory).
The [release record](../reference/V2_CUTOVER.md) covers deployed versions and
access checks. `my_tier` and `rate_hit` remain internal gateway controls.

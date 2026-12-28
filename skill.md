---
name: silo
description: >
  Retrieve and verify Brazilian public financial data through the read-only
  SILO API or MCP v2. Use for prices, company filings, funds, credit, derivatives,
  macro, market positioning, events and research panels.
---

# SILO v2 for agents

## Connect and make the first call

1. Use the [v2 quickstart](https://octo-98895abd.mintlify.site/api-docs/v2/quickstart.md) or the [documentation index](https://octo-98895abd.mintlify.site/llms.txt). For tool use, connect via Streamable HTTP to `https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-mcp-v2`, then call `tools/list`. The docs MCP at `https://octo-98895abd.mintlify.site/mcp` searches documentation.
2. If using REST, start at `https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-api/v2`. The index lists available resources. `GET /<resource>?help=all`, relative to that base, lists parameters, defaults and supported kinds. For metric definitions and applicability, use `GET /coverage?kind=catalog` or `silo_coverage({"kind":"catalog"})`. Use the gateway's help and tool schemas for v2 request parameters and defaults.
3. Try `silo_search({"q":"petrobras"})` or `GET /search?q=petrobras` without a credential. Choose the identifier that matches the intended entity before fetching its data.

## Clear REST routes and Python

Use an operation route for a specific query. Examples include `GET /macro/series?series=CDI`, `GET /prices/latest?ticker=PETR4`, and `GET /statements/income?identifier=PETR4`. Request `details=true` for applied parameters. [Operation directory](https://octo-98895abd.mintlify.site/api-docs/v2/endpoints.md)

In Python, use `silo.v2.get("macro/series", series="CDI")`, explicitly collect with `max_pages`, then call `to_pandas()` or `to_polars()`. Conversion refuses incomplete results by default and makes no network calls.

For the [additional signed reads](https://octo-98895abd.mintlify.site/api-docs/v2/signed-reads.md), use REST POST with a user session on a matching gateway release. These reads have no MCP tools and reject integration keys. Preserve the JSON body when paging.

## Special Situations

Use `get_forced_sellers`, `get_mark_dispersion` and `get_carveout_and_assembly_radar` with signed-in access. The rows cite dated filings. Forced-seller share refers to identifiable fund-held units. Mark dispersion reports the range relative to the filed peer median. The par trigger is explicitly unavailable.

Call `get_group_fiscal_legal_pulse` with an exact corporate CNPJ, CNPJ root or CNJ process number. A corporate mention records that the notice contains that identifier. Fiscal comparisons use complete retained extracts for exact corporate roots. For a court case without a verified defendant link, the fiscal status reports that the identity is unavailable.

`generate_special_sits_dossier` accepts `INSOLVENCY_DIP` or `REAL_ESTATE_CRI` and a watchlist of those exact identifiers. Read each section's status before citing a row. Use the filed facts as leads for diligence.

## Credentials

If the owner provides a 60-day SILO integration key through a secret store, configure it as a Bearer credential on the same REST or data MCP URL. Verify `meta.tier: pro` on a data call when Pro is required. On `unauthorized`, check expiry or ask the issuer to rotate it.

Anonymous access works without a key and has lower ceilings. For authenticated access, ask the user to sign in at [SILO sign-in](https://silo-wev.vercel.app/signin) and configure their Supabase Auth user access token as `Authorization: Bearer <access token>` in the REST or MCP client. Send it only to the SILO function URLs above. Keep it out of prompts, logs, URLs and committed configuration. An expired or invalid bearer is rejected on data calls. Ask for a fresh token if authentication fails, and check `meta.tier` to confirm the access level when a call succeeds. Pro access is granted separately.

The following **public publishable key** identifies the project. Health checks and sign-in use it. It gives no data access by itself, and the v2 gateway does not need it.

```text
apikey: sb_publishable__yfFQsykAglrvc9GS6_PYw_B24ex437
```

## Answer a research question

1. **Resolve the entity.** Use `silo_search` for names and identifiers. Check the match and the resource's accepted identifier type. Preserve uncertainty if the input is ambiguous.
2. **Check coverage.** Use `silo_coverage` with a dataset list such as `{"dataset":["quotes"]}` before claiming freshness, and compare the requested window with `data_through` and `complete_through`. Check metric applicability before interpreting a missing field. For point-in-time queries, check whether the resource supports `as_of`.
3. **Fetch and continue.** Select the resource and `kind`, inspect the applied parameters in `meta.request`, then follow all relevant pages within the task's scope. In REST follow `next_page_url`; in MCP extract its `cursor` and pass it to the same tool. For a POST continuation, include the original body unchanged. A tier cap makes a result partial. Branch on `error.code` and `error.reason`, not on the message: for `over_limit` with `reason: row_cap` narrow or page, with `tier_cap` narrow or sign in; for `unknown_id` look the id up again. For `429`, respect `Retry-After` when supplied. If a first result is empty, check the identifier, coverage, date window and related resource before concluding that the answer is unavailable.
4. **Calculate and cite.** Compute ratios, ranks and other derived results locally. State units, period and adjustments. Preserve nulls and gaps, and never invent an observation or an identifier match. Cite the request or tool arguments, the source and retrieval date, and available provenance such as `meta.endpoint`, `landed_at` or a source document link. If evidence is still incomplete, say what you checked and what prevents an answer.

For research conventions, see the [v2 researcher guide](https://octo-98895abd.mintlify.site/api-docs/v2/researchers.md).

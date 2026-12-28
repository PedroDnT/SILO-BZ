# Using and maintaining SILO v2

[REST operations](../../api-docs/v2/endpoints.mdx) · [Signed reads](../../api-docs/v2/signed-reads.mdx) · [MCP](../../api-docs/v2/mcp.mdx) · [Dashboard](https://silo-wev.vercel.app/api-directory) · [Python](../../sdk/README.md)

## Change a client

| Interface | Production address |
| --- | --- |
| REST | `https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-api/v2/` |
| MCP · Streamable HTTP | `https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-mcp-v2` |

Keep the hosting prefix `/functions/v1/`. The REST router requires `/v2/`.
Replace the URL in each existing MCP connection, including Claude, then
reconnect and refresh the tool list. The retired server has no redirect.

- **REST.** Start at `GET /v2/` and `GET /v2/coverage/catalog`. Choose a
  [named operation](../../api-docs/v2/operations-openapi.json) or a resource
  with `kind`. Verify identifiers, date ranges, units and coverage. Follow
  `next_page_url` on the same origin and path. Check `meta.tier` and partial
  results before combining pages.
- **MCP.** Expect 14 resource tools, four shortcuts and a dossier. Of the
  former 102 tool names, 95 have corresponding standard reads. Translate
  their inputs and check defaults. The seven remaining reads use REST only.
- **Fund and credit POSTs.** [Sign in](https://silo-wev.vercel.app/signin)
  for the seven forms or send a signed-in or Pro user token. Repeat the
  original JSON body with each cursor. Integration keys and single-call
  payments cannot unlock these reads.
- **Python.** Install `silo-client` 0.11.0 from the repository. Replace
  `view` calls with `silo.v2.get` or `silo.v2.post` and remove `allow_legacy`.
  Supply explicit dates to named time-series helpers.

## Production verification · 28 December 2026

1. [Migration 118 and the analytical rebuild](https://github.com/PedroDnT/SILO-BZ/actions/runs/52390613416)
   removed client access to schema `api`. Direct anonymous reads returned 401
   and direct user reads returned 403. The gateway uses 16 registered
   views and 91 database functions. The local `serve/` adapter has a separate database role.
2. [Gateway 38 and MCP v2 revision 35](https://github.com/PedroDnT/SILO-BZ/actions/runs/52396088389)
   served catalog 103. All 99 operations returned 200 for signed-in and Pro users in the full check.
   Without a token, 69 standard reads returned 200, 23 required sign-in
   (403) and seven required a session (401). The signed-in paging check
   returned 100 then 96 rows in the same order as one Pro response.
   An edited cursor body and a 1,001-row request returned 400.
   Class return distribution and credit market history timed out intermittently
   during concurrent warehouse checks. All seven POSTs passed on the repeat
   run and in the deployed dashboard at mobile and desktop widths.
3. [Retirement](https://github.com/PedroDnT/SILO-BZ/actions/runs/52397895591)
   removed the old MCP and temporary setup functions after the two test
   identities were deleted. Both retired URLs returned 404. MCP v2 listed
   19 tools. All 19 returned results in the Pro check.

## Check a future release

1. Run `python scripts/gen_contracts.py --check`, the Python and Deno tests
   and the [dashboard sync check](https://github.com/PedroDnT/silo-wev#api-directory-and-live-reads).
   Update the gateway grants with changes to the analytical definitions.
   [File 54](../../src/store/analytical/54_api_gateway_access.sql) reconciles
   exact grants and removes direct client privileges on every rebuild.
   Refresh the list with `python scripts/gen_contracts.py --write --only gateway_grants`.
2. Apply analytics first. Verify the catalog and permissions, then dispatch
   `deploy_mcp.yml` with `target=v2`. Both bundles need the gateway credential
   and cursor key. Auth verifies each user session. Keep secrets out of logs.
3. Run `python scripts/smoke_api_v2.py --scope all` with no token. Repeat
   with a user `SILO_TOKEN` and `--expect-tier signed_in`, then with a Pro
   user and `--expect-tier pro`. Use `--scope session` for the seven POSTs
   alone. Check MCP discovery, a live cursor, the dashboard and SDK.
4. The diagnosis Worker renews its own session from `SILO_DIAGNOSIS_AUTH`
   in Worker secrets. Check the engine revision and the authentication gate
   without commissioning a report. If a release fails, restore a compatible
   pair of v2 bundles and keep the client grants revoked.

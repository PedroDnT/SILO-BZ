# SILO v2 release and retirement checklist

[API epic #1052](https://github.com/PedroDnT/SILO-BZ/issues/1052) · [REST](../../api-docs/v2/endpoints.mdx) · [Signed reads](../../api-docs/v2/signed-reads.mdx) · [MCP](../../api-docs/v2/mcp.mdx) · [Dashboard](https://github.com/PedroDnT/silo-wev)

**28 December 2026, Brasília.** Catalog 103 is live after the
[analytics run](https://github.com/PedroDnT/SILO-BZ/actions/runs/52368529410).
The [deployment](https://github.com/PedroDnT/SILO-BZ/actions/runs/52377641823)
published gateway 36 and MCP v2 revision 33. All seven POSTs returned data
for signed-in and Pro users. Missing sessions and integration keys returned
401. A 196-row request returned 100 then 96 rows for signed-in and a single
page for Pro. Changing the cursor body or requesting 1,001 rows returned 400.
[Gateway 37 and MCP v2 revision 34](https://github.com/PedroDnT/SILO-BZ/actions/runs/52381368233)
verify sessions with Auth. PostgREST receives the gateway credential and
a verified ID for users. Both signed tiers passed the seven reads again.
Apply migration 118 only after this transition.

The anonymous smoke test passed all 92 standard cases. Sixty-nine returned
HTTP 200, including three valid empty results. The 23 restricted operations
returned the expected 403. Of 102 old tool names, 95 map to reads in standard
v2 resources. The other seven require a user token over REST. These matches
identify the underlying read. Verify inputs and results for each caller.

## What changes for callers

| Starting point | Move to | Verify |
| --- | --- | --- |
| Direct database discovery | `GET /v2/`, then `GET /v2/coverage/catalog` | Metric definitions survive. The tier limits match the gateway. |
| Named database reads | 92 [operations](../../api-docs/v2/operations-openapi.json) across 14 resources | Compare row grain, dates, units, nulls, coverage and cursor behavior. Both named paths and resource-plus-kind requests use v2. |
| Old MCP client | Streamable HTTP at `/functions/v1/silo-mcp-v2` | Initialize and list 14 resource tools, four shortcuts and one dossier. Map arguments before replaying a read. |
| Additional fund and credit reads | Seven [session-only POSTs](../../api-docs/v2/signed-reads.mdx) | Require a user JWT. No integration key, MCP equivalent or single-call payment. |
| Dashboard | `silo-wev` live views and `/api-directory` | Refresh the directory from the same commit. Keep report extraction dates separate from live coverage. |

The hosting prefix `/functions/v1/` remains part of both v2 URLs.
The local `serve/` adapter and the database catalog have a separate contract.

After final verification, delete the temporary users. Dispatch `retire_v1.yml`
from main with `confirmed=true` to remove only the recorded old MCP and
temporary setup deployments. Check the inventory and both MCP URLs.

## Release order

1. **Check source together.** Run `python scripts/gen_contracts.py --check`,
   the offline Python and gateway tests, and the web directory check in
   [silo-wev](https://github.com/PedroDnT/silo-wev#api-directory-and-live-reads).
   Keep the current deployment revisions and known-good client builds for rollback.
2. **Owner releases v2.** Verify the analytical apply, catalog version and required
   functions first. Confirm `SILO_GATEWAY_JWT` and `SILO_CURSOR_KEY` are configured
   for both functions without logging their values. Dispatch `deploy_mcp.yml` with `target=v2` for both bundles.
   The index check alone cannot validate reads or paging. Follow a live cursor.
   Check both catalog URLs and `silo_coverage` for v2 paths, tier limits,
   preserved metrics and an absence of legacy routing instructions.
3. **Test each identity.** Run `python scripts/smoke_api_v2.py` without a token
   and with a user token and `--expect-tier signed_in`, then `--expect-tier pro`
   with a Pro account. Separately exercise all seven signed POSTs. Verify
   rejection without a user session, identical bodies across pages, HTTP 409
   on changed data and refusal of over-limit requests. Check the new dashboard
   reads against the same release before announcing them.
4. **Check consumers.** The diagnosis Worker renews its session from
   `SILO_DIAGNOSIS_AUTH` in Worker secrets. Verify the deployed engine
   revision. Exercise the Python client, credit demo and benchmark using v2.
5. **Remove direct access.** Apply migration 118 and rebuild analytics.
   Each SQL definition grants its gateway reads. File
   [54](../../src/store/analytical/54_api_gateway_access.sql) revokes
   client grants and reconciles gateway privileges on every rebuild.
   Regenerate its list with `python scripts/gen_gateway_grants.py` after
   changing grants. Test denials for both client roles
   and check the two gateway tiers again before removing the old MCP.

Stop the release on a failed check. Restore the last compatible gateway and
client pair if necessary. Keep callers on v2 during recovery. Attach deployment
revisions and probe outcomes to the rollout record before closing retirement.

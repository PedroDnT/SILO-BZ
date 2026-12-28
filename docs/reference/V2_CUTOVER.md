# SILO v2 release and retirement checklist

[API epic #1052](https://github.com/PedroDnT/SILO-BZ/issues/1052) · [REST](../../api-docs/v2/endpoints.mdx) · [Signed reads](../../api-docs/v2/signed-reads.mdx) · [MCP](../../api-docs/v2/mcp.mdx) · [Dashboard](https://github.com/PedroDnT/silo-wev)

**28 December 2026, Brasília.** Catalog 103 is live after the
[analytics run](https://github.com/PedroDnT/SILO-BZ/actions/runs/52368529410).
The [deployment](https://github.com/PedroDnT/SILO-BZ/actions/runs/52377641823)
published gateway 36 and MCP v2 revision 33. All seven POSTs returned data
for signed-in and Pro users. Missing sessions and integration keys returned
401. A 196-row request returned 100 then 96 rows for signed-in and a single
page for Pro. Changing the cursor body or requesting 1,001 rows returned 400.
The old MCP and direct authenticated access still need removal.

The next release separates user verification from database access.
Apply analytical files 19 and 39 before deploying both Edge bundles. Auth
verifies each session, including cache hits. PostgREST receives the
server-only gateway token and a verified user ID. SQL accepts this ID only
for the dedicated gateway role. Guest sessions have no user ID for data
access. Keep the previous signed path available until both tiers pass.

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
4. **Migrate remaining clients.** Confirm the deployed diagnosis worker has a
   current `SILO_USER_JWT` and a rotation plan. Run a synthetic portfolio
   through diagnosis, the credit demo and the benchmark preflight. Replace
   the demo's original MCP and direct calls. Archive v1 evaluation mode.
   Audit opt-in SDK compatibility, custom hosts, views and notebooks before
   removing the last direct callers. Record traffic and migration results.
5. **Retire old access with owner approval.** Once callers have moved, remove
   only the old hosted `silo-mcp` and verify it stops listing tools. Verify both
   v2 services still answer. Anonymous database reads are already restricted.
   Signed reads rely on authenticated grants. File
   [54](../../src/store/analytical/54_api_gateway_access.sql) copies grants for
   gateway access. Isolate gateway identity and preserve user tier checks,
   auditing and rate enforcement before revoking direct authenticated reads.
   Test denials and successful gateway reads after a fresh analytical apply.

Stop the release on a failed check. Restore the last compatible gateway and
client pair if necessary. Keep callers on v2 during recovery. Attach deployment
revisions and probe outcomes to the rollout record before closing retirement.

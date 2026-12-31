# System

SILO stores Brazilian financial data in Postgres for read-only access.

```
        SOURCES   CVM · B3 · BACEN · IBGE · ANBIMA · FNET · RJ courts · market hosts
                                   │  HTTP pull, never push
                  GitHub Actions   (the ingest compute)
                  fetch → parse → upsert, one audit row per slice
                                   │
                  Supabase Postgres (the only state)
      public   landing tables → normalizing views → dim_/fact_ matviews
      api      views + functions: the contract
           ┌──────────────┬───────────┴──────┬──────────────┬──────────────┐
           ▼              ▼                  ▼              ▼              ▼
   local reads        silo-api/mcp-v2   dashboard/      research job   diagnosis
   serve/             SDK → REST v2     Vercel build    read-only      Cloudflare
   └──────── read api.* ───────┘        └── read public directly ──┘   Worker+Container
```

| Part | Owns |
| --- | --- |
| `src/fetchers` | Shared retries and sessions (`http.py`). A 404 means pending publication. DJEN, Tesouro use sa-east-1 relays `djen-relay`, `tesouro-relay`. |
| `src/parsers` | Typed rows. Bad FI daily rows reject a month. Only `src/cnpj.py` normalizes CNPJs. |
| `src/pipeline` | Slices, the `cvm_ingest_log` audit, the entrypoints. |
| `src/store` | Schema, migrations and `pg_client`, the shared writer and pool factory. |
| `src/store/analytical` | Views, matviews and schema `api`. |
| `src/portfolio` | Diagnosis via authenticated v2, reports and investigation. |
| `deploy/cloudflare` | Worker (separate upload and saved-report tokens, rate limits), engine Container, private R2 traces. |
| `sdk/` | Python v2 client. |
| `.github/workflows` | Schedules, recovery and checks. |

## Boundaries that matter

1. **`api` vs `public`.** REST and MCP access `api` as `api_gateway`. Client roles have no grants. The Evidence dashboard and research job read `public` directly.
2. **Landed vs complete.** `landed_at` is our health; `complete_through` is
   the source's filing calendar.
3. **View vs matview.** A plain view is live; a matview is only as fresh as the
   last analytical apply (see [DATA_FLOW](DATA_FLOW.md#analytical)).
4. **The BDI ratchet.** B3 keeps about 21 business days of lending and flow
   data and publishes no archive. A missed session is lost.
5. **Shared database.** Another application's tables (`messages`, `profiles`,
   `threads`) live in `public`. RLS protects them; this repo does not own them.
6. **Writes.** Natural-key upserts. CDA atomically replaces filed fund-months
   and keeps absent funds. Block 5 appends versions and rejects missing
   holders. FI daily stages months, saves prior rows and requires review
   for removals.
7. **Stateless diagnosis.** The engine keeps no user portfolio in Supabase;
   masked traces go to R2 only ([DECISIONS](DECISIONS.md)).
   Filing detail must match the listed pair and field count.
8. **v2 tiers.** `silo-api` asks `api.my_tier()` for the caller's tier (pro
   is a private `api_user_tier` row: `manual`, or `stripe` from the signed
   `silo-billing` webhook). Supabase Auth verifies each session. Only
   `api_gateway` carries the verified ID to PostgREST. `api.rate_hit()`
   counts by IP for guests and by user ID for members. A cursor is
   HMAC-signed (`SILO_CURSOR_KEY`); a POST cursor needs the first body.
   x402 (`X402_PAY_TO`): a keyless call past a tier limit gets 402 and may
   pay for one call at pro limits (`x402.ts`).

REST and MCP v2 share a public catalog. Seven user-only POSTs stay outside
MCP. [Cutover](../reference/V2_CUTOVER.md) covers deployment and consumers.
[Web](../agents/consumers.md) combines live views and reports. `webapp/` is local.

Deeper: [README](../../README.md), [API](../reference/API.md),
[data modeling](../reference/DATA_MODELING.md).

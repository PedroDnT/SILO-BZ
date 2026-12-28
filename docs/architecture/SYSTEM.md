# System

SILO pulls Brazilian public financial data, keeps it in one Postgres and serves
it read-only. Four infrastructures, four products.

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
   SDK (signed in)    silo-api/mcp-v2   dashboard/      research job   diagnosis
   serve/ (local)     Edge Functions    Vercel build    read-only      Cloudflare
   └──────── read api.* ───────┘        └── read public directly ──┘   Worker+Container
```

| Part | Owns |
| --- | --- |
| `src/fetchers` | Talking to sources, with one retry policy and session holder (`http.py`). A 404 is "not published yet". DJEN, Tesouro use sa-east-1 relays `djen-relay`, `tesouro-relay`. |
| `src/parsers` | Bytes to typed rows. Invalid rows are dropped. CNPJ text is stripped and padded in `src/cnpj.py` only. |
| `src/pipeline` | Slices, the `cvm_ingest_log` audit, the entrypoints. |
| `src/store` | The one writer and pool factory (`pg_client`, also `serve/`'s pool and the scripts' connections), schema, migrations. |
| `src/store/analytical` | Views, matviews and schema `api`. |
| `src/portfolio` | Diagnosis via authenticated v2, reports and investigation. |
| `deploy/cloudflare` | Worker (separate upload and saved-report tokens, rate limits), engine Container, private R2 traces. |
| `sdk/` | Python v2 and opt-in direct reads. |
| `.github/workflows` | Schedules, recovery and checks. |

## Boundaries that matter

1. **`api` vs `public`.** Clients get `api` only;
   `anon` has no grant. The dashboard and the research job connect with privileged
   credentials and read `public` directly, so they are not bound by `api`.
2. **Landed vs complete.** `landed_at` is our health; `complete_through` is
   the source's filing calendar.
3. **View vs matview.** A plain view is live; a matview is only as fresh as the
   last analytical apply (see [DATA_FLOW](DATA_FLOW.md#analytical)).
4. **The BDI ratchet.** B3 keeps about 21 business days of lending and flow
   data and publishes no archive. A missed session is lost.
5. **Shared database.** Another application's tables (`messages`, `profiles`,
   `threads`) live in `public`. RLS protects them; this repo does not own them.
6. **Writes.** Upsert by natural key. Scheduled CDA atomically replaces each
   filed fund-month, keeping absent funds. Block 5 appends whole monthly
   versions and rejects missing holders.
7. **Stateless diagnosis.** The engine keeps no user portfolio in Supabase;
   masked traces go to R2 only ([DECISIONS](DECISIONS.md)).
   Filing detail must match the listed pair and field count.
8. **v2 tiers.** `silo-api` asks `api.my_tier()` for the caller's tier (pro
   is a private `api_user_tier` row: `manual`, or `stripe` from the signed
   `silo-billing` webhook) and counts requests with `api.rate_hit()`.
   Keyless is `ip:`, else `u:`; direct PostgREST is not. A cursor is
   HMAC-signed (`SILO_CURSOR_KEY`); a POST cursor needs the first body.
   x402 (`X402_PAY_TO`): a keyless call past a tier limit gets 402 and may
   pay for one call at pro limits (`x402.ts`).

`webapp/` is not deployed. The v2 REST/MCP preview is live.
Signed POST reads use user grants. Public operations also drive MCP and docs.

Deeper: [README](../../README.md), [API](../reference/API.md),
[data modeling](../reference/DATA_MODELING.md).

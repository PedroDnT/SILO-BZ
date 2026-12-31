// silo-api: the v2 gateway over SILO's schema `api` (docs/planning/API_V2.md).
// Entry point only; the wiring is server.ts and the resources are registry.ts.
// Route after deployment: /functions/v1/silo-api/v2/. A merge does not deploy it.

import "@supabase/functions-js/edge-runtime.d.ts";
import { makeHandler } from "./server.ts";

Deno.serve(makeHandler());

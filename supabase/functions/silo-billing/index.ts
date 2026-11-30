// silo-billing: Stripe subscriptions for people (migration 90, analytical 45).
// Entry point only; the logic is server.ts. Serves at
// https://<project-ref>.supabase.co/functions/v1/silo-billing/{checkout,webhook}.
// A merge deploys nothing: the owner deploys it (deploy_mcp.yml target=billing).

import "@supabase/functions-js/edge-runtime.d.ts";
import { makeHandler } from "./server.ts";

Deno.serve(makeHandler());

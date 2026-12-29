// silo-mcp-v2: a read-only remote MCP server over the silo-api v2 gateway.
// Entry point only; the wiring is server.ts and the behaviour is tools.ts.
// Route after deployment: /functions/v1/silo-mcp-v2. A merge does not deploy it.

import "@supabase/functions-js/edge-runtime.d.ts";
import { makeHandler } from "./server.ts";

Deno.serve(makeHandler());

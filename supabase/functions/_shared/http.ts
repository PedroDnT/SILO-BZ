// Shared HTTP and PostgREST environment helpers for SILO Edge Functions.
//
// Imported via relative paths (`../_shared/http.ts`) by silo-api, silo-mcp,
// and silo-mcp-v2; Supabase's CLI bundles `_shared/` automatically on deploy.
// Public, read-only: only SUPABASE_URL and the public anon / publishable key
// are ever read; a secret key is refused outright.

export interface BridgeConfig {
  /** e.g. https://<ref>.supabase.co/rest/v1, no trailing slash. */
  restUrl: string;
  /** The public anon / publishable key. Never a secret key. */
  anonKey: string;
}

export type EnvGetter = (name: string) => string | undefined;

/**
 * SUPABASE_URL and SUPABASE_ANON_KEY are provided by the Edge Runtime. When a
 * project has moved to the new API keys, SUPABASE_PUBLISHABLE_KEYS (a JSON
 * dictionary) carries the publishable key instead; its `default` entry (or
 * the only entry) is used. A secret / service_role key is never read.
 */
export function configFromEnv(get: EnvGetter): BridgeConfig | { error: string } {
  const base = (get("SUPABASE_URL") ?? "").trim().replace(/\/+$/, "");
  if (!base) return { error: "SUPABASE_URL is not set in the function environment." };
  let key = (get("SUPABASE_ANON_KEY") ?? "").trim();
  if (!key) {
    const raw = get("SUPABASE_PUBLISHABLE_KEYS");
    if (raw) {
      try {
        const dict = JSON.parse(raw) as Record<string, string>;
        key = (dict["default"] ?? Object.values(dict)[0] ?? "").trim();
      } catch {
        return { error: "SUPABASE_PUBLISHABLE_KEYS is not valid JSON." };
      }
    }
  }
  if (!key) return { error: "Neither SUPABASE_ANON_KEY nor SUPABASE_PUBLISHABLE_KEYS is set in the function environment." };
  if (key.startsWith("sb_secret_")) return { error: "Refusing to call the API with a secret key; only the public key is allowed." };
  return { restUrl: `${base}/rest/v1`, anonKey: key };
}

const BASE_ALLOW_HEADERS = "authorization, x-client-info, apikey, content-type, accept";

export function corsHeaders(opts: {
  methods: string;
  extraAllowHeaders?: string[];
  exposeHeaders?: string[];
}): Record<string, string> {
  const allowHeaders = opts.extraAllowHeaders?.length
    ? `${BASE_ALLOW_HEADERS}, ${opts.extraAllowHeaders.join(", ")}`
    : BASE_ALLOW_HEADERS;
  const headers: Record<string, string> = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": opts.methods,
    "Access-Control-Allow-Headers": allowHeaders,
  };
  if (opts.exposeHeaders?.length) {
    headers["Access-Control-Expose-Headers"] = opts.exposeHeaders.join(", ");
  }
  return headers;
}

export const MCP_CORS: Record<string, string> = corsHeaders({
  methods: "POST, GET, DELETE, OPTIONS",
  extraAllowHeaders: ["mcp-session-id", "mcp-protocol-version", "last-event-id"],
  exposeHeaders: ["mcp-session-id", "mcp-protocol-version"],
});

export function withCors(
  cors: Record<string, string>,
  handle: (req: Request) => Promise<Response>,
): (req: Request) => Promise<Response> {
  return async (req: Request) => {
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    const res = await handle(req);
    const headers = new Headers(res.headers);
    for (const [k, v] of Object.entries(cors)) headers.set(k, v);
    return new Response(res.body, { status: res.status, statusText: res.statusText, headers });
  };
}

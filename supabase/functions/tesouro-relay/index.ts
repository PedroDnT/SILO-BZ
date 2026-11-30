// tesouro-relay — fetches the Tesouro Direto prices file from São Paulo for
// the daily ingest (#1201).
//
// Since 2026-11-22 the Tesouro Transparente host refuses TCP connections from
// GitHub's runners (httpx ConnectError), while it serves the same file to
// other networks. Invoked with the header `x-region: sa-east-1`, this function
// runs in Supabase's São Paulo region. The same shape as djen-relay (#846). It
// is not an open relay:
//   - it needs the shared token DJEN_RELAY_TOKEN (header x-relay-token), the
//     project's one relay secret; with no token configured it refuses
//     everything;
//   - it takes no URL, path or query: it GETs one fixed file, CSV_URL;
//   - it returns the host's status, content type and body unchanged, so the
//     caller sees exactly what the host said, a non-200 included. Only its own
//     connect failure carries the header x-relay-unreachable: 1.
// The caller (src/fetchers/tesouro_direto_fetcher.py) uses it only after the
// direct fetch fails to connect, and parses and validates the bytes itself.
//
//   supabase functions deploy tesouro-relay --project-ref zcjbtpxuhdekpwcxmepn --no-verify-jwt

export const CSV_URL =
  "https://www.tesourotransparente.gov.br/ckan/dataset/" +
  "df56aa42-484a-4a59-8184-7676580c81e3/resource/" +
  "796d2059-14e9-44e3-80c9-2d9e30b405c1/download/precotaxatesourodireto.csv";
const USER_AGENT = "SILO-BZ Tesouro Direto ingest (+https://github.com/PedroDnT/SILO-BZ)";

// Set only on the relay's own 502, when it could not connect to the host. An
// upstream 502 passes through without it, so the caller can tell them apart.
export const UNREACHABLE_HEADER = "x-relay-unreachable";

function refuse(status: number, message: string, extra: Record<string, string> = {}): Response {
  return new Response(JSON.stringify({ error: message }), {
    status, headers: { "content-type": "application/json", ...extra },
  });
}

function sameToken(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export async function handle(
  req: Request,
  token = (Deno.env.get("DJEN_RELAY_TOKEN") ?? "").trim(),
  fetcher: typeof fetch = fetch,
): Promise<Response> {
  if (!token) return refuse(503, "relay not configured: DJEN_RELAY_TOKEN is unset");
  // Trimmed on both sides: a secret pasted with a trailing newline is the same secret.
  const given = (req.headers.get("x-relay-token") ?? "").trim();
  if (!sameToken(given, token)) {
    console.warn(`token mismatch: received ${given.length} chars, expected ${token.length}`); // lengths only
    return refuse(401, "bad or missing x-relay-token");
  }
  if (req.method !== "GET") return refuse(405, "GET only");
  if (new URL(req.url).search) return refuse(400, "no query parameters: the relay serves one fixed file");
  let upstream: Response;
  try {
    upstream = await fetcher(CSV_URL, { headers: { "user-agent": USER_AGENT } });
  } catch (e) {
    return refuse(502, `Tesouro host unreachable from the relay: ${e}`, { [UNREACHABLE_HEADER]: "1" });
  }
  return new Response(upstream.body, {
    status: upstream.status,
    headers: {
      "content-type": upstream.headers.get("content-type") ?? "application/octet-stream",
      "x-relay-region": Deno.env.get("SB_REGION") ?? "unknown",
    },
  });
}

if (import.meta.main) Deno.serve((req) => handle(req));

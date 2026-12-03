// Server route for API v2. The browser calls /api/v2/<resource>?..., and this
// route calls the live API with the server-only integration key, so every
// visitor gets Pro limits. The key never reaches the browser.
//
// The CDN caches a good answer for 5 minutes (s-maxage), shared by all
// visitors, so the key's 300 requests a minute go a long way. An error is
// never cached. Rows pass through unchanged.
import type { NextRequest } from "next/server";
import { UPSTREAM_API_BASE } from "@/lib/config";

const SEGMENT = /^[a-z_]+$/;

export async function GET(request: NextRequest, ctx: RouteContext<"/api/v2/[...path]">) {
  const { path } = await ctx.params;
  if (path.length === 0 || !path.every((s) => SEGMENT.test(s))) {
    return Response.json(
      { error: { code: "not_found", message: "Unknown API path." } },
      { status: 404, headers: { "Cache-Control": "no-store" } },
    );
  }

  const key = process.env.SILO_INTEGRATION_KEY;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (key) headers.Authorization = `Bearer ${key}`;

  const target = `${UPSTREAM_API_BASE}/${path.join("/")}${request.nextUrl.search}`;
  const upstream = await fetch(target, { headers, cache: "no-store" });
  let body = await upstream.text();
  if (upstream.ok) body = relativeNextPage(body);

  const out = new Headers({ "Content-Type": upstream.headers.get("Content-Type") ?? "application/json" });
  const retry = upstream.headers.get("Retry-After");
  if (retry) out.set("Retry-After", retry);
  out.set(
    "Cache-Control",
    upstream.ok ? "public, s-maxage=300, stale-while-revalidate=900" : "no-store",
  );
  return new Response(body, { status: upstream.status, headers: out });
}

// The API returns next_page_url as an absolute upstream URL. Make it
// "/v2/<resource>?cursor=...", so the browser follows it through this route.
function relativeNextPage(body: string): string {
  try {
    const env = JSON.parse(body);
    const next = env?.next_page_url;
    if (typeof next === "string" && next.startsWith(`${UPSTREAM_API_BASE}/`)) {
      env.next_page_url = `/v2/${next.slice(UPSTREAM_API_BASE.length + 1)}`;
      return JSON.stringify(env);
    }
  } catch {
    // Not JSON: pass the body through unchanged.
  }
  return body;
}

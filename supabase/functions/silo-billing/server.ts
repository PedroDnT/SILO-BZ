// silo-billing: Stripe subscriptions grant the API v2 Pro tier.
//
//   POST /checkout  A signed-in user (Authorization: Bearer <Supabase access
//                   token>) gets a Stripe Checkout URL for STRIPE_PRICE_ID. The
//                   user id rides on the subscription's metadata.user_id.
//   POST /webhook   Stripe sends customer.subscription.created / updated /
//                   deleted. The Stripe-Signature header is checked (HMAC-SHA256,
//                   5-minute tolerance) before anything is read; then
//                   api.billing_apply() runs with the service role. It adds a
//                   'stripe' Pro row while the subscription is active or
//                   trialing, removes only that row otherwise, and never touches
//                   a row the owner inserted by hand.
//
// Secrets: STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, STRIPE_PRICE_ID, and
// optional SILO_BILLING_RETURN_URL (default the pricing page). Supabase sets
// SUPABASE_URL, SUPABASE_ANON_KEY and SUPABASE_SERVICE_ROLE_KEY.
// A missing secret refuses only the route that needs it (503), so a deploy
// before setup breaks nothing.

export type FetchLike = (input: string, init: RequestInit) => Promise<Response>;

export interface Deps {
  fetchImpl?: FetchLike;
  env?: (name: string) => string | undefined;
  now?: () => number;
}

const STRIPE = "https://api.stripe.com/v1";
const DEFAULT_RETURN = "https://silo-bz-deloslabs.vercel.app/pricing.html";
const TOLERANCE_S = 300;
const HANDLED = new Set(["customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"]);

const CORS: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Access-Control-Allow-Headers": "authorization, content-type",
};

class HttpError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { ...CORS, "Content-Type": "application/json" } });
}

function need(env: (n: string) => string | undefined, ...names: string[]): string[] {
  const values = names.map((n) => env(n)?.trim() ?? "");
  const missing = names.filter((_, i) => !values[i]);
  if (missing.length) throw new HttpError(503, `silo-billing is not set up: missing ${missing.join(", ")}.`);
  return values;
}

function hex(bytes: ArrayBuffer): string {
  return [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Stripe-Signature: t=<unix>,v1=<hex hmac of "t.body">[,v1=...]. Throws 400 when it does not check. */
export async function verifyStripe(raw: string, header: string | null, secret: string, nowMs: number): Promise<void> {
  if (!header) throw new HttpError(400, "Missing Stripe-Signature.");
  const parts = header.split(",").map((p) => p.trim().split("="));
  const t = parts.find(([k]) => k === "t")?.[1];
  const sigs = parts.filter(([k]) => k === "v1").map(([, v]) => v);
  if (!t || !/^\d+$/.test(t) || !sigs.length) throw new HttpError(400, "Malformed Stripe-Signature.");
  if (Math.abs(nowMs / 1000 - Number(t)) > TOLERANCE_S) throw new HttpError(400, "Stripe-Signature timestamp is outside the 5-minute tolerance.");
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const want = hex(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`${t}.${raw}`)));
  // Compare every candidate in full, so the time taken does not depend on where a mismatch is.
  let ok = false;
  for (const s of sigs) {
    let diff = s.length ^ want.length;
    for (let i = 0; i < want.length; i++) diff |= want.charCodeAt(i) ^ (s.charCodeAt(i) || 0);
    if (diff === 0) ok = true;
  }
  if (!ok) throw new HttpError(400, "Stripe-Signature does not match.");
}

async function stripe(fetchImpl: FetchLike, key: string, path: string, form: Record<string, string>): Promise<Record<string, unknown>> {
  const res = await fetchImpl(`${STRIPE}${path}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams(form).toString(),
  });
  const body = await res.json().catch(() => ({})) as Record<string, unknown>;
  if (!res.ok) {
    const msg = (body.error as Record<string, unknown> | undefined)?.message ?? `HTTP ${res.status}`;
    throw new HttpError(502, `Stripe refused ${path}: ${msg}`);
  }
  return body;
}

async function checkout(req: Request, env: (n: string) => string | undefined, fetchImpl: FetchLike): Promise<Response> {
  const [url, anon, key, price] = need(env, "SUPABASE_URL", "SUPABASE_ANON_KEY", "STRIPE_SECRET_KEY", "STRIPE_PRICE_ID");
  const token = req.headers.get("authorization")?.replace(/^Bearer\s+/i, "").trim();
  if (!token) throw new HttpError(401, "Sign in first: send Authorization: Bearer <your SILO access token>.");
  const who = await fetchImpl(`${url.replace(/\/+$/, "")}/auth/v1/user`, { method: "GET", headers: { apikey: anon, Authorization: `Bearer ${token}` } });
  if (!who.ok) throw new HttpError(401, "The access token is not valid or has expired. Sign in again.");
  const user = await who.json() as { id?: string; email?: string; is_anonymous?: boolean };
  if (!user.id || user.is_anonymous) throw new HttpError(401, "A signed-in account is required to subscribe.");
  const back = env("SILO_BILLING_RETURN_URL")?.trim() || DEFAULT_RETURN;
  const form: Record<string, string> = {
    mode: "subscription",
    "line_items[0][price]": price,
    "line_items[0][quantity]": "1",
    client_reference_id: user.id,
    "subscription_data[metadata][user_id]": user.id,
    success_url: `${back}?checkout=success`,
    cancel_url: `${back}?checkout=cancel`,
  };
  if (user.email) form.customer_email = user.email;
  const session = await stripe(fetchImpl, key, "/checkout/sessions", form);
  return json(200, { url: session.url });
}

async function webhook(req: Request, env: (n: string) => string | undefined, fetchImpl: FetchLike, now: number): Promise<Response> {
  const [secret, url, service] = need(env, "STRIPE_WEBHOOK_SECRET", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY");
  const raw = await req.text();
  await verifyStripe(raw, req.headers.get("stripe-signature"), secret, now);
  const event = JSON.parse(raw) as { type?: string; created?: number; data?: { object?: Record<string, unknown> } };
  if (!event.type || !HANDLED.has(event.type)) return json(200, { ignored: event.type ?? null });
  const sub = event.data?.object ?? {};
  const userId = (sub.metadata as Record<string, string> | undefined)?.user_id;
  // A subscription made outside /checkout has no user: acknowledge it, grant nothing.
  if (!userId) return json(200, { ignored: "no metadata.user_id" });
  // Stripe sends events out of order: billing_apply keeps the newest per subscription by this time.
  if (typeof event.created !== "number") throw new HttpError(400, "The event has no created time.");
  const items = (sub.items as { data?: { current_period_end?: number }[] } | undefined)?.data ?? [];
  const end = (sub.current_period_end as number | undefined) ?? items[0]?.current_period_end;
  const res = await fetchImpl(`${url.replace(/\/+$/, "")}/rest/v1/rpc/billing_apply`, {
    method: "POST",
    headers: { apikey: service, Authorization: `Bearer ${service}`, "Content-Type": "application/json", "Content-Profile": "api" },
    body: JSON.stringify({
      p_user_id: userId,
      p_customer_id: sub.customer,
      p_subscription_id: sub.id,
      p_status: event.type === "customer.subscription.deleted" ? "canceled" : sub.status,
      p_event_at: new Date(event.created * 1000).toISOString(),
      p_period_end: typeof end === "number" ? new Date(end * 1000).toISOString() : null,
    }),
  });
  const text = await res.text();
  // Only billing_apply's own refusal (SQLSTATE 22023) can never succeed, so only it is acknowledged.
  // Any other failure (a 5xx, or a 4xx such as a function missing from the schema cache) is 503,
  // so Stripe retries the event instead of losing it.
  if (!res.ok) {
    let code: unknown = null;
    try {
      code = (JSON.parse(text) as { code?: unknown }).code;
    } catch { /* not JSON: not a refusal */ }
    if (res.status === 400 && code === "22023") {
      console.error(`billing_apply refused ${sub.id}: ${text}`);
      return json(200, { refused: text });
    }
    throw new HttpError(503, `billing_apply failed (HTTP ${res.status}); Stripe will retry.`);
  }
  return json(200, { tier: JSON.parse(text) });
}

export function makeHandler(deps: Deps = {}): (req: Request) => Promise<Response> {
  const fetchImpl: FetchLike = deps.fetchImpl ?? ((input, init) => fetch(input, init));
  const env = deps.env ?? ((name: string) => Deno.env.get(name));
  const now = deps.now ?? (() => Date.now());
  return async (req: Request) => {
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    const path = new URL(req.url).pathname.replace(/\/+$/, "").split("/").pop();
    try {
      if (req.method !== "POST") throw new HttpError(405, "Use POST.");
      if (path === "checkout") return await checkout(req, env, fetchImpl);
      if (path === "webhook") return await webhook(req, env, fetchImpl, now());
      throw new HttpError(404, "No such path. Use /checkout or /webhook.");
    } catch (e) {
      if (e instanceof HttpError) return json(e.status, { error: e.message });
      return json(500, { error: `Unexpected error: ${e instanceof Error ? e.message : String(e)}` });
    }
  };
}

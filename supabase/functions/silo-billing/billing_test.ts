// Offline tests for silo-billing (server.ts). fetch is stubbed: no Stripe, no database.
//
//   cd supabase/functions/silo-billing && deno test --allow-env

import { assert, assertEquals, assertStringIncludes } from "@std/assert";
import { makeHandler, verifyStripe } from "./server.ts";

const NOW = 1_800_000_000_000;
const ENV: Record<string, string> = {
  SUPABASE_URL: "https://example-ref.supabase.co",
  SUPABASE_ANON_KEY: "anon",
  SUPABASE_SERVICE_ROLE_KEY: "service",
  STRIPE_SECRET_KEY: "sk_test_x",
  STRIPE_WEBHOOK_SECRET: "whsec_test",
  STRIPE_PRICE_ID: "price_123",
};
const BASE = "https://example-ref.supabase.co/functions/v1/silo-billing";
const USER = "746aaba6-0000-4000-8000-000000000001";

interface Call {
  url: string;
  headers: Headers;
  body: string;
}

function run(opts: { env?: Record<string, string>; user?: Record<string, unknown> | null; rpc?: { status: number; body: string } } = {}) {
  const calls: Call[] = [];
  const env = { ...ENV, ...(opts.env ?? {}) };
  const fetchImpl = (url: string, init: RequestInit): Promise<Response> => {
    calls.push({ url, headers: new Headers(init.headers), body: String(init.body ?? "") });
    if (url.endsWith("/auth/v1/user")) {
      return Promise.resolve(opts.user === null ? new Response("{}", { status: 401 }) : Response.json(opts.user ?? { id: USER, email: "a@b.c" }));
    }
    if (url.endsWith("/checkout/sessions")) return Promise.resolve(Response.json({ url: "https://checkout.stripe.com/c/pay/cs_test" }));
    if (url.endsWith("/rpc/billing_apply")) {
      const r = opts.rpc ?? { status: 200, body: '"pro"' };
      return Promise.resolve(new Response(r.body, { status: r.status }));
    }
    return Promise.reject(new Error(`unexpected ${url}`));
  };
  return { calls, handler: makeHandler({ fetchImpl, env: (n) => env[n], now: () => NOW }) };
}

async function signed(body: string, secret = ENV.STRIPE_WEBHOOK_SECRET, t = NOW / 1000): Promise<string> {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`${t}.${body}`)));
  return `t=${t},v1=${[...sig].map((b) => b.toString(16).padStart(2, "0")).join("")}`;
}

function event(type: string, status: string, metadata: Record<string, string> = { user_id: USER }): string {
  return JSON.stringify({
    type,
    created: 1_801_000_000,
    data: { object: { id: "sub_1", customer: "cus_1", status, metadata, items: { data: [{ current_period_end: 1_802_000_000 }] } } },
  });
}

async function post(handler: (r: Request) => Promise<Response>, path: string, body: string, headers: Record<string, string> = {}) {
  const res = await handler(new Request(`${BASE}/${path}`, { method: "POST", body, headers }));
  return { res, json: await res.json() };
}

Deno.test("checkout: a signed-in user gets a Stripe Checkout URL, with the user id on the subscription", async () => {
  const { handler, calls } = run();
  const { res, json } = await post(handler, "checkout", "", { Authorization: "Bearer user-token" });
  assertEquals(res.status, 200);
  assertEquals(json.url, "https://checkout.stripe.com/c/pay/cs_test");
  assertEquals(calls[0].headers.get("authorization"), "Bearer user-token");
  const form = new URLSearchParams(calls[1].body);
  assertEquals(calls[1].headers.get("authorization"), "Bearer sk_test_x");
  assertEquals(form.get("mode"), "subscription");
  assertEquals(form.get("line_items[0][price]"), "price_123");
  assertEquals(form.get("subscription_data[metadata][user_id]"), USER);
  assertEquals(form.get("customer_email"), "a@b.c");
  assertStringIncludes(form.get("success_url")!, "pricing.html?checkout=success");
});

Deno.test("checkout: no token, a bad token, or an anonymous sign-in is 401 and Stripe is never called", async () => {
  for (const [headers, user] of [[{}, undefined], [{ Authorization: "Bearer bad" }, null], [{ Authorization: "Bearer anon" }, { id: USER, is_anonymous: true }]] as const) {
    const { handler, calls } = run({ user: user as Record<string, unknown> | null | undefined });
    const { res } = await post(handler, "checkout", "", headers as Record<string, string>);
    assertEquals(res.status, 401);
    assertEquals(calls.filter((c) => c.url.includes("stripe")).length, 0);
  }
});

Deno.test("webhook: a signed subscription event calls billing_apply with the service role", async () => {
  const { handler, calls } = run();
  const body = event("customer.subscription.updated", "active");
  const { res, json } = await post(handler, "webhook", body, { "Stripe-Signature": await signed(body) });
  assertEquals(res.status, 200);
  assertEquals(json.tier, "pro");
  const rpc = calls.find((c) => c.url.endsWith("/rpc/billing_apply"))!;
  assertEquals(rpc.headers.get("authorization"), "Bearer service");
  assertEquals(rpc.headers.get("content-profile"), "api");
  assertEquals(JSON.parse(rpc.body), {
    p_user_id: USER,
    p_customer_id: "cus_1",
    p_subscription_id: "sub_1",
    p_status: "active",
    p_event_at: new Date(1_801_000_000 * 1000).toISOString(),
    p_period_end: new Date(1_802_000_000 * 1000).toISOString(),
  });
});

Deno.test("webhook: a deleted subscription is applied as canceled", async () => {
  const { handler, calls } = run({ rpc: { status: 200, body: '"signed_in"' } });
  const body = event("customer.subscription.deleted", "active");
  const { json } = await post(handler, "webhook", body, { "Stripe-Signature": await signed(body) });
  assertEquals(json.tier, "signed_in");
  assertEquals(JSON.parse(calls[0].body).p_status, "canceled");
});

Deno.test("webhook: a bad, missing, or stale signature is 400 and nothing is applied", async () => {
  const body = event("customer.subscription.updated", "active");
  for (const sig of [await signed(body, "whsec_other"), undefined, await signed(body, ENV.STRIPE_WEBHOOK_SECRET, NOW / 1000 - 600), "t=1,v1=zz"]) {
    const { handler, calls } = run();
    const { res } = await post(handler, "webhook", body, sig ? { "Stripe-Signature": sig } : {});
    assertEquals(res.status, 400);
    assertEquals(calls.length, 0);
  }
  // The body is part of what is signed: an edited body fails.
  const { handler } = run();
  const { res } = await post(handler, "webhook", body.replace("active", "trialing"), { "Stripe-Signature": await signed(body) });
  assertEquals(res.status, 400);
});

Deno.test("webhook: other events, and a subscription with no user, are acknowledged and grant nothing", async () => {
  for (const body of [JSON.stringify({ type: "invoice.paid", data: { object: {} } }), event("customer.subscription.created", "active", {})]) {
    const { handler, calls } = run();
    const { res, json } = await post(handler, "webhook", body, { "Stripe-Signature": await signed(body) });
    assertEquals(res.status, 200);
    assert("ignored" in json);
    assertEquals(calls.length, 0);
  }
});

Deno.test("webhook: any failure but a 22023 refusal is 503 so Stripe retries; the refusal is acknowledged", async () => {
  const body = event("customer.subscription.updated", "active");
  for (const rpc of [
    { status: 503, body: "{}" },
    // PostgREST before its schema cache knows the function: a 4xx that must still retry.
    { status: 404, body: '{"code":"PGRST202","message":"Could not find the function api.billing_apply"}' },
    { status: 400, body: "not json" },
    { status: 401, body: '{"code":"42501"}' },
  ]) {
    const down = run({ rpc });
    assertEquals((await post(down.handler, "webhook", body, { "Stripe-Signature": await signed(body) })).res.status, 503, rpc.body);
  }
  const refused = run({ rpc: { status: 400, body: '{"code":"22023","message":"belongs to another user"}' } });
  const r = await post(refused.handler, "webhook", body, { "Stripe-Signature": await signed(body) });
  assertEquals(r.res.status, 200);
  assertStringIncludes(r.json.refused, "another user");
});

Deno.test("a missing secret refuses only the route that needs it", async () => {
  const { handler } = run({ env: { STRIPE_WEBHOOK_SECRET: "" } });
  const hook = await post(handler, "webhook", "{}");
  assertEquals(hook.res.status, 503);
  assertStringIncludes(hook.json.error, "STRIPE_WEBHOOK_SECRET");
  assertEquals((await post(handler, "checkout", "", { Authorization: "Bearer t" })).res.status, 200);
});

Deno.test("verifyStripe accepts any one matching v1 among several", async () => {
  const body = "{}";
  const good = (await signed(body)).split(",")[1];
  await verifyStripe(body, `t=${NOW / 1000},v1=${"0".repeat(64)},${good}`, ENV.STRIPE_WEBHOOK_SECRET, NOW);
});

Deno.test("webhook: an event with no created time is 400 and nothing is applied", async () => {
  const body = JSON.stringify({ ...JSON.parse(event("customer.subscription.updated", "active")), created: undefined });
  const { handler, calls } = run();
  const { res } = await post(handler, "webhook", body, { "Stripe-Signature": await signed(body) });
  assertEquals(res.status, 400);
  assertEquals(calls.length, 0);
});

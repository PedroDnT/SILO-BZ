// Offline tests for x402 pay per call (x402.ts). fetch is stubbed: no network,
// no database, no facilitator.
//
//   deno test --allow-env supabase/functions/silo-api/

import { assert, assertEquals, assertStringIncludes } from "@std/assert";
import { makeHandler } from "./server.ts";
import type { Freshness } from "./provenance.ts";
import type { Gate } from "./tier.ts";
import { BASE_SEPOLIA, BASE_SEPOLIA_USDC, requirements, x402FromEnv } from "./x402.ts";

const PAY_TO = "0x209693Bc6afc0C5328bA36FaF03C514EF312287C";
const BASE_ENV: Record<string, string> = {
  SUPABASE_URL: "https://example-ref.supabase.co/",
  SUPABASE_ANON_KEY: "test-anon-key",
  SILO_CURSOR_KEY: "test-cursor-key",
  X402_PAY_TO: PAY_TO,
};
const BASE = "https://example-ref.supabase.co/functions/v1/silo-api";
const FRESH: Freshness = () => Promise.resolve(new Map([["quotes", "2026-10-30"]]));
const OPEN: Gate = {
  tier: (ctx) => Promise.resolve(ctx.bearer ? "signed_in" : "anonymous"),
  hit: () => Promise.resolve(1),
};
// Six months of daily prices: wider than the anonymous tier's 3 months (forbidden_for_tier).
const WIDE = "/v2/prices?id=PETR4&from=2026-01-01&to=2026-06-30";
const ROWS = [{ ticker: "PETR4", trade_date: "2026-06-30", close: 30 }];

interface Call {
  url: string;
  body: string;
  auth: string | null;
}

function b64(value: unknown): string {
  return btoa(JSON.stringify(value));
}

function unb64(text: string): Record<string, unknown> {
  return JSON.parse(atob(text));
}

/** A signed payment for the terms this server asks (the facilitator stub decides if it is valid). */
function payment(overrides: Record<string, unknown> = {}): string {
  const accepted = { ...requirements(x402FromEnv((n) => BASE_ENV[n])!), ...overrides };
  return b64({ x402Version: 2, accepted, payload: { signature: "0xsig", authorization: { from: "0xbuyer" } } });
}

async function call(
  path: string,
  opts: {
    headers?: Record<string, string>;
    env?: Record<string, string>;
    verify?: Record<string, unknown>;
    settle?: Record<string, unknown>;
    data?: { status: number; body: string };
    refuse?: boolean;
  } = {},
) {
  const calls: Call[] = [];
  const fetchImpl = (input: string, init: RequestInit): Promise<Response> => {
    const url = String(input);
    calls.push({ url, body: String(init.body ?? ""), auth: new Headers(init.headers).get("authorization") });
    const reply = (status: number, body: unknown) =>
      Promise.resolve(new Response(typeof body === "string" ? body : JSON.stringify(body), { status, headers: { "content-type": "application/json" } }));
    if (opts.refuse && url.includes("/x402/")) return reply(401, { errorType: "unauthorized", errorMessage: "bad key" });
    if (url.endsWith("/facilitator/verify") || url.endsWith("/x402/verify")) return reply(200, opts.verify ?? { isValid: true, payer: "0xbuyer" });
    if (url.endsWith("/facilitator/settle") || url.endsWith("/x402/settle")) {
      return reply(200, opts.settle ?? { success: true, transaction: "0xtx", network: BASE_SEPOLIA, payer: "0xbuyer" });
    }
    const data = opts.data ?? { status: 200, body: JSON.stringify(ROWS) };
    return reply(data.status, data.body);
  };
  const env = { ...BASE_ENV, ...(opts.env ?? {}) };
  const handler = makeHandler({ freshness: FRESH, fetchImpl, env: (n) => env[n], gate: OPEN });
  const res = await handler(new Request(`${BASE}${path}`, { headers: opts.headers ?? {} }));
  return { res, json: await res.json(), calls };
}

const facilitatorCalls = (calls: Call[]) => calls.filter((c) => c.url.includes("/facilitator/")).map((c) => c.url.split("/").pop());

Deno.test("x402 off (no X402_PAY_TO): a tier limit is forbidden_for_tier, as before", async () => {
  const { res, json } = await call(WIDE, { env: { X402_PAY_TO: "" } });
  assertEquals(res.status, 403);
  assertEquals(json.error.code, "forbidden_for_tier");
  assertEquals(res.headers.get("PAYMENT-REQUIRED"), null);
});

Deno.test("x402: a keyless call within the free tier is served free, with no 402", async () => {
  const { res, json, calls } = await call("/v2/prices?id=PETR4&from=2026-05-01&to=2026-06-30");
  assertEquals(res.status, 200);
  assertEquals(json.meta.tier, "anonymous");
  assertEquals(facilitatorCalls(calls), []);
});

Deno.test("x402: a keyless call over a tier limit is 402 with PAYMENT-REQUIRED, and no data call", async () => {
  const { res, json, calls } = await call(WIDE);
  assertEquals(res.status, 402);
  assertEquals(json.error.code, "payment_required");
  assertStringIncludes(json.error.message, "3 months");
  assertStringIncludes(json.error.message, "US$0.02");
  assertEquals(json.error.target, "from");
  const req = unb64(res.headers.get("PAYMENT-REQUIRED")!);
  assertEquals(req.x402Version, 2);
  const accepts = req.accepts as Record<string, unknown>[];
  assertEquals(accepts.length, 1);
  assertEquals(accepts[0], {
    scheme: "exact",
    network: BASE_SEPOLIA,
    amount: "20000",
    asset: BASE_SEPOLIA_USDC,
    payTo: PAY_TO,
    maxTimeoutSeconds: 60,
    extra: { name: "USDC", version: "2" },
  });
  assertEquals((req.resource as Record<string, unknown>).url, `${BASE}${WIDE}`);
  assertEquals(calls.length, 0, "the window is refused before any call");
});

Deno.test("x402: resource.url is the public URL when the Edge runtime sees an internal one", async () => {
  const handler = makeHandler({ freshness: FRESH, env: (n) => BASE_ENV[n], gate: OPEN, fetchImpl: () => Promise.reject(new Error("no call")) });
  const res = await handler(new Request(`http://example-ref.supabase.co/silo-api${WIDE}`));
  assertEquals(res.status, 402);
  assertEquals((unb64(res.headers.get("PAYMENT-REQUIRED")!).resource as Record<string, unknown>).url, `${BASE}${WIDE}`);
});

Deno.test("x402: a resource not on the paid list keeps forbidden_for_tier", async () => {
  const { res, json } = await call("/v2/derivatives?kind=di_settlement&from=2026-01-01&to=2026-06-30");
  assertEquals(res.status, 403);
  assertEquals(json.error.code, "forbidden_for_tier");
});

Deno.test("x402: a signed-in caller is never offered a payment, and a payment header is ignored", async () => {
  const signed = { Authorization: "Bearer eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYXV0aGVudGljYXRlZCJ9.sig" };
  const wider = "/v2/prices?id=PETR4&from=2023-01-01&to=2026-06-30"; // wider than 24 months
  const { res, json, calls } = await call(wider, { headers: { ...signed, "PAYMENT-SIGNATURE": payment() } });
  assertEquals(res.status, 403);
  assertEquals(json.error.code, "forbidden_for_tier");
  assertEquals(facilitatorCalls(calls), []);
});

Deno.test("x402: a valid payment is verified, served at pro limits, then settled, with PAYMENT-RESPONSE", async () => {
  const { res, json, calls } = await call(WIDE, { headers: { "PAYMENT-SIGNATURE": payment() } });
  assertEquals(res.status, 200);
  assertEquals(json.meta.tier, "pro");
  assertEquals(json.meta.payment, "x402");
  assertEquals(json.data.length, 1);
  assertEquals(facilitatorCalls(calls), ["verify", "settle"], "verify before the data, settle after it");
  const order = calls.map((c) => c.url.split("/").pop());
  assert(order.indexOf("verify") < order.findIndex((u) => u === "quote_history"), "verified before the data call");
  const sent = JSON.parse(calls.find((c) => c.url.endsWith("/verify"))!.body);
  assertEquals(sent.x402Version, 2);
  assertEquals(sent.paymentRequirements.payTo, PAY_TO);
  assertEquals(sent.paymentPayload.payload.signature, "0xsig");
  const receipt = unb64(res.headers.get("PAYMENT-RESPONSE")!);
  assertEquals(receipt.success, true);
  assertEquals(receipt.transaction, "0xtx");
});

Deno.test("x402: a payment that does not verify is 402 with the reason, and nothing is served", async () => {
  const { res, json, calls } = await call(WIDE, {
    headers: { "PAYMENT-SIGNATURE": payment() },
    verify: { isValid: false, invalidReason: "insufficient_funds" },
  });
  assertEquals(res.status, 402);
  assertStringIncludes(json.error.message, "insufficient_funds");
  assertEquals(facilitatorCalls(calls), ["verify"]);
  assertEquals(calls.filter((c) => !c.url.includes("/facilitator/")).length, 0, "no data call");
});

Deno.test("x402: a payment for other terms is refused before the facilitator", async () => {
  const { res, json, calls } = await call(WIDE, { headers: { "PAYMENT-SIGNATURE": payment({ amount: "1" }) } });
  assertEquals(res.status, 402);
  assertStringIncludes(json.error.message, "does not match");
  assertEquals(calls.length, 0);
  const junk = await call(WIDE, { headers: { "PAYMENT-SIGNATURE": "not base64 json" } });
  assertEquals(junk.res.status, 402);
  assertEquals(junk.json.error.target, "PAYMENT-SIGNATURE");
});

Deno.test("x402: a paid call that fails is not settled (an error is never charged)", async () => {
  const pg = { code: "22023", message: "quote_history: refused, unknown ticker ZZZZ9", details: "reason=unknown_ticker", hint: null };
  const { res, json, calls } = await call("/v2/prices?id=ZZZZ9&from=2026-01-01&to=2026-06-30", {
    headers: { "PAYMENT-SIGNATURE": payment() },
    data: { status: 400, body: JSON.stringify(pg) },
  });
  assertEquals(res.status, 404);
  assertEquals(json.error.code, "unknown_id");
  assertEquals(facilitatorCalls(calls), ["verify"], "verified, never settled");
  assertEquals(res.headers.get("PAYMENT-RESPONSE"), null);
});

Deno.test("x402: a failed settle is 402 and the rows are withheld", async () => {
  const { res, json } = await call(WIDE, {
    headers: { "PAYMENT-SIGNATURE": payment() },
    settle: { success: false, errorReason: "invalid_nonce", transaction: "", network: BASE_SEPOLIA },
  });
  assertEquals(res.status, 402);
  assertStringIncludes(json.error.message, "invalid_nonce");
  assertEquals("data" in json, false);
  assertEquals(unb64(res.headers.get("PAYMENT-RESPONSE")!).success, false);
});

Deno.test("x402: a wrong setting refuses only a call that pays; the free tier is still served", async () => {
  const env = { X402_PAY_TO: "not-an-address" };
  const free = await call("/v2/prices?id=PETR4&from=2026-05-01&to=2026-06-30", { env });
  assertEquals(free.res.status, 200);
  const limit = await call(WIDE, { env });
  assertEquals(limit.json.error.code, "forbidden_for_tier", "no payment offered while the setting is wrong");
  const paid = await call(WIDE, { env, headers: { "PAYMENT-SIGNATURE": payment() } });
  assertEquals(paid.res.status, 503);
  assertStringIncludes(paid.json.error.message, "X402_PAY_TO");
});

Deno.test("x402: CORS lets a browser send PAYMENT-SIGNATURE and read the two payment headers", async () => {
  const handler = makeHandler({ freshness: FRESH, env: (n) => BASE_ENV[n], gate: OPEN });
  const res = await handler(new Request(`${BASE}/v2/prices`, { method: "OPTIONS" }));
  assertStringIncludes(res.headers.get("Access-Control-Allow-Headers")!, "payment-signature");
  assertStringIncludes(res.headers.get("Access-Control-Expose-Headers")!, "PAYMENT-REQUIRED");
  assertStringIncludes(res.headers.get("Access-Control-Expose-Headers")!, "PAYMENT-RESPONSE");
});

/** A CDP-style Ed25519 key: base64 of seed (32 bytes) + public key (32 bytes), and the public key to check with. */
async function cdpKey(): Promise<{ secret: string; pub: CryptoKey }> {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]) as CryptoKeyPair;
  const pkcs8 = new Uint8Array(await crypto.subtle.exportKey("pkcs8", pair.privateKey));
  const raw = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  const both = new Uint8Array(64);
  both.set(pkcs8.slice(16, 48));
  both.set(raw, 32);
  return { secret: btoa(String.fromCharCode(...both)), pub: pair.publicKey };
}

function unb64url(part: string): Uint8Array<ArrayBuffer> {
  const bin = atob(part.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (part.length % 4)) % 4));
  const out = new Uint8Array(new ArrayBuffer(bin.length));
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

Deno.test("x402 with a CDP key: verify and settle go to CDP with a signed EdDSA JWT bound to each path", async () => {
  const { secret, pub } = await cdpKey();
  const env = { X402_CDP_KEY_ID: "key-id-1", X402_CDP_KEY_SECRET: secret };
  const { res, calls } = await call(WIDE, { env, headers: { "PAYMENT-SIGNATURE": payment() } });
  assertEquals(res.status, 200);
  const paid = calls.filter((c) => c.url.includes("/x402/"));
  assertEquals(paid.map((c) => c.url), [
    "https://api.cdp.coinbase.com/platform/v2/x402/verify",
    "https://api.cdp.coinbase.com/platform/v2/x402/settle",
  ]);
  for (const c of paid) {
    const [h, b, sig] = c.auth!.replace(/^Bearer /, "").split(".");
    const head = JSON.parse(new TextDecoder().decode(unb64url(h)));
    const claims = JSON.parse(new TextDecoder().decode(unb64url(b)));
    assertEquals([head.alg, head.kid], ["EdDSA", "key-id-1"]);
    assertEquals([claims.iss, claims.sub, claims.aud[0]], ["cdp", "key-id-1", "cdp_service"]);
    assertEquals(claims.uri, `POST api.cdp.coinbase.com/platform/v2/x402/${c.url.split("/").pop()}`);
    assertEquals(claims.exp - claims.nbf, 120);
    assert(await crypto.subtle.verify({ name: "Ed25519" }, pub, unb64url(sig), new TextEncoder().encode(`${h}.${b}`)), "signature checks");
  }
});

Deno.test("x402 with a CDP key: a refused key is 503 with the reason, and nothing is served", async () => {
  const { secret } = await cdpKey();
  const env = { X402_CDP_KEY_ID: "key-id-1", X402_CDP_KEY_SECRET: secret };
  const { res, json, calls } = await call(WIDE, { env, headers: { "PAYMENT-SIGNATURE": payment() }, refuse: true });
  assertEquals(res.status, 503);
  assertStringIncludes(json.error.message, "HTTP 401");
  assertStringIncludes(json.error.message, "unauthorized");
  assertEquals(calls.filter((c) => !c.url.includes("/x402/")).length, 0, "no data call");
});

Deno.test("x402: a half-set or wrong CDP key refuses only a paid call", async () => {
  const envs: Record<string, string>[] = [{ X402_CDP_KEY_ID: "key-id-1" }, { X402_CDP_KEY_ID: "k", X402_CDP_KEY_SECRET: btoa("short") }];
  for (const env of envs) {
    const paid = await call(WIDE, { env, headers: { "PAYMENT-SIGNATURE": payment() } });
    assertEquals(paid.res.status, 503);
    assertStringIncludes(paid.json.error.message, "X402_CDP_KEY");
  }
});

Deno.test("x402: the 402 carries Bazaar discovery: a GET with the call's own query, and a plain description", async () => {
  const { res } = await call(WIDE);
  const req = unb64(res.headers.get("PAYMENT-REQUIRED")!);
  const bazaar = (req.extensions as Record<string, Record<string, Record<string, Record<string, unknown>>>>).bazaar;
  assertEquals(bazaar.info.input, { type: "http", method: "GET", queryParams: { id: "PETR4", from: "2026-01-01", to: "2026-06-30" } });
  assertEquals(bazaar.schema.$schema as unknown, "https://json-schema.org/draft/2020-12/schema");
  const resource = req.resource as Record<string, unknown>;
  assertStringIncludes(String(resource.description), "B3");
  assertEquals(resource.serviceName, "SILO");
});

Deno.test("x402 on Base mainnet: the asset's EIP-712 name is USD Coin, which the buyer signs with", async () => {
  const { res } = await call(WIDE, { env: { X402_NETWORK: "eip155:8453", X402_ASSET: "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913" } });
  const accepts = unb64(res.headers.get("PAYMENT-REQUIRED")!).accepts as Record<string, unknown>[];
  assertEquals(accepts[0].network, "eip155:8453");
  assertEquals(accepts[0].extra, { name: "USD Coin", version: "2" });
});

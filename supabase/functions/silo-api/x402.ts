// silo-api: x402 pay per call, on a test network first (owner decision 2026-11-28).
//
// The free tiers stay as they are. A keyless call to a paid resource that meets
// a tier limit (forbidden_for_tier, or over_limit tier_cap) gets HTTP 402
// payment_required instead, with a PAYMENT-REQUIRED header: base64 JSON of the
// x402 v2 PaymentRequired object (github.com/x402-foundation/x402,
// specs/x402-specification-v2.md and specs/transports-v2/http.md). The caller
// signs one payment and sends the same request again with PAYMENT-SIGNATURE.
// That one call is then served at the pro tier's gateway limits.
//
// Order (the "authorization" flow): verify at the facilitator, serve, then
// settle only after a 200. An error is never charged: nothing is settled
// unless the data was served. A failed settle is 402 and the data is withheld.
// The response carries PAYMENT-RESPONSE (base64 SettlementResponse).
//
// Off unless X402_PAY_TO is set, so a deploy without it changes nothing.
// The SQL still sees the caller as anonymous (no Bearer reaches PostgREST), so
// SQL-side ceilings such as option_chain's still apply to a paid call.

import { ApiError } from "./errors.ts";
import type { FetchLike } from "./postgrest.ts";

/** Base Sepolia USDC (EIP-3009). Domain name "USDC", version "2". */
export const BASE_SEPOLIA = "eip155:84532";
export const BASE_SEPOLIA_USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e";
export const TEST_FACILITATOR = "https://x402.org/facilitator";
/** The CDP facilitator (owner decision 2026-11-30): verify and settle need a CDP API key (Ed25519). */
export const CDP_FACILITATOR = "https://api.cdp.coinbase.com/platform/v2/x402";

export interface X402Config {
  payTo: string;
  network: string;
  asset: string;
  /** Atomic units of the asset; USDC has 6 decimals, so 20000 is US$0.02. */
  amount: string;
  /** EIP-712 domain name of the asset: "USDC" on Base Sepolia, "USD Coin" on Base mainnet. */
  assetName: string;
  facilitator: string;
  resources: Set<string>;
  maxTimeoutSeconds: number;
  /** CDP API key for the facilitator's Bearer JWT; null for a facilitator that takes no key. */
  cdp: { keyId: string; seed: Uint8Array<ArrayBuffer> } | null;
}

export interface PaymentRequirements {
  scheme: "exact";
  network: string;
  amount: string;
  asset: string;
  payTo: string;
  maxTimeoutSeconds: number;
  extra: { name: string; version: string };
}

/** The config from the environment, or null when x402 is off (no X402_PAY_TO). */
export function x402FromEnv(env: (name: string) => string | undefined): X402Config | null {
  const payTo = env("X402_PAY_TO")?.trim();
  if (!payTo) return null;
  if (!/^0x[0-9a-fA-F]{40}$/.test(payTo)) throw new Error(`X402_PAY_TO must be a 0x address of 40 hex digits, got ${payTo}`);
  const amount = env("X402_AMOUNT")?.trim() || "20000";
  if (!/^[1-9][0-9]*$/.test(amount)) throw new Error(`X402_AMOUNT must be a positive whole number of atomic units, got ${amount}`);
  const keyId = env("X402_CDP_KEY_ID")?.trim() || "";
  const keySecret = env("X402_CDP_KEY_SECRET")?.trim() || "";
  if (!keyId !== !keySecret) throw new Error("Set both X402_CDP_KEY_ID and X402_CDP_KEY_SECRET, or neither.");
  const cdp = keyId ? { keyId, seed: ed25519Seed(keySecret) } : null;
  const network = env("X402_NETWORK")?.trim() || BASE_SEPOLIA;
  const resources = (env("X402_RESOURCES")?.trim() || "prices,statements,macro").split(",").map((s) => s.trim()).filter(Boolean);
  return {
    payTo,
    network,
    asset: env("X402_ASSET")?.trim() || BASE_SEPOLIA_USDC,
    amount,
    assetName: env("X402_ASSET_NAME")?.trim() || (network === BASE_SEPOLIA ? "USDC" : "USD Coin"),
    facilitator: (env("X402_FACILITATOR")?.trim() || (cdp ? CDP_FACILITATOR : TEST_FACILITATOR)).replace(/\/+$/, ""),
    resources: new Set(resources),
    maxTimeoutSeconds: 60,
    cdp,
  };
}

/** A CDP Ed25519 secret is base64 of 64 bytes: the 32-byte seed, then the public key. */
function ed25519Seed(secret: string): Uint8Array<ArrayBuffer> {
  let bytes: Uint8Array;
  try {
    bytes = Uint8Array.from(atob(secret), (ch) => ch.charCodeAt(0));
  } catch {
    throw new Error("X402_CDP_KEY_SECRET is not base64. Create an Ed25519 CDP secret API key.");
  }
  if (bytes.length !== 64) throw new Error(`X402_CDP_KEY_SECRET must be an Ed25519 key (64 bytes), got ${bytes.length} bytes. Create an Ed25519 CDP secret API key.`);
  const seed = new Uint8Array(new ArrayBuffer(32));
  seed.set(bytes.subarray(0, 32));
  return seed;
}

function b64url(bytes: Uint8Array): string {
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** The CDP Bearer JWT for one request: EdDSA, 2 minutes, bound to "METHOD host/path". */
export async function cdpJwt(cdp: { keyId: string; seed: Uint8Array<ArrayBuffer> }, method: string, url: string, now = Date.now()): Promise<string> {
  const u = new URL(url);
  const t = Math.floor(now / 1000);
  const nonce = b64url(crypto.getRandomValues(new Uint8Array(16)));
  const enc = (v: unknown) => b64url(new TextEncoder().encode(JSON.stringify(v)));
  const head = enc({ alg: "EdDSA", typ: "JWT", kid: cdp.keyId, nonce });
  const body = enc({ sub: cdp.keyId, iss: "cdp", aud: ["cdp_service"], nbf: t, exp: t + 120, uri: `${method} ${u.host}${u.pathname}` });
  // PKCS#8 wrapper for a raw Ed25519 seed (RFC 8410).
  const pkcs8 = new Uint8Array(new ArrayBuffer(48));
  pkcs8.set([0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x04, 0x22, 0x04, 0x20]);
  pkcs8.set(cdp.seed, 16);
  const key = await crypto.subtle.importKey("pkcs8", pkcs8, { name: "Ed25519" }, false, ["sign"]);
  const sig = await crypto.subtle.sign({ name: "Ed25519" }, key, new TextEncoder().encode(`${head}.${body}`));
  return `${head}.${body}.${b64url(new Uint8Array(sig))}`;
}

export function requirements(c: X402Config): PaymentRequirements {
  return {
    scheme: "exact",
    network: c.network,
    amount: c.amount,
    asset: c.asset,
    payTo: c.payTo,
    maxTimeoutSeconds: c.maxTimeoutSeconds,
    extra: { name: c.assetName, version: "2" },
  };
}

function b64json(value: unknown): string {
  const bytes = new TextEncoder().encode(JSON.stringify(value));
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}

function unb64json(text: string): unknown {
  const bin = atob(text.trim());
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return JSON.parse(new TextDecoder().decode(bytes));
}

/** The 402: why (the tier limit's own text), and the PAYMENT-REQUIRED header to pay with. */
export function paymentRequired(c: X402Config, url: string, why: string, target: string | null = null): ApiError {
  const usd = (Number(c.amount) / 1e6).toFixed(2);
  const message = `${why} Or pay US$${usd} in USDC (${c.network}) for this one call at the pro tier's limits: ` +
    `send the same request again with a PAYMENT-SIGNATURE header (x402 v2). The PAYMENT-REQUIRED header says what to sign.`;
  const e = new ApiError(402, "payment_required", message, target);
  const body = {
    x402Version: 2,
    error: why,
    resource: {
      url,
      description: describe(url),
      mimeType: "application/json",
      serviceName: "SILO",
      tags: ["brazil", "finance", "market-data", "b3", "cvm"],
    },
    accepts: [requirements(c)],
    extensions: { bazaar: discovery(url) },
  };
  e.headers = { "PAYMENT-REQUIRED": b64json(body) };
  return e;
}

const DESCRIPTIONS: Record<string, string> = {
  prices: "Daily and intraday-session prices for Brazilian listed securities and indexes (B3), split-adjusted by default.",
  statements: "Financial statements of Brazilian listed companies from CVM filings: income, balance sheet, cash flow, shares.",
  macro: "Brazilian macro series: inflation, interest rates, exchange rates and survey expectations.",
};

/** Plain description of what one paid call returns; text only, never an instruction (Bazaar content policy). */
function describe(url: string): string {
  const name = new URL(url).pathname.split("/").filter(Boolean).pop() ?? "";
  const what = DESCRIPTIONS[name] ?? "SILO v2 data on Brazilian public financial data.";
  return `${what} One call at the pro tier's limits (up to 1,000 rows per page).`;
}

/** x402 Bazaar discovery: the GET call this 402 answers, its query as the example. */
function discovery(url: string): Record<string, unknown> {
  const queryParams = Object.fromEntries(new URL(url).searchParams.entries());
  const method = "GET"; // every paid resource is a GET
  return {
    info: { input: { type: "http", method, queryParams }, output: { type: "json" } },
    schema: {
      $schema: "https://json-schema.org/draft/2020-12/schema",
      type: "object",
      properties: {
        input: {
          type: "object",
          properties: {
            type: { type: "string", const: "http" },
            method: { type: "string", enum: ["GET"] },
            queryParams: { type: "object", additionalProperties: { type: "string" } },
          },
          required: ["type", "method"],
          additionalProperties: false,
        },
        output: { type: "object", properties: { type: { type: "string" } }, required: ["type"] },
      },
      required: ["input"],
    },
  };
}

/** True when an error is a tier limit that a payment lifts. */
export function liftable(e: unknown): e is ApiError {
  if (!(e instanceof ApiError)) return false;
  return e.code === "forbidden_for_tier" || (e.code === "over_limit" && e.reason === "tier_cap");
}

export interface PaymentPayload {
  x402Version: number;
  accepted: Record<string, unknown>;
  payload: unknown;
  [key: string]: unknown;
}

/** Decode PAYMENT-SIGNATURE and check that it pays what this server asks. Refused: 402. */
export function readPayment(c: X402Config, header: string, url: string): PaymentPayload {
  let p: unknown;
  try {
    p = unb64json(header);
  } catch {
    throw paymentRequired(c, url, "PAYMENT-SIGNATURE is not base64 JSON.", "PAYMENT-SIGNATURE");
  }
  const pay = p as PaymentPayload;
  if (!pay || typeof pay !== "object" || pay.x402Version !== 2 || !pay.accepted || typeof pay.accepted !== "object" || pay.payload === undefined) {
    throw paymentRequired(c, url, "PAYMENT-SIGNATURE is not an x402 v2 PaymentPayload.", "PAYMENT-SIGNATURE");
  }
  const want = requirements(c);
  const a = pay.accepted;
  const same = a.scheme === want.scheme && a.network === want.network && String(a.amount) === want.amount &&
    String(a.asset).toLowerCase() === want.asset.toLowerCase() && String(a.payTo).toLowerCase() === want.payTo.toLowerCase();
  if (!same) throw paymentRequired(c, url, "The payment does not match the requirements this server asks for.", "PAYMENT-SIGNATURE");
  return pay;
}

async function facilitator(c: X402Config, fetchImpl: FetchLike, step: "verify" | "settle", pay: PaymentPayload): Promise<Record<string, unknown>> {
  const body = JSON.stringify({ x402Version: 2, paymentPayload: pay, paymentRequirements: requirements(c) });
  let res: Response;
  try {
    const target = `${c.facilitator}/${step}`;
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (c.cdp) headers.Authorization = `Bearer ${await cdpJwt(c.cdp, "POST", target)}`;
    res = await fetchImpl(target, { method: "POST", headers, body });
  } catch (e) {
    throw new ApiError(503, "unavailable", `The payment facilitator could not be reached (${step}): ${e instanceof Error ? e.message : String(e)}. Nothing was charged.`);
  }
  const text = await res.text();
  let out: unknown;
  try {
    out = JSON.parse(text);
  } catch {
    throw new ApiError(503, "unavailable", `The payment facilitator answered ${step} with HTTP ${res.status} and no JSON. Nothing was charged.`);
  }
  const o = (out ?? {}) as Record<string, unknown>;
  // A refused request (a wrong CDP key, say) has neither isValid nor success: say so, do not read it as "invalid".
  if (!res.ok && o.isValid === undefined && o.success === undefined) {
    const detail = [o.errorType, o.errorMessage, o.message, o.error].find((x) => typeof x === "string" && x) ?? "no detail";
    throw new ApiError(503, "unavailable", `The payment facilitator refused ${step} with HTTP ${res.status} (${detail}). Nothing was charged.`);
  }
  return o;
}

/** POST /verify. Invalid: 402 with the facilitator's reason; nothing is charged. */
export async function verifyPayment(c: X402Config, fetchImpl: FetchLike, pay: PaymentPayload, url: string): Promise<void> {
  const v = await facilitator(c, fetchImpl, "verify", pay);
  if (v.isValid === true) return;
  const reason = [v.invalidReason, v.invalidMessage].filter((x) => typeof x === "string" && x).join(": ") || "no reason given";
  throw paymentRequired(c, url, `The payment did not verify (${reason}).`, "PAYMENT-SIGNATURE");
}

/** POST /settle after a 200. Returns the PAYMENT-RESPONSE header value; a failed settle is 402. */
export async function settlePayment(c: X402Config, fetchImpl: FetchLike, pay: PaymentPayload, url: string): Promise<string> {
  const s = await facilitator(c, fetchImpl, "settle", pay);
  const header = b64json(s);
  if (s.success === true) return header;
  const reason = [s.errorReason, s.errorMessage].filter((x) => typeof x === "string" && x).join(": ") || "no reason given";
  const e = paymentRequired(c, url, `The payment did not settle (${reason}); the data is not served.`, "PAYMENT-SIGNATURE");
  e.headers["PAYMENT-RESPONSE"] = header;
  throw e;
}

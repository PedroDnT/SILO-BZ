// silo-api: the caller's tier and the requests-per-minute limit (#1064).
//
// Supabase Auth authenticates the user before each tier-cache lookup. Only
// the gateway credential and the verified UUID reach PostgREST. The private
// tier table and minute counters stay in Postgres. A guest is counted by IP.
// No bearer tokens are cached here. Anonymous calls need no Auth round trip.
//
// Failure: fail closed. When the tier or the count cannot be read (network,
// timeout, a missing function) the request is refused as `unavailable` and no
// data is read. The data call would hit the same database anyway; serving it
// uncounted would make the limit silently optional.

import { HIGHER_TIER, type Tier, TIERS } from "./config.ts";
import { ApiError } from "./errors.ts";
import { callRpc, type CallContext } from "./postgrest.ts";

/** How long a verified user's tier is trusted without asking api.my_tier() again. */
export const TIER_CACHE_MS = 60_000;
/** User IDs kept in the cache at most; the oldest goes first. */
export const TIER_CACHE_MAX = 1000;

const TIER_NAMES: readonly Tier[] = ["anonymous", "signed_in", "pro"];

/** What the server needs from Postgres. Tests inject one; production uses postgresGate(). */
export interface Gate {
  /** Verify the session and set ctx.userId for a signed-in user. */
  tier(ctx: CallContext): Promise<Tier>;
  /**
   * Count one request; the bucket's hits this minute, this one included.
   * `ipBucket` is ip:<address> when the resolved tier is anonymous (sent as
   * p_bucket), null otherwise (SQL buckets by the verified ID).
   */
  hit(ctx: CallContext, ipBucket: string | null): Promise<number>;
}

function unavailable(what: string, e: unknown): ApiError {
  const why = e instanceof Error ? e.message : String(e);
  return new ApiError(
    503,
    "unavailable",
    `${what} could not be read (${why}). The gateway fails closed: no data was read. Try again shortly.`,
  );
}

/** Pass on what the caller can fix (an invalid token); everything else is unavailable. */
function failClosed(what: string, e: unknown): never {
  if (e instanceof ApiError && e.code === "unauthorized") throw e;
  throw unavailable(what, e);
}

const USER_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Only the configured Auth server receives the caller's bearer. Reject redirects
 * and suppress response bodies and errors, which can contain credentials. */
async function verifiedUser(ctx: CallContext): Promise<string | undefined> {
  if (!ctx.bearer) return undefined;
  const failure = new ApiError(503, "unavailable", "Could not verify the user session.");
  let response: Response;
  try {
    response = await ctx.fetchImpl(new URL("/auth/v1/user", ctx.cfg.restUrl).href, {
      method: "GET",
      headers: { apikey: ctx.cfg.anonKey, Authorization: `Bearer ${ctx.bearer}` },
      redirect: "error",
      signal: AbortSignal.timeout(10000),
    });
  } catch {
    throw failure;
  }
  if (!response.ok) {
    await response.body?.cancel().catch(() => {});
    if ([400, 401, 403].includes(response.status)) {
      throw new ApiError(401, "unauthorized", "Invalid or expired user session.", "Authorization");
    }
    throw failure;
  }
  const user = await response.json().catch(() => null);
  if (user?.role !== "authenticated" || typeof user.id !== "string" || !USER_ID.test(user.id) ||
      typeof user.is_anonymous !== "boolean") throw failure;
  return user.is_anonymous ? undefined : user.id;
}

export function postgresGate(now: () => number = () => Date.now()): Gate {
  const cache = new Map<string, { tier: Tier; at: number }>();
  return {
    async tier(ctx) {
      if (!ctx.cfg.gatewayJwt) throw new ApiError(503, "unavailable", "Gateway credential missing.");
      ctx.userId = await verifiedUser(ctx);
      if (!ctx.userId) return "anonymous";
      const hit = cache.get(ctx.userId);
      if (hit && now() - hit.at < TIER_CACHE_MS) return hit.tier;
      let value: unknown;
      try {
        value = await callRpc(ctx, "my_tier", {});
      } catch (e) {
        failClosed("Your tier (api.my_tier)", e);
      }
      if (typeof value !== "string" || !TIER_NAMES.includes(value as Tier)) {
        throw new ApiError(500, "internal", `api.my_tier answered ${JSON.stringify(value)}, not one of ${TIER_NAMES.join(", ")}.`);
      }
      if (value === "anonymous") {
        throw new ApiError(503, "unavailable", "The database did not recognize the verified user.");
      }
      cache.delete(ctx.userId);
      cache.set(ctx.userId, { tier: value as Tier, at: now() });
      while (cache.size > TIER_CACHE_MAX) cache.delete(cache.keys().next().value as string);
      return value as Tier;
    },
    async hit(ctx, ipBucket) {
      let value: unknown;
      try {
        value = await callRpc(ctx, "rate_hit", ipBucket === null ? {} : { p_bucket: ipBucket });
      } catch (e) {
        failClosed("The request count (api.rate_hit)", e);
      }
      if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
        throw unavailable("The request count (api.rate_hit)", new Error(`it answered ${JSON.stringify(value)}`));
      }
      return value;
    },
  };
}

const IP = /^[0-9A-Fa-f:.]{2,45}$/;

/**
 * The headers clientIp() reads. A caller that builds its own Request to the
 * gateway in process (silo-mcp-v2) must copy these from its inbound request,
 * or every anonymous caller lands in the one shared bucket.
 */
export const CLIENT_IP_HEADERS = ["cf-connecting-ip", "x-forwarded-for"] as const;

/**
 * The anonymous caller's address. On hosted Supabase the request crosses
 * Cloudflare, which OVERWRITES cf-connecting-ip with the connecting socket's
 * address, so that is the one header trusted. x-forwarded-for is APPENDED to
 * (a caller's own value survives as its first hop), and x-real-ip is a
 * Supabase proxy, not the caller. So x-forwarded-for's first hop is used only
 * when cf-connecting-ip is missing (a local `supabase functions serve`), and
 * there it is spoofable: behind no proxy, every header is the caller's word.
 * No usable address puts the caller in one shared bucket, ip:0.0.0.0.
 */
export function clientIp(headers: Headers): string {
  const cf = (headers.get("cf-connecting-ip") ?? "").trim();
  if (IP.test(cf)) return cf;
  const first = (headers.get("x-forwarded-for") ?? "").split(",")[0].trim();
  if (IP.test(first)) return first;
  return "0.0.0.0";
}

/** Seconds until the next minute starts, when the count resets (1..60). */
export function retryAfter(nowMs: number): number {
  return 60 - (Math.floor(nowMs / 1000) % 60);
}

export interface RateState {
  limit: number;
  remaining: number;
}

/**
 * Count the request and refuse it above the tier's requests per minute
 * (rate_limited, HTTP 429, Retry-After). A refused request is counted too.
 */
export async function enforceRate(
  gate: Gate,
  ctx: CallContext,
  tier: Tier,
  headers: Headers,
  now: () => number = () => Date.now(),
): Promise<RateState> {
  const limit = TIERS[tier].requests_per_minute;
  // The tier decides the bucket, not the Bearer: an anonymous sign-in has a
  // token and still needs its ip bucket (#1101).
  // A paid x402 call (x402.ts) is the pro tier with no Bearer: it is counted by ip too.
  const hits = await gate.hit(ctx, tier === "anonymous" || !ctx.bearer ? `ip:${clientIp(headers)}` : null);
  if (hits > limit) {
    const wait = retryAfter(now());
    const e = new ApiError(
      429,
      "rate_limited",
      `The ${tier} tier is served ${limit} requests a minute; this is request ${hits} this minute. Retry after ${wait} s. ${HIGHER_TIER[tier]}`.trim(),
    );
    e.headers = { "Retry-After": String(wait), "RateLimit-Limit": String(limit), "RateLimit-Remaining": "0" };
    throw e;
  }
  return { limit, remaining: limit - hits };
}

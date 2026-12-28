// silo-api: the bridge to PostgREST on schema `api`. One request per call.
//
// The rules:
//   * read-only: POST /rpc/<fn> on schema `api`, or GET /<view> on schema
//     `api` for a registry plan marked view (callView), nothing else;
//   * one v2 call = one PostgREST request, never retried; a paged kind makes
//     at most MAX_UPSTREAM_CALLS (config.ts), each a new window or page, never
//     the same request again (paging.ts, #1059);
//   * apikey is the public anon / publishable key;
//   * an error comes back verbatim (errors.ts maps it to a v2 code).
// Authorization forwards the caller's own JWT for signed-in tiers. For an
// anonymous call it uses the dedicated gateway-role JWT when configured.

import {
  type BridgeConfig as PublicBridgeConfig,
  configFromEnv as publicConfigFromEnv,
  type EnvGetter,
} from "../_shared/http.ts";
import type { Tier } from "./config.ts";
import { ApiError, fromPostgrest } from "./errors.ts";

export interface BridgeConfig extends PublicBridgeConfig {
  /** Server-only PostgREST credential for anonymous requests. */
  gatewayJwt?: string;
}

/** Check the configured token's shape and role. PostgREST verifies the signature and expiry. */
function isAnonymousGatewayJwt(token: string): boolean {
  const parts = token.split(".");
  if (parts.length !== 3 || parts.some((part) => !/^[A-Za-z0-9_-]+$/.test(part))) return false;
  try {
    const payload = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const claims: unknown = JSON.parse(atob(payload));
    return typeof claims === "object" && claims !== null &&
      "role" in claims && claims.role === "api_gateway" && !("sub" in claims);
  } catch {
    return false;
  }
}

export function configFromEnv(get: EnvGetter): BridgeConfig | { error: string } {
  const cfg = publicConfigFromEnv(get);
  const token = get("SILO_GATEWAY_JWT");
  if ("error" in cfg || token === undefined) return cfg;
  if (!cfg.restUrl.startsWith("https://")) {
    return { error: "SILO_GATEWAY_JWT requires an HTTPS SUPABASE_URL." };
  }
  const gatewayJwt = token.trim();
  if (!isAnonymousGatewayJwt(gatewayJwt)) {
    return { error: "SILO_GATEWAY_JWT must be a signed api_gateway JWT without a user subject." };
  }
  return { ...cfg, gatewayJwt };
}

/**
 * The caller's token to forward, or null for the anonymous tier. A publishable
 * key sent as a Bearer is not a sign-in, so it is
 * not forwarded. A secret key is refused outright: it must never travel.
 */
export function callerBearer(header: string | null, cfg: BridgeConfig): string | null {
  if (header === null || header.trim() === "") return null;
  const m = /^Bearer\s+(\S+)\s*$/i.exec(header);
  if (!m) throw new ApiError(401, "unauthorized", "Authorization must be `Bearer <token>`.", "Authorization");
  const token = m[1];
  if (token.startsWith("sb_secret_") || token === cfg.gatewayJwt) {
    throw new ApiError(401, "unauthorized", "A secret key was sent. Never send a secret key to a public API; rotate it.", "Authorization");
  }
  if (token.startsWith("sb_publishable_") || token === cfg.anonKey) return null;
  return token;
}

export type FetchLike = (input: string, init: RequestInit) => Promise<Response>;

export interface CallContext {
  cfg: BridgeConfig;
  fetchImpl: FetchLike;
  bearer: string | null;
  /**
   * The caller's tier: api.my_tier() for a bearer, anonymous without one
   * (#1064, tier.ts). PostgREST verifies the token on every call (an invalid
   * one is refused as unauthorized); the gateway does not decode it.
   */
  tier?: Tier;
  /** The clock, in ms (tests move it); Date.now when absent. */
  now?: () => number;
}

function authorize(ctx: CallContext, headers: Record<string, string>): void {
  const token = ctx.bearer ?? ctx.cfg.gatewayJwt;
  if (token) headers["Authorization"] = `Bearer ${token}`;
}

function upstreamError(ctx: CallContext, status: number, text: string, endpoint: string): ApiError {
  const token = ctx.cfg.gatewayJwt;
  if (token && ctx.bearer === null && (status === 401 || status === 403)) {
    return new ApiError(503, "unavailable", "PostgREST rejected the gateway credential.");
  }
  return fromPostgrest(status, token ? text.replaceAll(token, "[redacted]") : text, endpoint);
}

/** POST /rpc/<endpoint> on schema api. Returns the parsed JSON, or throws ApiError. */
export async function callRpc(ctx: CallContext, endpoint: string, args: Record<string, unknown>, exactCount = false): Promise<unknown> {
  const headers: Record<string, string> = {
    apikey: ctx.cfg.anonKey,
    Accept: "application/json",
    "Accept-Profile": "api",
    "Content-Profile": "api",
    "Content-Type": "application/json",
  };
  if (exactCount) headers.Prefer = "count=exact";
  authorize(ctx, headers);
  const path = `/rpc/${endpoint}`;

  let res: Response;
  try {
    res = await ctx.fetchImpl(`${ctx.cfg.restUrl}${path}`, {
      method: "POST",
      redirect: "error",
      headers,
      body: JSON.stringify(args),
    });
  } catch (e) {
    throw new ApiError(
      503,
      "unavailable",
      `Network error calling api.${endpoint}: ${e instanceof Error ? e.message : String(e)}. No data was returned.`,
    );
  }
  const text = await res.text();
  if (!res.ok) throw upstreamError(ctx, res.status, text, `api.${endpoint}`);
  try {
    if (exactCount) {
      const rows = JSON.parse(text);
      const total = /\/(\d+)$/.exec(res.headers.get("content-range") ?? "");
      if (!total || !Array.isArray(rows) || Number(total[1]) !== rows.length) {
        throw new ApiError(503, "unavailable", "Upstream count missing or incomplete.");
      }
      return rows;
    }
    return text === "" ? null : JSON.parse(text);
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(500, "internal", `api.${endpoint} answered HTTP ${res.status} with a body that is not JSON.`);
  }
}

// -- GET on a view (funds and fidc with no id: #1056) -----------------------

export interface ViewPage {
  rows: Record<string, unknown>[];
}

/**
 * GET /<view> on schema api: eq. filters, an order, a page size and an
 * offset. PostgREST cuts a view at db-max-rows and cannot refuse; the gateway
 * pages it with order + limit + offset and says through next_page_url that
 * rows remain (run.ts, #1059). No `Prefer: count=exact`: an exact count scans
 * the whole selection and outran the anon statement_timeout on the lending
 * views (#1098). The caller asks for one row more than it serves instead.
 */
export async function callView(
  ctx: CallContext,
  view: string,
  eq: Record<string, unknown>,
  order: string | undefined,
  limit: number,
  /** Other PostgREST filters, operator included: column -> e.g. "gte.2026-10-20" (prices kind=session, #1055). */
  filters: Record<string, string> = {},
  /** Rows of the ordered selection to skip (the view cursor, #1059). */
  offset = 0,
): Promise<ViewPage> {
  const qs = new URLSearchParams({ select: "*" });
  for (const [col, v] of Object.entries(eq)) qs.set(col, `eq.${String(v)}`);
  for (const [col, f] of Object.entries(filters)) qs.set(col, f);
  if (order) qs.set("order", order);
  qs.set("limit", String(limit));
  if (offset > 0) qs.set("offset", String(offset));
  const headers: Record<string, string> = {
    apikey: ctx.cfg.anonKey,
    Accept: "application/json",
    "Accept-Profile": "api",
  };
  authorize(ctx, headers);

  let res: Response;
  try {
    res = await ctx.fetchImpl(`${ctx.cfg.restUrl}/${view}?${qs.toString()}`, { method: "GET", redirect: "error", headers });
  } catch (e) {
    throw new ApiError(
      503,
      "unavailable",
      `Network error reading api.${view}: ${e instanceof Error ? e.message : String(e)}. No data was returned.`,
    );
  }
  const text = await res.text();
  if (!res.ok) throw upstreamError(ctx, res.status, text, `api.${view}`);
  let rows: unknown;
  try {
    rows = text === "" ? [] : JSON.parse(text);
  } catch {
    throw new ApiError(500, "internal", `api.${view} answered HTTP ${res.status} with a body that is not JSON.`);
  }
  if (!Array.isArray(rows)) throw new ApiError(500, "internal", `api.${view} did not answer with rows.`);
  return { rows: rows as Record<string, unknown>[] };
}

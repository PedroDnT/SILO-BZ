// silo-api server wiring (index.ts serves it): the v2 gateway over SILO's
// schema `api`. Spec: docs/planning/API_V2.md.
//
// Paths, after the function prefix (/functions/v1/silo-api):
//   GET /v2/                     the 14 resources, one line each
//   GET /v2/<resource>           data, in the one envelope (envelope.ts)
//   GET /v2/<resource>?help      kinds, main parameters, defaults, endpoints
//   GET /v2/<resource>?help=all  the same, with the hidden parameters
//   POST /v2/portfolio           query parameters plus a JSON body of lists
//   GET/POST /v2/<group>/<name> explicit operations and signed POST reads
//
// Public: verify_jwt = false (supabase/config.toml, or --no-verify-jwt on
// deploy). The gateway verifies user sessions with Auth. Every PostgREST
// request uses the gateway credential and carries a verified user ID only
// for a signed-in caller (postgrest.ts).

// Paging (#1059): a request with `cursor` is the cursor's own walk. Its
// parameters are parsed again like a fresh request; another parameter with a
// different value is bad_request (paging.ts).
//
// Tier and rate (#1064, tier.ts): the tier is api.my_tier() for a Bearer
// token (cached 60 s per verified user), anonymous without one; then api.rate_hit()
// counts the request in the bucket the tier picks (an anonymous tier sends its
// ip bucket even with a Bearer, #1101); a count above the tier's requests per
// minute is rate_limited (429, Retry-After). Index and ?help read no data and are not
// counted. Both calls fail closed (unavailable).
//
// Provenance (#1176, provenance.ts): every data response's meta carries
// source (the canonical /v2 request), endpoint (the api.* read) and
// data_through (api.coverage()'s as_of for the dataset, cached per gateway).

import { signedPath, signedRead } from "./signed_reads.ts";
import { OPERATIONS_BY_PATH, operationQuery, operationBody, operationResponse } from "./operations.ts";
import { ApiError } from "./errors.ts";
import { HIGHER_TIER, type Tier, TIERS } from "./config.ts";
import { CORS, type Envelope, envelope, errorResponse, json } from "./envelope.ts";
import { acceptedParams, parseBody, type ParsedRequest, parseQuery } from "./params.ts";
import { bodyDigest, CURSOR_KEY_ENV, cursorQuery, openCursor } from "./paging.ts";
import { type BridgeConfig, callerBearer, type CallContext, configFromEnv, type FetchLike } from "./postgrest.ts";
import { REGISTRY, RESOURCES_BY_NAME, type ResourceSpec } from "./registry.ts";
import { enforceRate, type Gate, postgresGate } from "./tier.ts";
import { applyProvenance, cachedCoverage, type Freshness } from "./provenance.ts";
import { integrationKey, integrationSession } from "./integration.ts";
import { liftable, paymentRequired, type PaymentPayload, readPayment, settlePayment, verifyPayment, type X402Config, x402FromEnv } from "./x402.ts";
import { runKind } from "./resources/run.ts";
import { coverage } from "./resources/coverage.ts";
import { prices } from "./resources/prices.ts";
import { funds } from "./resources/funds.ts";
import { panel } from "./resources/panel.ts"; // #1058
import { portfolio } from "./resources/portfolio.ts"; // #1058
import { screens } from "./resources/screens.ts"; // #1058
// -- #1057 --
import { curves } from "./resources/curves.ts";
import { derivatives } from "./resources/derivatives.ts";
import { macro } from "./resources/macro.ts";

export interface ServerDeps {
  fetchImpl?: FetchLike;
  env?: (name: string) => string | undefined;
  /** Tier and rate counting (#1064); defaults to Postgres through PostgREST. */
  gate?: Gate;
  /** Epoch milliseconds, for Retry-After. */
  now?: () => number;
  /** meta.data_through's coverage read (#1176); defaults to api.coverage() cached per gateway. */
  freshness?: Freshness;
}

type Handler = (req: ParsedRequest, ctx: CallContext) => Promise<Envelope>;

/** Resources with custom hooks beyond declarative registry + runKind dispatch. */
const CUSTOM_HANDLERS: Record<string, Handler> = {
  coverage,
  prices,
  funds,
  screens,
  panel,
  portfolio,
  derivatives,
  curves,
  macro,
};

/** The built resources. Resources without a custom handler dispatch directly to runKind. */
export const HANDLERS: Record<string, Handler> = Object.fromEntries(
  REGISTRY.resources
    .filter((r) => r.status === "built")
    .map((r) => [r.name, CUSTOM_HANDLERS[r.name] ?? ((req, ctx) => runKind(r, req, ctx))]),
);

for (const name of Object.keys(CUSTOM_HANDLERS)) {
  const r = RESOURCES_BY_NAME.get(name);
  if (!r || r.status !== "built") {
    throw new Error(`silo-api: custom handler ${name} has no built resource in registry.ts`);
  }
}

/** The resource path, or "" for the index; null for a path outside /v2. */
export function routeOf(pathname: string): string | null {
  let p = pathname.replace(/^\/functions\/v1/, "").replace(/^\/silo-api/, "");
  p = p.replace(/\/+$/, "");
  if (p === "/v2") return "";
  const m = /^\/v2\/([a-z_]+)$/.exec(p);
  return m ? m[1] : null;
}

export function indexBody(): Envelope {
  const data = REGISTRY.resources.map((r) => ({
    name: r.name,
    status: r.status,
    summary: r.summary,
    example: r.example,
    help: `/v2/${r.name}?help`,
  }));
  return envelope(data, { resource: "index", kind: null, request: {}, id_known: null, version: REGISTRY.version });
}

export function helpBody(resource: ResourceSpec, level: "main" | "all"): Envelope {
  const params = acceptedParams(resource).filter((p) => level === "all" || p.visibility === "main");
  const endpoints = new Set<string>();
  for (const k of Object.values(resource.kinds ?? {})) {
    if (k.view_by) for (const v of Object.values(k.view_by.views)) endpoints.add(`api.${v}`);
    else endpoints.add(`api.${k.endpoint}`);
    if (k.when_empty) endpoints.add(`api.${k.when_empty.plan.endpoint}`);
  }
  const help = {
    name: resource.name,
    status: resource.status,
    summary: resource.summary,
    example: resource.example,
    notes: resource.notes,
    default_window_months: resource.window_months,
    kinds: Object.fromEntries(Object.entries(resource.kinds ?? {}).map(([n, k]) => [n, k.doc])),
    parameters: params,
    hidden_parameters: level === "all" ? undefined : "see ?help=all",
    method: resource.method ?? "GET", // #1058: portfolio is POST, with a JSON body of lists
    body: resource.body,
    endpoints: [...endpoints],
  };
  return envelope([help], { resource: resource.name, kind: "help", request: { help: level }, id_known: null });
}

async function handle(
  req: Request,
  cfg: BridgeConfig | { error: string },
  fetchImpl: FetchLike,
  gate: Gate,
  now: () => number,
  resolveIntegration: ReturnType<typeof integrationSession>,
  freshness: Freshness,
  cursorKey: string | undefined,
  x402: X402Config | null | { error: string } = null,
): Promise<Response> {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  if (req.method !== "GET" && req.method !== "POST") throw new ApiError(405, "bad_request", `Unsupported method ${req.method}. Use GET or POST as specified for the operation.`);

  const url = new URL(req.url);
  const signed = signedPath(url.pathname);
  if (signed) {
    if ("error" in cfg) throw new ApiError(503, "unavailable", "Gateway configuration unavailable.");
    return signedRead(signed, req, cfg, fetchImpl, gate, now, cursorKey);
  }
  // Removing an optional /v2 prefix also matches unversioned operations.
  // Require the version before looking up any operation or parsing its inputs.
  const path = url.pathname.replace(/^\/functions\/v1/, "").replace(/^\/silo-api/, "").replace(/\/+$/, "");
  const operation = path.startsWith("/v2/") ? OPERATIONS_BY_PATH.get(path.slice(3)) : undefined;
  const route = operation?.resource ?? routeOf(url.pathname);
  const details = url.searchParams.get("details") === "true";
  const inputQuery = operation ? operationQuery(operation, url.searchParams) : url.searchParams;
  if (route === null) throw new ApiError(404, "bad_request", `No such path ${url.pathname}. Start at /v2/.`, "path");
  if (route === "") {
    if (req.method !== "GET") throw new ApiError(405, "bad_request", `${req.method} /v2/ is not served; use GET.`, "method");
    if ([...url.searchParams.keys()].length) {
      const key = [...url.searchParams.keys()][0];
      throw new ApiError(400, "unknown_parameter", `The index takes no parameters; got \`${key}\`.`, key);
    }
    return json(200, indexBody());
  }

  const resource = RESOURCES_BY_NAME.get(route);
  if (!resource) {
    throw new ApiError(404, "bad_request", `No resource \`${route}\`. Resources: ${REGISTRY.resources.map((r) => r.name).join(", ")}.`, "resource");
  }
  // #1058: one method per resource for data. ?help is always a GET.
  const method = resource.method ?? "GET";
  const help = url.searchParams.has("help");
  if (req.method !== (help ? "GET" : method)) {
    const want = help ? "GET" : method;
    throw new ApiError(405, "bad_request", `${req.method} /v2/${resource.name}${help ? "?help" : ""} is not served; use ${want}.`, "method");
  }
  if (help) {
    const parsed = parseQuery(resource, url.searchParams);
    return json(200, helpBody(resource, parsed.help ?? "main"));
  }
  if (resource.status !== "built") {
    throw new ApiError(501, "unavailable", `${resource.name} is planned, not built yet (#1052). /v2/${resource.name}?help describes it.`, "resource");
  }

  // A cursor fixes every parameter of the walk; its own are parsed like a fresh request.
  const token = inputQuery.get("cursor");
  const cursor = token === null ? null : await openCursor(token, resource.name, cursorKey);
  const query = cursor ? cursorQuery(inputQuery, cursor) : inputQuery;
  const parsed = parseQuery(resource, query);
  let digest: string | undefined;
  if (method === "POST") {
    const rawBody = await req.text();
    const text = operation ? operationBody(operation, rawBody) : rawBody;
    parsed.body = parseBody(resource, text);
    digest = bodyDigest(text);
    if (cursor && cursor.b !== digest) {
      throw new ApiError(400, "bad_request", "A cursor on POST needs the same body as the first page; this body differs. Send it unchanged, or start again without cursor.", "body");
    }
  }
  // Hosted Edge requests have an internal HTTP URL without /functions/v1.
  const pageBase = !("error" in cfg)
    ? `${cfg.restUrl.replace(/\/rest\/v1$/, "")}/functions/v1/silo-api/v2${operation?.path ?? "/" + resource.name}`
    : `${url.origin}${url.pathname}`;
  // x402's resource.url is the public URL too, so a buyer signs for the address it called.
  const publicUrl = `${pageBase}${url.search}`;
  parsed.paging = { cursor, q: Object.fromEntries(query.entries()), base: pageBase, body: digest, key: cursorKey };
  if ("error" in cfg) throw new ApiError(503, "unavailable", `silo-api is misconfigured: ${cfg.error}`);
  const presented = callerBearer(req.headers.get("authorization"), cfg);
  const integration = integrationKey(presented);
  const bearer = integration ? await resolveIntegration(presented, cfg) : presented;
  const ctx: CallContext = { cfg, fetchImpl, bearer, now };
  let tier: Tier = await gate.tier(ctx);
  if (integration && tier !== "pro") {
    throw new ApiError(403, "forbidden_for_tier", "The integration identity does not have Pro access.", "Authorization");
  }
  // x402 (x402.ts): only a keyless call to a paid resource can pay; a payment lifts it to pro for this call.
  // A wrong x402 setting leaves the free tiers served; only a call that would pay is refused (unavailable).
  const broken = x402 && "error" in x402 ? new ApiError(503, "unavailable", `silo-api's x402 setting is wrong, so no payment is taken: ${x402.error}`) : null;
  const pays = x402 && !("error" in x402) && tier === "anonymous" && x402.resources.has(resource.name) ? x402 : null;
  let payment: PaymentPayload | null = null;
  const signature = tier === "anonymous" ? req.headers.get("payment-signature") : null;
  if (signature && broken) throw broken;
  if (pays && signature) {
    payment = readPayment(pays, signature, publicUrl);
    await verifyPayment(pays, fetchImpl, payment, publicUrl);
    tier = "pro";
  }
  let body: Envelope;
  let rate: { limit: number; remaining: number };
  try {
    gateTier(resource, tier);
    ctx.tier = tier;
    rate = await enforceRate(gate, ctx, tier, req.headers, now);
    // #1176: the coverage read runs beside the data call (cached, so usually no round trip).
    const fresh = freshness(ctx).then((map) => ({ map }), (e) => ({ error: e instanceof Error ? e.message : String(e) }));
    body = applyProvenance(await HANDLERS[resource.name](parsed, ctx), method, await fresh);
  } catch (e) {
    // An unpaid keyless call that meets a tier limit is offered the payment that lifts it.
    if (pays && !payment && liftable(e)) throw paymentRequired(pays, publicUrl, e.message, e.target);
    throw e; // a paid call that fails is not settled: an error is never charged
  }
  if (operation && details && body.next_page_url) body.next_page_url += "&details=true";
  const headers: Record<string, string> = { "RateLimit-Limit": String(rate.limit), "RateLimit-Remaining": String(rate.remaining) };
  if (pays && payment) {
    body.meta.payment = "x402";
    headers["PAYMENT-RESPONSE"] = await settlePayment(pays, fetchImpl, payment, publicUrl);
  }
  return json(200, operation ? operationResponse(body, details) : body, headers);
}

/** screens and portfolio by tier (config.ts). ?help stays open to every tier. */
function gateTier(resource: ResourceSpec, tier: Tier): void {
  const t = TIERS[tier];
  const open = resource.name === "screens" ? t.screens : resource.name === "portfolio" ? t.portfolio : true;
  if (open) return;
  throw new ApiError(
    403,
    "forbidden_for_tier",
    `${resource.name} is not served to the ${tier} tier. ${HIGHER_TIER[tier]} /v2/${resource.name}?help describes it.`,
    "resource",
  );
}

export function makeHandler(deps: ServerDeps = {}): (req: Request) => Promise<Response> {
  const fetchImpl: FetchLike = deps.fetchImpl ?? ((input, init) => fetch(input, init));
  const env = deps.env ?? ((name: string) => Deno.env.get(name));
  const cfg = configFromEnv(env);
  const now = deps.now ?? (() => Date.now());
  const gate = deps.gate ?? postgresGate(now);
  const resolveIntegration = integrationSession(env, fetchImpl, now);
  const freshness = deps.freshness ?? cachedCoverage(now);
  const cursorKey = env(CURSOR_KEY_ENV)?.trim() || undefined;
  let x402: X402Config | null | { error: string };
  try {
    x402 = x402FromEnv(env);
  } catch (e) {
    x402 = { error: e instanceof Error ? e.message : String(e) };
  }
  return async (req: Request) => {
    try {
      return await handle(req, cfg, fetchImpl, gate, now, resolveIntegration, freshness, cursorKey, x402);
    } catch (e) {
      if (e instanceof ApiError) return errorResponse(e);
      return errorResponse(new ApiError(500, "internal", `Unexpected gateway error: ${e instanceof Error ? e.message : String(e)}`));
    }
  };
}

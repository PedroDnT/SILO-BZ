// Only verified user sessions can use these operations. These
// paths are deliberately separate from anonymous discovery, MCP and payments.
import { SIGNED_READS } from "./registry.ts";
import { SQL_PAGE, TIERS } from "./config.ts";
import { json } from "./envelope.ts";
import { ApiError } from "./errors.ts";
import { bodyDigest, openCursor, sealCursor, slicePage, type Row } from "./paging.ts";
import { minusMonths, todayUtcMinus3 } from "./params.ts";
import { callRpc, type BridgeConfig, type CallContext, type FetchLike, callerBearer } from "./postgrest.ts";
import { type Gate, enforceRate } from "./tier.ts";

type Spec = { endpoint: string; fields: Record<string, string>; required: string[] };
const reads = new Map<string, Spec>(Object.entries(SIGNED_READS));
export function signedPath(pathname: string): string | null {
  const path = pathname.replace(/^\/functions\/v1/, "").replace(/^\/silo-api/, "");
  if (!path.startsWith("/v2/")) return null;
  const key = path.slice(4);
  return reads.has(key) ? key : null;
}

function validDate(v: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v)) &&
    new Date(v).toISOString().slice(0, 10) === v;
}

function accepts(type: string, value: unknown): boolean {
  if (type === "boolean") return typeof value === "boolean";
  if (type === "limit") return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= SQL_PAGE;
  if (Array.isArray(value)) {
    if (!value.length || value.length > (type === "cnpjs" ? SQL_PAGE : 70)) return false;
    if (type === "cnpjs") return value.every(v => typeof v === "string" && /^[0-9]{14}$/.test(v));
    if (type === "codes") return value.every(v => accepts("text", v));
    if (type === "series") return value.every(v => v === null || Number.isSafeInteger(v));
    if (type === "classes") return value.every(v => v === null || accepts("text", v));
    return false;
  }
  if (typeof value !== "string") return false;
  if (type === "date") return validDate(value);
  if (type === "instant") return /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(value) &&
    validDate(value.slice(0, 10)) && Number.isFinite(Date.parse(value));
  if (type === "flag") return value === "S" || value === "N";
  return type === "text" && value.trim().length > 0 && value.length <= 256;
}

const MAX_BYTES = 64 * 1024;

async function readBody(req: Request): Promise<string> {
  const tooLarge = () => new ApiError(413, "bad_request", "Request exceeds 64 KiB.", "body");
  if (Number(req.headers.get("content-length")) > MAX_BYTES) {
    req.body?.cancel().catch(() => undefined);
    throw tooLarge();
  }
  if (!req.body) throw new ApiError(400, "bad_request", "Missing request body.");
  const reader = req.body.getReader();
  const bytes = new Uint8Array(MAX_BYTES);
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value.byteLength > MAX_BYTES - size) {
        reader.cancel().catch(() => undefined);
        throw tooLarge();
      }
      bytes.set(value, size);
      size += value.byteLength;
    }
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes.subarray(0, size));
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError(400, "bad_request", "Cannot read a UTF-8 request body.");
  } finally {
    reader.releaseLock();
  }
}

function parse(spec: Spec, raw: string): Record<string, unknown> {
  let input: unknown;
  try { input = JSON.parse(raw); } catch { throw new ApiError(400, "bad_request", "Expected a JSON body."); }
  if (!input || typeof input !== "object" || Array.isArray(input)) throw new ApiError(400, "bad_request", "Expected an object.");
  const args: Record<string, unknown> = {};
  for (const key of spec.required) {
    if (!Object.hasOwn(input, key)) throw new ApiError(400, "bad_request", "Missing required input.", key);
  }
  for (const [key, value] of Object.entries(input)) {
    if (!Object.hasOwn(spec.fields, key)) throw new ApiError(400, "unknown_parameter", "Unknown input.", key);
    if (!accepts(spec.fields[key], value)) throw new ApiError(400, "bad_request", "Invalid input.", key);
    args["p_" + key] = value;
  }
  if (spec.endpoint === "get_fidc_subordination_tracker" && !args.p_cnpjs && !args.p_date_from) {
    throw new ApiError(400, "bad_request", "Supply cnpjs or date_from to bound the filing search.");
  }
  for (const list of [args.p_series, args.p_classes]) {
    if (Array.isArray(list) && list.length !== (args.p_codes as string[]).length) {
      throw new ApiError(400, "bad_request", "Lists must align with codes.");
    }
  }
  return args;
}

export async function signedRead(
  key: string, req: Request, cfg: BridgeConfig, fetchImpl: FetchLike, gate: Gate,
  now: () => number, secret?: string,
): Promise<Response> {
  const spec = reads.get(key)!;
  if (req.method !== "POST") throw new ApiError(405, "bad_request", "POST required.");
  const bearer = callerBearer(req.headers.get("authorization"), cfg);
  if (!bearer || bearer.startsWith("silo_int_")) throw new ApiError(401, "unauthorized", "A user session is required.");
  const ctx: CallContext = { cfg, fetchImpl, bearer, now };
  const tier = await gate.tier(ctx);
  if (tier !== "signed_in" && tier !== "pro") throw new ApiError(403, "forbidden_for_tier", "User session required.");
  ctx.tier = tier;
  const rate = await enforceRate(gate, ctx, tier, req.headers, now);
  const query = new URL(req.url).searchParams;
  if ([...query.keys()].some(k => k !== "cursor") || query.getAll("cursor").length > 1) {
    throw new ApiError(400, "unknown_parameter", "Only a single cursor is accepted.");
  }
  const cursor = query.has("cursor") ? await openCursor(query.get("cursor")!, key, secret) : null;
  const args = parse(spec, await readBody(req));
  const digest = bodyDigest(JSON.stringify(Object.entries(args).sort(([a], [b]) => a.localeCompare(b))));
  if (cursor && (cursor.b !== digest || cursor.p.tier !== tier || cursor.m !== "single_page")) {
    throw new ApiError(400, "bad_request", "Repeat the original body and tier.");
  }
  const limits = TIERS[tier];
  if (key.startsWith("prices/") && limits.daily_window_months !== null) {
    const today = todayUtcMinus3(new Date(now()));
    const to = String(args.p_to ?? today);
    // The three credit RPCs default to current_date - 365, never to 'to' - 365.
    const from = String(args.p_from ?? new Date(Date.parse(today) - 365 * 86400000).toISOString().slice(0, 10));
    if (from < minusMonths(to, limits.daily_window_months)) {
      throw new ApiError(403, "forbidden_for_tier", "Reduce the daily credit window.");
    }
  }
  const result = await callRpc(ctx, spec.endpoint, args, true);
  if (!Array.isArray(result) || result.some(r => !r || typeof r !== "object" || Array.isArray(r))) {
    throw new ApiError(503, "unavailable", "Invalid data response.");
  }
  if (result.length > Math.min(SQL_PAGE, limits.rows_per_call ?? SQL_PAGE)) {
    throw new ApiError(400, "over_limit", "Narrow the query.");
  }
  // These SQL functions return one bounded set. Refuse to splice two versions
  // when a correction or a new filing lands between successive pages.
  const revision = bodyDigest(JSON.stringify(result));
  if (cursor && cursor.p.revision !== revision) throw new ApiError(409, "unavailable", "Data changed. Restart this read.");
  const page = slicePage(result as Row[], cursor?.n ?? 0, limits.page_max);
  const source = "/v2/" + key;
  const meta = { tier, endpoint: "api." + spec.endpoint, source, data_through: null, coverage_dataset: null };
  let next_page_url: string | undefined;
  if (page.more) {
    const token = await sealCursor({ v: 1, r: key, m: "single_page", q: {}, b: digest,
      p: { tier, revision }, n: page.pos.off }, secret);
    next_page_url = cfg.restUrl.replace(/\/rest\/v1$/, "") + "/functions/v1/silo-api" + source + "?cursor=" + token;
  }
  return json(200, { data: page.rows, meta, next_page_url }, {
    "RateLimit-Limit": String(rate.limit), "RateLimit-Remaining": String(rate.remaining),
  });
}

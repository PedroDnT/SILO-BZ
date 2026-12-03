// API v2 client. Two modes (see config.ts):
// - server mode: the browser calls this site's /api/v2 route, which holds the
//   integration key, so every visitor gets the Pro tier;
// - direct mode: the browser calls the API itself, with the visitor's own
//   token when signed in, so each visitor has their own tier and bucket.
//
// Rows pass through as the API returns them: nothing is filled, null stays
// null. A refused call surfaces its error text verbatim.
import { API_BASE } from "./config";

export type Row = Record<string, unknown>;

export interface Meta {
  resource: string;
  kind: string | null;
  request: Record<string, unknown>;
  id_known: boolean | null;
  endpoint?: string;
  source?: string;
  data_through?: string | null;
  tier_cap_reached?: boolean;
  [key: string]: unknown;
}

export interface Envelope<T = Row> {
  data: T[];
  meta: Meta;
  next_page_url?: string;
}

export interface Result<T = Row> {
  rows: T[];
  meta: Meta | null;
  /** More rows exist than this tier (or the page budget) could fetch. */
  truncated: boolean;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public retryAfter?: number,
  ) {
    super(message);
  }
}

function absolute(url: string): string {
  if (/^https?:\/\//.test(url)) return url;
  // next_page_url is "/v2/<resource>?cursor=..." relative to the function root.
  if (url.startsWith("/v2/")) return API_BASE.replace(/\/v2$/, "") + url;
  return API_BASE + (url.startsWith("/") ? url : `/${url}`);
}

async function getPage<T>(url: string, token: string | null, signal?: AbortSignal): Promise<Envelope<T>> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(absolute(url), { headers, signal });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const err = body?.error ?? body;
    const retry = Number(res.headers.get("Retry-After")) || undefined;
    throw new ApiError(
      res.status,
      err?.code ?? String(res.status),
      err?.message ?? `The API answered ${res.status}.`,
      retry,
    );
  }
  return body as Envelope<T>;
}

/**
 * Fetch a path and follow next_page_url up to maxPages. Each page counts as
 * one request against the tier's per-minute limit, so keep maxPages small.
 */
export async function fetchRows<T = Row>(
  path: string,
  token: string | null,
  { maxPages = 1, signal }: { maxPages?: number; signal?: AbortSignal } = {},
): Promise<Result<T>> {
  let env = await getPage<T>(path, token, signal);
  const rows = [...env.data];
  const meta = env.meta;
  let pages = 1;
  while (env.next_page_url && pages < maxPages) {
    env = await getPage<T>(env.next_page_url, token, signal);
    rows.push(...env.data);
    pages += 1;
  }
  const truncated = Boolean(env.next_page_url) || Boolean(env.meta?.tier_cap_reached ?? meta?.tier_cap_reached);
  return { rows, meta, truncated };
}

export function qs(params: Record<string, string | number | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

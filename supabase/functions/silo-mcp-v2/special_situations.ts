// Named aliases use the same gateway, caller tier, and provenance as the resource tools.
import { OPERATIONS_BY_PATH } from "../silo-api/operations.ts";
import { todayUtcMinus3 } from "../silo-api/params.ts";
import { citation, FORWARDED_HEADERS, gatewayBase, type Gateway, type ToolResult } from "./tools.ts";

const ALIASES = {
  get_forced_sellers: "/screens/forced-sellers",
  get_mark_dispersion: "/screens/mark-dispersion",
  get_carveout_and_assembly_radar: "/screens/carveout-radar",
  get_group_fiscal_legal_pulse: "/events/legal-fiscal-pulse",
} as const;

const PROFILES = ["INSOLVENCY_DIP", "REAL_ESTATE_CRI"] as const;
const WATCH_ID = /^(?:[0-9]{8}|[0-9]{14}|[0-9]{20}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}\/[0-9]{4}-[0-9]{2}|[0-9]{7}-[0-9]{2}\.[0-9]{4}\.[0-9]\.[0-9]{2}\.[0-9]{4})$/;
export const DOSSIER_NAME = "generate_special_sits_dossier";
export const SPECIAL_SITUATIONS_TOOL_NAMES = [...Object.keys(ALIASES), DOSSIER_NAME];

type Alias = keyof typeof ALIASES;
type Args = Record<string, unknown>;
type DossierSection = {
  signal: string;
  status: "observed" | "no_hits" | "unavailable";
  rows: unknown[];
  meta?: Record<string, unknown>;
  error?: unknown;
};

interface Deps {
  gateway: Gateway;
  env: (name: string) => string | undefined;
  headers: Headers | null;
}

interface Read {
  envelope: {
    data?: unknown[];
    meta?: Record<string, unknown>;
    error?: unknown;
  };
  status: number;
  retry: string | null;
  path: string;
}

function result(data: unknown, provenance: string, isError = false): ToolResult {
  return {
    content: [
      { type: "text", text: JSON.stringify(data) },
      { type: "text", text: provenance },
    ],
    ...(isError ? { isError: true } : {}),
  };
}

async function read(alias: Alias, args: Args, deps: Deps): Promise<Read> {
  const operation = OPERATIONS_BY_PATH.get(ALIASES[alias]);
  if (!operation) throw new Error(`Missing v2 operation ${ALIASES[alias]}`);
  const query = new URLSearchParams();
  for (const param of operation.parameters) {
    const value = args[param.name];
    if (value !== undefined && value !== null) query.set(param.name, String(value));
  }
  const headers = new Headers({ accept: "application/json" });
  for (const name of FORWARDED_HEADERS) {
    const value = deps.headers?.get(name);
    if (value) headers.set(name, value);
  }
  const suffix = query.toString();
  const path = `/v2${operation.path}${suffix ? `?${suffix}` : ""}`;
  const response = await deps.gateway(new Request(`${gatewayBase(deps.env)}${path}`, { headers }));
  return {
    envelope: await response.json(),
    status: response.status,
    retry: response.headers.get("Retry-After"),
    path,
  };
}

export async function callSpecialSitsAlias(alias: Alias, args: Args, deps: Deps): Promise<ToolResult> {
  const readout = await read(alias, args, deps);
  const retry = readout.retry ? ` · Retry-After ${readout.retry} s` : "";
  const provenance = `provenance: GET ${readout.path} · HTTP ${readout.status}${retry}` +
    citation(readout.envelope.meta);
  return result(readout.envelope, provenance, readout.status >= 400);
}

export function specialSitsAliasSpecs() {
  return (Object.entries(ALIASES) as [Alias, string][]).map(([name, path]) => {
    const operation = OPERATIONS_BY_PATH.get(path);
    if (!operation) throw new Error(`Missing v2 operation ${path}`);
    return {
      name,
      title: operation.title,
      description: `${operation.description} Cite source URLs and observation dates from the returned records.`,
      schema: {
        type: "object",
        properties: Object.fromEntries(operation.parameters.map((param) => [
          param.name,
          { ...param.schema, description: param.description },
        ])),
        required: operation.parameters.filter((param) => param.required).map((param) => param.name),
        additionalProperties: false,
      },
    };
  });
}

export const DOSSIER_SCHEMA = {
  type: "object",
  properties: {
    profile: { type: "string", enum: PROFILES },
    watchlist: {
      type: "array",
      maxItems: 5,
      items: {
        type: "string",
        pattern: WATCH_ID.source,
      },
      description: "Up to five CNPJ roots, corporate CNPJs, or CNJ process numbers.",
    },
  },
  required: ["profile", "watchlist"],
  additionalProperties: false,
};

async function section(signal: string, alias: Alias, args: Args, deps: Deps): Promise<DossierSection> {
  try {
    const { envelope, status } = await read(alias, args, deps);
    if (status >= 400) return { signal, status: "unavailable", rows: [], error: envelope.error };
    if (!Array.isArray(envelope.data)) throw new Error(`The ${alias} gateway response has no data array`);
    let availability: DossierSection["status"] = envelope.data.length ? "observed" : "no_hits";
    if (alias === "get_group_fiscal_legal_pulse" && envelope.data.length === 1) {
      const pulse = envelope.data[0] as {
        legal_events: unknown[];
        fiscal_signals: unknown[];
        fiscal_status: string;
      };
      if (!pulse.legal_events.length && !pulse.fiscal_signals.length) {
        availability = pulse.fiscal_status === "no_trigger_in_retained_scope" ? "no_hits" : "unavailable";
      }
    }
    return {
      signal,
      status: availability,
      rows: envelope.data,
      meta: envelope.meta,
    };
  } catch {
    return {
      signal,
      status: "unavailable",
      rows: [],
      error: { code: "gateway_error", message: "The gateway request failed or returned an invalid response." },
    };
  }
}

export async function callSpecialSitsDossier(args: Args, deps: Deps): Promise<ToolResult> {
  const profile = args.profile;
  const values = args.watchlist;
  if (!PROFILES.some((item) => item === profile) || !Array.isArray(values) || values.length > 5 ||
    values.some((value) => typeof value !== "string" || !WATCH_ID.test(value))) {
    return result({
      error: { code: "bad_request", message: "Provide one supported profile and up to five exact identifiers." },
    }, "No request was sent.", true);
  }
  // The MCP schema accepts only explicit corporate or court identifier formats.
  const watchlist = [...new Set(values.map((value) => value.replace(/\D/g, "")))];
  const sections: DossierSection[] = [];
  if (profile === "INSOLVENCY_DIP") {
    sections.push(await section("forced_sellers", "get_forced_sellers", { limit: 3 }, deps));
  } else {
    sections.push(await section("forced_sellers", "get_forced_sellers", { asset_type: "cri", limit: 3 }, deps));
    sections.push(await section("mark_dispersion", "get_mark_dispersion", { asset_type: "cri", limit: 3 }, deps));
    sections.push(await section("carveout_cri", "get_carveout_and_assembly_radar", { focus: "cri", limit: 3 }, deps));
    sections.push(await section("carveout_fnet", "get_carveout_and_assembly_radar", { focus: "fnet", limit: 3 }, deps));
  }
  for (const identifier of watchlist) {
    sections.push(await section("legal_fiscal_pulse", "get_group_fiscal_legal_pulse", {
      cnpj_or_root_or_process: identifier,
      limit: 3,
    }, deps));
  }
  if (!watchlist.length) {
    sections.push({
      signal: "legal_fiscal_pulse",
      status: "unavailable",
      rows: [],
      error: { code: "watchlist_required" },
    });
  }
  return result({
    profile,
    as_of: todayUtcMinus3(new Date()),
    sections,
  }, "Cite each row's exact source URL and observation date. Availability is reported for each section.");
}

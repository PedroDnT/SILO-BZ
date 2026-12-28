// The SQL catalog also describes the local adapter and direct database calls.
// Publish only its data dictionary. Both REST route styles and silo_coverage
// run this projection, while screens still reads its own SQL defaults.
import { type Tier, TIERS } from "../config.ts";
import type { Envelope } from "../envelope.ts";
import { ApiError } from "../errors.ts";
import type { ParsedRequest } from "../params.ts";
import type { CallContext } from "../postgrest.ts";
import { REGISTRY, RESOURCES_BY_NAME } from "../registry.ts";
import { type Row, runKind } from "./run.ts";

const COVERAGE = RESOURCES_BY_NAME.get("coverage")!;
const DICTIONARY_KEYS = [
  "kind", "version", "primitive", "metrics", "cotahist", "notebook_reducers",
  "applicability", "regime_breaks", "research", "screens", "id_types", "asset_classes", "freq",
];

function publicCatalog(row: Row | undefined, tier: Tier): Row {
  if (!row || typeof row.version !== "number" || !row.metrics || typeof row.metrics !== "object" || Array.isArray(row.metrics)) {
    throw new ApiError(500, "internal", "The data dictionary is missing its version or metric map.");
  }
  const dictionary = Object.fromEntries(DICTIONARY_KEYS.filter((key) => key in row).map((key) => [key, row[key]]));
  const pageMax = TIERS[tier].page_max;
  return {
    ...dictionary,
    agent: "Start at /v2/ or use silo_search. Check freshness with /v2/coverage or silo_coverage. Use ?help=all on a resource for its parameters.",
    endpoints: {
      index: "GET /v2/",
      catalog: "GET /v2/coverage/catalog",
      ...Object.fromEntries(REGISTRY.resources.map((r) => [r.name, `${r.method ?? "GET"} /v2/${r.name}`])),
    },
    constraints: [
      "Follow next_page_url while present. Keep the same body for POST. A result with meta.tier_cap_reached is partial.",
      "Choose panel metric names from metrics. Missing observations stay missing. Check applicability and regime_breaks before comparing series.",
    ],
    limits: {
      rows_per_response: { value: pageMax },
      page: { size: pageMax },
      tiers: TIERS,
    },
  };
}

export function coverage(req: ParsedRequest, ctx: CallContext): Promise<Envelope> {
  return runKind(COVERAGE, req, ctx, {
    rows: (plan, _values, rows) => plan.endpoint === "catalog" ? [publicCatalog(rows[0], ctx.tier ?? "anonymous")] : rows,
  });
}

// silo-mcp-v2 server wiring (index.ts serves it): one tool per v2 resource
// and named Special Situations tools, over the same gateway.
//
// Streamable HTTP, stateless: createMcpHandler builds a fresh McpServer per
// request.
// The silo-api gateway is built ONCE per handler (index.ts builds the handler
// at module level), so its 60 s tier cache (silo-api/tier.ts) serves every
// call, not one.
//
// Public: verify_jwt = false (supabase/config.toml, or --no-verify-jwt on
// deploy). The MCP request's Authorization header and its client IP headers
// (tier.ts CLIENT_IP_HEADERS) are copied to the gateway request: the gateway
// forwards a user JWT so the signed-in tier applies, treats the publishable
// key sent as a Bearer as anonymous, and counts an anonymous caller by its
// address. Nothing else of the caller's is forwarded.

import { createMcpHandler, fromJsonSchema, McpServer } from "@modelcontextprotocol/server";

import { MCP_CORS, withCors } from "../_shared/http.ts";
import { REGISTRY } from "../silo-api/registry.ts";
import type { Gate } from "../silo-api/tier.ts";
import type { Freshness } from "../silo-api/provenance.ts";
import { ANNOTATIONS, callTool, type FetchLike, type Gateway, makeGatewayFor, SERVER_INSTRUCTIONS, TOOLS } from "./tools.ts";
import { callSpecialSitsAlias, callSpecialSitsDossier, DOSSIER_NAME, DOSSIER_SCHEMA, SPECIAL_SITUATIONS_TOOL_NAMES, specialSitsAliasSpecs } from "./special_situations.ts";

export interface ServerDeps {
  fetchImpl?: FetchLike;
  env?: (name: string) => string | undefined;
  /** The gateway's Postgres gate; tests inject one. Default: silo-api's postgresGate. */
  gate?: Gate;
  /** meta.data_through's coverage read (#1176); tests inject one. Default: api.coverage(), cached per gateway. */
  freshness?: Freshness;
}

interface Resolved {
  env: (name: string) => string | undefined;
  fetchImpl: FetchLike;
  gateway: Gateway;
}

function resolve(deps: ServerDeps): Resolved {
  const fetchImpl: FetchLike = deps.fetchImpl ?? ((input, init) => fetch(input, init));
  const env = deps.env ?? ((name: string) => Deno.env.get(name));
  return { env, fetchImpl, gateway: makeGatewayFor({ env, fetchImpl, gate: deps.gate, freshness: deps.freshness }) };
}

export function buildServer(deps: ServerDeps | Resolved = {}, headers: Headers | null = null): McpServer {
  const r = "gateway" in deps ? deps : resolve(deps);
  const server = new McpServer(
    { name: "silo-v2", title: "SILO v2 — Brazilian public financial data, read-only", version: `api-${REGISTRY.version}` },
    { instructions: SERVER_INSTRUCTIONS +
      ` The ${SPECIAL_SITUATIONS_TOOL_NAMES.length} additional Special Situations tools read filings and legal or fiscal evidence. The dossier reports availability for each section.` },
  );
  for (const tool of TOOLS) {
    server.registerTool(
      tool.name,
      {
        title: tool.title,
        description: tool.description,
        // deno-lint-ignore no-explicit-any
        inputSchema: fromJsonSchema(tool.inputSchema as any),
        annotations: { ...tool.annotations, title: tool.title },
      },
      // deno-lint-ignore no-explicit-any
      (args: unknown) => callTool(tool.name, args, { env: r.env, fetchImpl: r.fetchImpl, gateway: r.gateway, headers }) as any,
    );
  }
  const toolDeps = { gateway: r.gateway, env: r.env, headers };
  for (const tool of specialSitsAliasSpecs()) {
    server.registerTool(
      tool.name,
      {
        title: tool.title,
        description: tool.description,
        // deno-lint-ignore no-explicit-any
        inputSchema: fromJsonSchema(tool.schema as any),
        annotations: { ...ANNOTATIONS, title: tool.title },
      },
      // deno-lint-ignore no-explicit-any
      (args: unknown) => callSpecialSitsAlias(tool.name, args as Record<string, unknown>, toolDeps) as any,
    );
  }
  server.registerTool(
    DOSSIER_NAME,
    {
      title: "Special Situations dossier",
      description: "Combine bounded filing, fiscal and judicial reads for one profile and up to five exact identifiers. Each section reports availability and source dates.",
      // deno-lint-ignore no-explicit-any
      inputSchema: fromJsonSchema(DOSSIER_SCHEMA as any),
      annotations: { ...ANNOTATIONS, title: "Special Situations dossier" },
    },
    // deno-lint-ignore no-explicit-any
    (args: unknown) => callSpecialSitsDossier(args as Record<string, unknown>, toolDeps) as any,
  );
  return server;
}

export function makeHandler(deps: ServerDeps = {}): (req: Request) => Promise<Response> {
  const resolved = resolve(deps); // one gateway for every request this handler serves
  const handler = createMcpHandler((ctx) => buildServer(resolved, ctx.requestInfo?.headers ?? null));
  return withCors(MCP_CORS, (req) => handler.fetch(req));
}

// Offline tests for silo-mcp-v2. fetch is stubbed: no network, no database.
//
//   deno test --allow-env supabase/functions/silo-mcp-v2/
//
// The first block exercises tools.ts directly (the resource tools and the call into
// the silo-api gateway); the second drives the real MCP SDK handler end to
// end over streamable HTTP, as an MCP client would see it.
// tests/test_mcp_v2.py checks the tool list against the registry offline.

import { assert, assertEquals, assertStringIncludes } from "@std/assert";

import { acceptedParams } from "../silo-api/params.ts";
import { REGISTRY, SHARED_NAMES } from "../silo-api/registry.ts";
import { callTool, citation, paramSchema, planCall, SERVER_INSTRUCTIONS, TOOLS, TOOLS_BY_NAME } from "./tools.ts";
import { callSpecialSitsAlias, callSpecialSitsDossier, SPECIAL_SITUATIONS_TOOL_NAMES } from "./special_situations.ts";
import { idDoc } from "./id_docs.ts";
// A static JSON import needs no --allow-read: the generated v2 OpenAPI file (scripts/gen_openapi_v2.py).
import OPENAPI from "../../../api-docs/v2/openapi.json" with { type: "json" };
import { makeHandler } from "./server.ts";
import type { Freshness } from "../silo-api/provenance.ts";

const ENV: Record<string, string> = {
  SUPABASE_URL: "https://example-ref.supabase.co/",
  SUPABASE_ANON_KEY: "test-anon-key",
  SILO_CURSOR_KEY: "test-cursor-key",
  SILO_GATEWAY_JWT: "test." + btoa(JSON.stringify({ role: "api_gateway" })).replace(/=+$/, "") + ".sig",
};
const env = (name: string) => ENV[name];
const JWT = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoiYXV0aGVudGljYXRlZCJ9.sig";

interface Captured {
  url: string;
  init: RequestInit;
}

/**
 * A stub PostgREST. The gateway's own gate RPCs (api.my_tier, api.rate_hit;
 * silo-api/tier.ts) are answered here and recorded in gateCalls: a bearer is
 * signed_in, and every hit is the first of the minute. Every other request
 * gets `body` and is recorded in calls.
 */
function stubFetch(status: number, body: string) {
  const calls: Captured[] = [];
  const gateCalls: Captured[] = [];
  const impl = (input: string, init: RequestInit): Promise<Response> => {
    const url = String(input);
    const json = (b: string, s = 200) => Promise.resolve(new Response(b, { status: s, headers: { "content-type": "application/json" } }));
    if (url.endsWith("/auth/v1/user")) {
      assertEquals(new Headers(init.headers).get("authorization"), `Bearer ${JWT}`);
      return json(JSON.stringify({ id: "00000000-0000-4000-8000-000000000001", role: "authenticated", is_anonymous: false }));
    }
    if (url.endsWith("/rpc/my_tier")) {
      gateCalls.push({ url, init });
      return json('"signed_in"');
    }
    if (url.endsWith("/rpc/rate_hit")) {
      gateCalls.push({ url, init });
      return json("1");
    }
    calls.push({ url, init });
    return json(body, status);
  };
  return { calls, gateCalls, impl };
}

const bearer = (token: string) => new Headers({ authorization: `Bearer ${token}` });

const sent = (c: Captured) => JSON.parse(String(c.init.body));

/** meta.data_through's coverage read, stubbed (#1176): no request, fixed dates. */
const FRESH: Freshness = () => Promise.resolve(new Map([["quotes", "2026-10-30"], ["funds_fidc", "2026-09-01"], ["fund_nav", "2026-10-31"]]));


// ---------------------------------------------------------------- tools.ts --

Deno.test("exactly 14 resource tools, one per registry resource, named silo_<resource>", () => {
  assertEquals(TOOLS.length, 14);
  assertEquals(TOOLS.map((t) => t.name), REGISTRY.resources.map((r) => `silo_${r.name}`));
  assertEquals(TOOLS_BY_NAME.size, 14, "no duplicate names");
  for (const t of TOOLS) {
    assertEquals(t.annotations.readOnlyHint, true, t.name);
    assertEquals(t.annotations.destructiveHint, false, t.name);
  }
});

Deno.test("schemas come from the registry: main and shared on top, hidden in options, enums with defaults", () => {
  for (const r of REGISTRY.resources) {
    const tool = TOOLS_BY_NAME.get(`silo_${r.name}`)!;
    const props = tool.inputSchema.properties as Record<string, Record<string, unknown>>;
    const all = acceptedParams(r);
    const top = [...new Set([...all.filter((p) => p.visibility === "main").map((p) => p.name), "cursor"])];
    const hidden = all.filter((p) => p.visibility === "hidden").map((p) => p.name);
    const extra = [hidden.length ? ["options"] : [], r.body?.length ? ["body"] : []].flat();
    assertEquals(Object.keys(props).sort(), [...top, ...extra].sort(), r.name);
    assert(top.filter((n) => !SHARED_NAMES.includes(n)).length <= 3, `${r.name}: at most 3 main parameters`);
    for (const p of all.filter((p) => p.visibility === "main" && p.name !== "id")) {
      assertEquals(props[p.name], paramSchema(p), `${r.name}.${p.name}`);
      if (p.type === "enum") {
        assertEquals(props[p.name].enum, p.values, `${r.name}.${p.name} enum`);
        assertEquals(props[p.name].default, p.default, `${r.name}.${p.name} default`);
      }
    }
    if (hidden.length) {
      const opts = props.options as { properties: Record<string, unknown>; additionalProperties: boolean };
      assertEquals(Object.keys(opts.properties).sort(), [...hidden].sort(), `${r.name} options`);
      assertEquals(opts.additionalProperties, false);
    }
    assertEquals(tool.inputSchema.additionalProperties, false, r.name);
  }
});

Deno.test("id is described per resource, never with the shared generic sentence, and matches the OpenAPI file", () => {
  const generic = REGISTRY.shared_parameters.id.doc;
  const spec = OPENAPI as { paths: Record<string, Record<string, { parameters?: Array<{ name: string; description: string }> }>> };
  let described = 0;
  for (const r of REGISTRY.resources) {
    const props = TOOLS_BY_NAME.get(`silo_${r.name}`)!.inputSchema.properties as Record<string, { description?: string }>;
    const doc = idDoc(r);
    assertEquals("id" in props, doc !== null, `${r.name}: an id argument exactly when the resource takes id`);
    if (doc === null) continue;
    described++;
    assertEquals(props.id.description, `${doc} Default: none.`, r.name);
    assert(!props.id.description!.includes(generic), `${r.name} reuses the generic id sentence`);
    const op = Object.values(spec.paths[`/${r.name}`])[0];
    const oasId = op.parameters!.find((p) => p.name === "id")!;
    assertEquals(oasId.description, props.id.description, `${r.name}: MCP and OpenAPI say the same about id`);
  }
  assertEquals(described, 9);
  assertStringIncludes(idDoc(REGISTRY.resources.find((r) => r.name === "fidc")!)!, "14-digit fund CNPJ");
});

Deno.test("prices: fields defaults to core and lives in options; the description says so", () => {
  const t = TOOLS_BY_NAME.get("silo_prices")!;
  const opts = (t.inputSchema.properties as Record<string, { properties: Record<string, { default?: unknown }> }>).options;
  assertEquals(opts.properties.fields.default, "core");
  assertStringIncludes(t.description, "options.fields=all");
});

Deno.test("planCall: top-level and options become one query; a list is comma-separated", () => {
  const plan = planCall(TOOLS_BY_NAME.get("silo_prices")!, { id: "PETR4", kind: "history", options: { fields: "all" } });
  assertEquals(plan.method, "GET");
  assertEquals(plan.path, "/v2/prices?id=PETR4&kind=history&fields=all");
  const cov = planCall(TOOLS_BY_NAME.get("silo_coverage")!, { dataset: ["quotes", "funds_fidc"] });
  assertEquals(cov.query.get("dataset"), "quotes,funds_fidc");
  const nulls = planCall(TOOLS_BY_NAME.get("silo_search")!, { q: "petrobras", kind: null });
  assertEquals(nulls.path, "/v2/search?q=petrobras", "a null argument is the default");
});

Deno.test("a call runs the gateway: one PostgREST request, the envelope verbatim", async () => {
  const rows = [{ id: "9512", id_type: "cd_cvm", asset_class: "cia", name: "X", isin: null, cnpj: "33000167000101", tickers: [], truncated: false }];
  const stub = stubFetch(200, JSON.stringify(rows));
  const res = await callTool("silo_search", { q: "petrobras" }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assert(!res.isError, JSON.stringify(res));
  assertEquals(stub.calls.length, 1);
  assertEquals(stub.calls[0].url, "https://example-ref.supabase.co/rest/v1/rpc/lookup");
  assertEquals(sent(stub.calls[0]), { p_query: "petrobras" });
  const h = stub.calls[0].init.headers as Record<string, string>;
  assertEquals(h["apikey"], "test-anon-key");
  assertEquals(h["Authorization"], `Bearer ${ENV.SILO_GATEWAY_JWT}`);
  assertEquals(h["X-Silo-User-Id"], undefined);
  const envelope = JSON.parse(res.content[0].text);
  assertEquals(envelope.data, rows, "rows pass through; null stays null");
  assertEquals(envelope.meta.resource, "search");
  assertEquals(envelope.meta.request.kind, "any", "the default is applied and echoed");
  assertStringIncludes(res.content[1].text, "GET /v2/search?q=petrobras");
});

Deno.test("silo_coverage publishes the same v2 catalog projection as REST", async () => {
  const research = { quotes: { gotchas: [] } };
  const stub = stubFetch(200, JSON.stringify({
    version: 81, metrics: {}, research, postgrest: { panel: "/rest/v1/rpc/panel" }, agent: "Use /v1/panel",
  }));
  const result = await callTool("silo_coverage", { kind: "catalog" }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assert(!result.isError);
  const [catalog] = JSON.parse(result.content[0].text).data;
  assertEquals(catalog.research, research);
  assertEquals(catalog.endpoints.catalog, "GET /v2/coverage/catalog");
  assert(!/postgrest|\/v1/i.test(result.content[0].text));
});

Deno.test("a 429 is isError with reason null, and its Retry-After is on the provenance line", async () => {
  const stub = stubFetch(200, "[]");
  const limited = (input: string, init: RequestInit): Promise<Response> =>
    String(input).endsWith("/rpc/rate_hit") ? Promise.resolve(new Response("999", { status: 200 })) : stub.impl(input, init);
  const res = await callTool("silo_search", { q: "petrobras" }, { env, freshness: FRESH, fetchImpl: limited });
  assertEquals(res.isError, true);
  const err = JSON.parse(res.content[0].text).error;
  assertEquals(err.code, "rate_limited");
  assertEquals(err.reason, null);
  assert(/· HTTP 429 · Retry-After \d+ s$/.test(res.content[1].text), res.content[1].text);
});

Deno.test("a gateway error is returned verbatim as isError", async () => {
  const pg = { code: "22023", message: "fidc_portfolio: refused, more than 1000 rows", hint: "pin p_kind", details: null };
  const stub = stubFetch(400, JSON.stringify(pg));
  const res = await callTool("silo_search", { q: "fundo", kind: "fund" }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assertEquals(res.isError, true);
  const err = JSON.parse(res.content[0].text).error;
  assertEquals(err.code, "over_limit");
  assertEquals(err.reason, "row_cap");
  assertEquals(err.message, pg.message, "SILO's refusal text is unchanged");
  assertEquals(err.innererror.sqlstate, "22023");
});

Deno.test("silo_coverage: a guessed dataset name is refused with the closest and the known names (#1177)", async () => {
  const rows = ["company_events", "financials", "funds_fidc", "quotes"].map((dataset) => ({
    dataset,
    as_of: "2026-11-13",
    complete_through: null,
    landed_at: null,
    landed_git_sha: null,
  }));
  for (const [guess, near] of [["company_financials", "Closest: financials, company_events."], ["cia", null]] as const) {
    const stub = stubFetch(200, JSON.stringify(rows));
    const res = await callTool("silo_coverage", { kind: "freshness", dataset: [guess] }, { env, freshness: FRESH, fetchImpl: stub.impl });
    assertEquals(res.isError, true);
    const err = JSON.parse(res.content[0].text).error;
    assertEquals(err.code, "bad_request");
    assertEquals(err.target, "dataset");
    assertStringIncludes(err.message, `no row has dataset ${guess}.`);
    if (near) assertStringIncludes(err.message, near);
    else assert(!err.message.includes("Closest"), err.message);
    assertStringIncludes(err.message, "Known: company_events, financials, funds_fidc, quotes.");
  }
  // The schema says where the valid names come from, so a caller need not guess.
  const dataset = (TOOLS_BY_NAME.get("silo_coverage")!.inputSchema.properties as Record<string, { description: string }>).dataset;
  assertStringIncludes(dataset.description, "the full list is the dataset column of kind=freshness");
  assertStringIncludes(dataset.description, "financials");
});

Deno.test("a bad argument is refused before any request, in the v2 error shape", async () => {
  const stub = stubFetch(200, "[]");
  const misplaced = await callTool("silo_prices", { id: "PETR4", fields: "all" }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assertEquals(misplaced.isError, true);
  const e1 = JSON.parse(misplaced.content[0].text).error;
  assertEquals(e1.code, "unknown_parameter");
  assertEquals(e1.target, "fields");
  assertStringIncludes(e1.message, "put it in options");
  const typo = await callTool("silo_prices", { id: "PETR4", options: { kind: "latest" } }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assertEquals(JSON.parse(typo.content[0].text).error.target, "options.kind");
  const enumBad = await callTool("silo_prices", { id: "PETR4", adjust: "dividends" }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assertEquals(JSON.parse(enumBad.content[0].text).error.code, "bad_request", "the gateway validates the value");
  assertEquals(stub.calls.length, 0);
  const unknown = await callTool("silo_nothing", {}, { env, freshness: FRESH, fetchImpl: stub.impl });
  assertEquals(unknown.isError, true);
});

Deno.test("portfolio: body lists in the JSON body; a caller's Bearer gives the signed-in tier", async () => {
  const stub = stubFetch(200, "[]");
  const args = { kind: "lookthrough", month: "2026-08-31", body: { id: ["33000167000101"] } };
  const anon = await callTool("silo_portfolio", args, { env, freshness: FRESH, fetchImpl: stub.impl });
  assertEquals(JSON.parse(anon.content[0].text).error.code, "forbidden_for_tier", "portfolio is signed-in only");
  assertEquals(stub.calls.length, 0);
  const signed = await callTool("silo_portfolio", args, { env, freshness: FRESH, fetchImpl: stub.impl, headers: bearer(JWT) });
  assert(!signed.isError, signed.content[0].text);
  assertEquals(stub.calls.length, 1);
  assert(stub.calls[0].url.endsWith("/rpc/portfolio_lookthrough"));
  assertEquals(sent(stub.calls[0]), { p_cnpjs: ["33000167000101"], p_month: "2026-08-31", p_max_depth: 4 });
  assertEquals((stub.calls[0].init.headers as Record<string, string>)["Authorization"], `Bearer ${ENV.SILO_GATEWAY_JWT}`);
});

Deno.test("a next page is a cursor the tool takes back", async () => {
  const rows = Array.from({ length: 11 }, (_, i) => ({ ticker: `T${i}`, isin: `I${i}`, first_observed: "2019-01-02", last_observed: "2026-10-30" }));
  const stub = stubFetch(200, JSON.stringify(rows));
  const first = await callTool("silo_search", { kind: "universe" }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assert(!first.isError, first.content[0].text);
  const envelope = JSON.parse(first.content[0].text);
  assert(envelope.next_page_url, "more rows than one anonymous page");
  const cursor = new URL(envelope.next_page_url).searchParams.get("cursor")!;
  assertStringIncludes(first.content[2].text, cursor);
  const second = await callTool("silo_search", { cursor }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assert(!second.isError, second.content[0].text);
  assertEquals(JSON.parse(second.content[0].text).data.length, 1);
});

Deno.test("a POST tool pages too: the hint and the call carry the same body with the cursor", async () => {
  const rows = Array.from({ length: 30 }, (_, i) => ({ cnpj: String(i).padStart(14, "0") }));
  const stub = stubFetch(200, JSON.stringify(rows));
  const deps = { env, freshness: FRESH, fetchImpl: stub.impl, headers: bearer(JWT) };
  const body = { id: ["33000167000101"] };
  const tool = TOOLS_BY_NAME.get("silo_portfolio")!;
  const limit = tool.top.includes("limit") ? { limit: 10 } : { options: { limit: 10 } };
  const first = await callTool("silo_portfolio", { kind: "fund_terms", ...limit, body }, deps);
  assert(!first.isError, first.content[0].text);
  const page1 = JSON.parse(first.content[0].text);
  assertEquals(page1.data.length, 10);
  const cursor = new URL(page1.next_page_url).searchParams.get("cursor")!;
  const hint = first.content[2].text;
  assertStringIncludes(hint, "the same body");
  assertStringIncludes(hint, cursor);
  // The hint's arguments are a call the tool takes as they stand.
  const next = JSON.parse(hint.slice(hint.indexOf("{"), hint.lastIndexOf("}") + 1));
  assertEquals(next, { body, cursor });

  // A cursor alone is refused before any request: the gateway would refuse the empty body.
  const before = stub.calls.length;
  const bare = await callTool("silo_portfolio", { cursor }, deps);
  assertEquals(bare.isError, true);
  assertEquals(JSON.parse(bare.content[0].text).error.target, "body");
  assertEquals(stub.calls.length, before);

  const second = await callTool("silo_portfolio", next, deps);
  assert(!second.isError, second.content[0].text);
  const page2 = JSON.parse(second.content[0].text);
  assertEquals(page2.data.length, 10);
  assertEquals(page2.data[0].cnpj, "00000000000010");
});

// ------------------------------------------------ through the MCP SDK -------

async function rpc(handler: (r: Request) => Promise<Response>, method: string, params: unknown, headers: Record<string, string> = {}) {
  const res = await handler(
    new Request("http://localhost/silo-mcp-v2", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        accept: "application/json, text/event-stream",
        "mcp-protocol-version": "2025-06-18",
        ...headers,
      },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
    }),
  );
  const text = await res.text();
  assertEquals(res.status, 200, text);
  const payload = text.trimStart().startsWith("{")
    ? text
    : text.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5)).join("");
  return JSON.parse(payload);
}

Deno.test("MCP: initialize advertises tools and the v2 instructions", async () => {
  const handler = makeHandler({ env, freshness: FRESH, fetchImpl: stubFetch(200, "[]").impl });
  const body = await rpc(handler, "initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "test", version: "0" } });
  assert(body.result?.capabilities?.tools, JSON.stringify(body));
  assertStringIncludes(body.result.instructions, "silo_search");
  assertStringIncludes(body.result.instructions, `${TOOLS.length} read-only resource tools`);
  assertStringIncludes(body.result.instructions, `${SPECIAL_SITUATIONS_TOOL_NAMES.length} additional Special Situations tools`);
  assert(!/preview/i.test(body.result.serverInfo.title + body.result.instructions));
});

Deno.test("MCP: tools/list returns resource tools and Special Situations tools, with read-only annotations", async () => {
  const handler = makeHandler({ env, freshness: FRESH, fetchImpl: stubFetch(200, "[]").impl });
  const body = await rpc(handler, "tools/list", {});
  const tools = body.result.tools as Array<{ name: string; annotations?: { readOnlyHint?: boolean }; inputSchema: { properties: Record<string, { enum?: string[]; default?: unknown }> } }>;
  assertEquals(tools.map((t) => t.name).sort(), [...TOOLS.map((t) => t.name), ...SPECIAL_SITUATIONS_TOOL_NAMES].sort());
  for (const t of tools) assertEquals(t.annotations?.readOnlyHint, true, t.name);
  const prices = tools.find((t) => t.name === "silo_prices")!;
  assertEquals(prices.inputSchema.properties.adjust.default, "split");
  assertEquals(prices.inputSchema.properties.kind.enum, ["history", "latest", "session", "index", "forward", "risk"]);
  assert("options" in prices.inputSchema.properties);
});

Deno.test("Special Situations aliases preserve filters and caller authorization", async () => {
  let request: Request | undefined;
  const deps = {
    env,
    headers: new Headers({ authorization: "Bearer caller-token" }),
    gateway: (req: Request) => {
      request = req;
      return Promise.resolve(Response.json({ data: [], meta: { endpoint: "api.signal_forced_sellers" } }));
    },
  };
  const response = await callSpecialSitsAlias("get_forced_sellers", { asset_type: "cri", limit: 3 }, deps);
  assert(request);
  assertEquals(new URL(request.url).pathname, "/functions/v1/silo-api/v2/screens/forced-sellers");
  assertEquals(new URL(request.url).searchParams.get("asset_type"), "cri");
  assertEquals(new URL(request.url).searchParams.get("limit"), "3");
  assertEquals(request.headers.get("authorization"), "Bearer caller-token");
  assertEquals(response.isError, undefined);
});

Deno.test("Special Situations dossier reports a gated section and deduplicates watchlist lookups", async () => {
  const paths: URL[] = [];
  const deps = {
    env,
    headers: null,
    gateway: (req: Request) => {
      const url = new URL(req.url);
      paths.push(url);
      const response = url.pathname.endsWith("/legal-fiscal-pulse")
        ? Response.json({ data: [{
          identifier: "39591218000101", legal_events: [], fiscal_signals: [],
          fiscal_status: "root_absent_from_retained_scope",
        }] })
        : Response.json({ error: { code: "forbidden_for_tier" } }, { status: 403 });
      return Promise.resolve(response);
    },
  };
  const response = await callSpecialSitsDossier({
    profile: "INSOLVENCY_DIP", watchlist: ["39.591.218/0001-01", "39591218000101"],
  }, deps);
  assertEquals(paths.length, 2);
  assertEquals(paths[1].searchParams.get("cnpj_or_root_or_process"), "39591218000101");
  const dossier = JSON.parse(response.content[0].text);
  assertEquals(dossier.profile, "INSOLVENCY_DIP");
  assertEquals(dossier.sections[0].status, "unavailable");
  assertEquals(dossier.sections[0].error.code, "forbidden_for_tier");
  assertEquals(dossier.sections[1].status, "unavailable");
});

Deno.test("Special Situations dossier retains successful sections when other gateway reads fail", async () => {
  const observed = { data: [{ instrument_id: "TEST42" }], meta: { source: "/v2/screens/forced-sellers" } };
  const deps = {
    env,
    headers: null,
    gateway: (req: Request) => {
      const url = new URL(req.url);
      switch (url.pathname.split("/").at(-1)) {
        case "forced-sellers":
          return Promise.resolve(Response.json(observed));
        case "mark-dispersion":
          return Promise.reject(new TypeError("Gateway connection closed"));
        case "carveout-radar":
          return Promise.resolve(url.searchParams.get("focus") === "cri"
            ? new Response("<h1>Bad Gateway</h1>", { status: 502 })
            : Response.json({ meta: {} }));
        case "legal-fiscal-pulse":
          return Promise.resolve(Response.json({ data: [] }));
        default:
          throw new Error(`Unexpected gateway path ${url.pathname}`);
      }
    },
  };
  const response = await callSpecialSitsDossier({ profile: "REAL_ESTATE_CRI", watchlist: ["39591218000101"] }, deps);
  assertEquals(response.isError, undefined);
  const { sections } = JSON.parse(response.content[0].text);
  assertEquals(sections.map(({ status }: { status: string }) => status), [
    "observed", "unavailable", "unavailable", "unavailable", "no_hits",
  ]);
  assertEquals(sections[0].rows, observed.data);
  assertEquals(sections[0].meta, observed.meta);
  for (const section of sections.slice(1, 4)) {
    assertEquals(section.rows, []);
    assertEquals(section.error.code, "gateway_error");
  }
});

Deno.test("MCP: tools/call returns the envelope; an error is isError; the Bearer reaches the gateway", async () => {
  const stub = stubFetch(200, "[]");
  const handler = makeHandler({ env, freshness: FRESH, fetchImpl: stub.impl });
  const ok = await rpc(handler, "tools/call", { name: "silo_coverage", arguments: {} });
  assert(!ok.result.isError, JSON.stringify(ok));
  assertEquals(JSON.parse(ok.result.content[0].text).meta.resource, "coverage");
  const refused = await rpc(handler, "tools/call", { name: "silo_screens", arguments: {} });
  assertEquals(refused.result.isError, true);
  assertEquals(JSON.parse(refused.result.content[0].text).error.code, "forbidden_for_tier");
  const n = stub.calls.length;
  await rpc(handler, "tools/call", { name: "silo_screens", arguments: {} }, { authorization: `Bearer ${JWT}` });
  assert(stub.calls.length > n, "signed in: screens is served, so the gateway called PostgREST");
  assertEquals((stub.calls[stub.calls.length - 1].init.headers as Record<string, string>)["Authorization"], `Bearer ${ENV.SILO_GATEWAY_JWT}`);
});

Deno.test("the caller's IP headers reach the gateway's rate bucket; nothing else is forwarded", async () => {
  const stub = stubFetch(200, "[]");
  const headers = new Headers({ "cf-connecting-ip": "203.0.113.7", "x-forwarded-for": "198.51.100.9", cookie: "s=1", apikey: "theirs" });
  const res = await callTool("silo_coverage", {}, { env, freshness: FRESH, fetchImpl: stub.impl, headers });
  assert(!res.isError, res.content[0].text);
  const hit = stub.gateCalls.find((c) => c.url.endsWith("/rpc/rate_hit"))!;
  assertEquals(sent(hit), { p_bucket: "ip:203.0.113.7" }, "counted by the caller's address, not one shared MCP bucket");
  const viaXff = stubFetch(200, "[]");
  await callTool("silo_coverage", {}, { env, freshness: FRESH, fetchImpl: viaXff.impl, headers: new Headers({ "x-forwarded-for": "198.51.100.9, 10.0.0.1" }) });
  assertEquals(sent(viaXff.gateCalls.find((c) => c.url.endsWith("/rpc/rate_hit"))!), { p_bucket: "ip:198.51.100.9" });
  const sentHeaders = stub.calls[0].init.headers as Record<string, string>;
  assertEquals(sentHeaders["apikey"], "test-anon-key", "the caller's apikey is never forwarded");
  assert(!Object.keys(sentHeaders).some((k) => k.toLowerCase() === "cookie"));
});

Deno.test("MCP: one gateway per handler, so the tier cache spans calls; the IP header reaches it", async () => {
  const stub = stubFetch(200, "[]");
  const handler = makeHandler({ env, freshness: FRESH, fetchImpl: stub.impl });
  for (let i = 0; i < 3; i++) {
    const out = await rpc(handler, "tools/call", { name: "silo_coverage", arguments: {} }, { authorization: `Bearer ${JWT}` });
    assert(!out.result.isError, JSON.stringify(out));
  }
  assertEquals(stub.gateCalls.filter((c) => c.url.endsWith("/rpc/my_tier")).length, 1, "api.my_tier once for three calls: the 60 s cache works");
  assertEquals(stub.gateCalls.filter((c) => c.url.endsWith("/rpc/rate_hit")).length, 3, "every call is still counted");
  await rpc(handler, "tools/call", { name: "silo_coverage", arguments: {} }, { "cf-connecting-ip": "203.0.113.8" });
  assertEquals(sent(stub.gateCalls[stub.gateCalls.length - 1]), { p_bucket: "ip:203.0.113.8" });
});

Deno.test("MCP: CORS preflight is answered", async () => {
  const handler = makeHandler({ env, freshness: FRESH, fetchImpl: stubFetch(200, "[]").impl });
  const res = await handler(new Request("http://localhost/silo-mcp-v2", { method: "OPTIONS" }));
  assertEquals(res.status, 204);
  assertEquals(res.headers.get("access-control-allow-origin"), "*");
});

// ------------------------------------------------------ citation (#1176) --

Deno.test("the provenance line cites meta.source, meta.endpoint and meta.data_through", async () => {
  const stub = stubFetch(200, "[]");
  const res = await callTool("silo_prices", { id: "PETR4" }, { env, freshness: FRESH, fetchImpl: stub.impl, headers: bearer(JWT) });
  assert(!res.isError, JSON.stringify(res));
  const meta = JSON.parse(res.content[0].text).meta;
  assert((meta.source as string).startsWith("/v2/prices?"), meta.source);
  assertEquals(meta.endpoint, "api.quote_history");
  assertEquals(meta.data_through, "2026-10-30");
  const line = res.content[1].text;
  assertStringIncludes(line, `cite: SILO ${meta.source}`);
  assertStringIncludes(line, "read api.quote_history");
  assertStringIncludes(line, "data through 2026-10-30 (coverage dataset quotes)");
  // An endpoint coverage has no row for says unknown, never a borrowed date.
  const search = await callTool("silo_search", { q: "petrobras" }, { env, freshness: FRESH, fetchImpl: stub.impl });
  assertStringIncludes(search.content[1].text, "read api.lookup · data through unknown");
});

Deno.test("the tool text tells an agent to cite meta.source, meta.endpoint and meta.data_through", () => {
  for (const t of TOOLS) {
    for (const f of ["meta.source", "meta.endpoint", "meta.data_through"]) assertStringIncludes(t.description, f, t.name);
  }
  assertStringIncludes(SERVER_INSTRUCTIONS, "Cite every figure by meta.source");
  assertEquals(citation(undefined), "");
  assertEquals(citation({ source: "/v2/coverage", endpoint: "api.coverage", data_through: null }), " · cite: SILO /v2/coverage · read api.coverage · data through unknown");
});

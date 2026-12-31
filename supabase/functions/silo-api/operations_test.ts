import { assert, assertEquals } from "@std/assert";
import { OPERATIONS, operationQuery, operationBody } from "./operations.ts";
import { REGISTRY } from "./registry.ts";
import { acceptedParams } from "./params.ts";
import { makeHandler } from "./server.ts";
import type { Freshness } from "./provenance.ts";
const FRESH: Freshness = () => Promise.resolve(new Map());
const base = "https://test.supabase.co/functions/v1/silo-api/v2";
const env = (n: string) => ({SUPABASE_URL:"https://test.supabase.co", SUPABASE_ANON_KEY:"test", SILO_CURSOR_KEY:"test-cursor-key"}[n]);
const gate = {tier: () => Promise.resolve("pro" as const), hit: () => Promise.resolve(1)};
Deno.test("each declared kind has one operation with real resource inputs and body fields", () => {
  const kinds = REGISTRY.resources.flatMap(r => Object.keys(r.kinds ?? {}).map(kind => `${r.name}/${kind}`));
  assertEquals(new Set(OPERATIONS.map(o => o.path)).size, kinds.length);
  assertEquals(OPERATIONS.map(o => `${o.resource}/${o.kind}`).sort(), kinds.sort());
  for (const op of OPERATIONS) {
    const r = REGISTRY.resources.find(r => r.name === op.resource)!;
    assert(r.kinds?.[op.kind]);
    const names = new Set([...acceptedParams(r).map(p => p.name), "cursor"]);
    for (const p of op.parameters) assert(names.has(p.target), `${op.path}: ${p.target}`);
    assert(!op.parameters.some(p => p.name === "kind" || p.name === "id"));
    for (const b of op.body) assert(r.body?.some(p => p.name === b.target));
    const input = new URLSearchParams(op.parameters.map(p => [p.name, "value"]));
    const output = operationQuery(op, input);
    for (const p of op.parameters) assertEquals(output.get(p.target), "value");
    if (op.body.length) {
      const body = Object.fromEntries(op.body.map(p => [p.name, ["x"]]));
      const translated = JSON.parse(operationBody(op, JSON.stringify(body)));
      for (const p of op.body) assertEquals(translated[p.target], ["x"]);
    }
  }
});
Deno.test("operation URLs require the v2 prefix before any upstream request", async () => {
  let calls = 0;
  const handler = makeHandler({ env, freshness: FRESH, gate, fetchImpl: () => {
    calls++;
    return Promise.resolve(Response.json([]));
  } });
  const root = base.slice(0, -3);
  for (const prefix of ["", "/v1", "/v20"]) {
    for (const op of OPERATIONS) {
      const response = await handler(new Request(root + prefix + op.path, { method: op.method }));
      assertEquals(response.status, 404, prefix + op.path);
    }
  }
  assertEquals(calls, 0);
});

Deno.test("explicit macro route preserves rows and Pro, omits only diagnostics", async () => {
  const rows = [{series:"CDI",date:"2026-11-12",value:null,unit:"pct_day"}];
  const h = makeHandler({env,freshness:FRESH, gate, fetchImpl: () => Promise.resolve(Response.json(rows))});
  for (const suffix of ["", "&details=true"]) {
    const res = await h(new Request(base + "/macro/series?series=CDI&from=2026-11-12&to=2026-11-12" + suffix));
    const b = await res.json();
    assertEquals(res.status,200); assertEquals(b.data,rows); assertEquals(b.meta.tier,"pro");
    assertEquals("request" in b.meta, !!suffix);
    assertEquals(b.meta.endpoint, "api.macro_series", "the citable endpoint stays by default (#1176)");
  }
  const legacy = await h(new Request(base + "/macro?kind=series&id=CDI&from=2026-11-12&to=2026-11-12"));
  assert("request" in (await legacy.json()).meta);
});
Deno.test("explicit routes refuse redundant, duplicate and invalid input", async () => {
  const h=makeHandler({env,freshness:FRESH,gate,fetchImpl:()=>{throw new Error("must not fetch");}});
  for(const q of ["kind=series", "id=CDI", "series=CDI&series=IGPM", "details=yes", "series=CDI&from=bad"]) {
    assertEquals((await h(new Request(base+"/macro/series?"+q))).status,400,q);
  }
  assertEquals((await h(new Request(base+"/macro/nonexistent"))).status,404);
});
Deno.test("new route pagination stays on the same operation and rejects a different kind", async () => {
  const rows = [{series:"CDI",date:"2026-11-11",value:1},{series:"CDI",date:"2026-11-12",value:2}];
  const h=makeHandler({env,freshness:FRESH,gate,fetchImpl:()=>Promise.resolve(Response.json(rows))});
  const first=await (await h(new Request(base+"/macro/series?series=CDI&from=2026-11-11&to=2026-11-12&limit=1&details=true"))).json();
  assert(first.next_page_url.startsWith(base+"/macro/series?cursor="));
  const second=await (await h(new Request(first.next_page_url))).json();
  assertEquals(second.data.length,1); assertEquals(second.meta.tier,"pro"); assert("request" in second.meta);
  const wrong=await h(new Request(first.next_page_url.replace("/macro/series?", "/macro/inflation?")));
  assertEquals(wrong.status,400);
});
Deno.test("explicit routes keep tier gates and errors", async () => {
  const anon={tier:()=>Promise.resolve("anonymous" as const),hit:()=>Promise.resolve(1)};
  const h=makeHandler({env,freshness:FRESH,gate:anon,fetchImpl:()=>Promise.resolve(Response.json([]))});
  const res=await h(new Request(base+"/macro/series?series=CDI"));
  assertEquals((await res.json()).meta.tier,"anonymous");
  assertEquals((await h(new Request(base+"/screens/list"))).status,403);
  const failure=makeHandler({env,freshness:FRESH,gate,fetchImpl:()=>Promise.resolve(Response.json({message:"bad token"},{status:401}))});
  assertEquals((await failure(new Request(base+"/macro/series?series=CDI"))).status,401);
});

Deno.test("Special Situations operations pass bounds and preserve source evidence", async () => {
  const calls: { endpoint: string; args: unknown }[] = [];
  const rows = [{ source_url: "https://dados.cvm.gov.br/evidence", evidence_date: "2026-12-04" }];
  const h = makeHandler({
    env, freshness: FRESH, gate,
    fetchImpl: (input, init) => {
      calls.push({ endpoint: String(input).split("/").at(-1)!, args: JSON.parse(String(init.body)) });
      return Promise.resolve(Response.json(rows));
    },
  });
  const plans = [
    ["/screens/forced-sellers?asset_type=debenture", "signal_forced_sellers", {
      p_asset_type: "debenture", p_min_outflow_pct: 3, p_limit: 15,
    }],
    ["/screens/mark-dispersion?asset_type=debenture&limit=2", "signal_mark_dispersion", {
      p_asset_type: "debenture", p_limit: 2,
    }],
    ["/screens/mark-dispersion?min_dispersion_bps=300&basis=peer_median", "signal_mark_dispersion", {
      p_min_dispersion_bps: 300, p_basis: "peer_median", p_limit: 15,
    }],
    ["/screens/carveout-radar?focus=securit&days_back=42&limit=3", "signal_carveout_events", {
      p_focus: "securit", p_days_back: 42, p_limit: 3,
    }],
    ["/events/legal-fiscal-pulse?cnpj_or_root_or_process=00010288220268160159&days_back=90&limit=7", "signal_legal_fiscal_pulse", {
      p_identifier: "00010288220268160159", p_days_back: 90, p_limit: 7,
    }],
    ["/events/rj-cases?process_number=00010288220268160159&to=2026-10-16", "rj_cases", {
      p_process: "00010288220268160159", p_to: "2026-10-16",
    }],
  ] as const;
  for (const [path, endpoint, args] of plans) {
    const result = await h(new Request(base + path));
    assertEquals(result.status, 200, path);
    const body = await result.json();
    assertEquals(calls.pop(), { endpoint, args });
    assertEquals(body.data, rows);
    assertEquals(body.meta.endpoint, `api.${endpoint}`);
    assertEquals(body.meta.data_through, null);
    assertEquals(body.next_page_url, undefined);
  }
});

Deno.test("Special Situations routes retain tier restrictions and reject ambiguous inputs", async () => {
  const noFetch = () => { throw new Error("the request should fail before issuing a query"); };
  const h = makeHandler({ env, freshness: FRESH, gate, fetchImpl: noFetch });
  for (const path of [
    "/screens/mark-dispersion?min_dispersion_bps=300",
    "/screens?kind=mark_dispersion&asset_type=fidc_quota",
    "/events/legal-fiscal-pulse",
    "/events/rj-cases?from=2026-10-17&to=2026-10-16",
  ]) {
    assertEquals((await h(new Request(base + path))).status, 400, path);
  }
  const anonymous = { tier: () => Promise.resolve("anonymous" as const), hit: () => Promise.resolve(1) };
  const anon = makeHandler({
    env, freshness: FRESH, gate: anonymous, fetchImpl: () => Promise.resolve(Response.json([])),
  });
  assertEquals((await anon(new Request(base + "/screens/forced-sellers"))).status, 403);
  assertEquals((await anon(new Request(base + "/events/rj-cases"))).status, 200);
});
Deno.test("hosted internal HTTP paths produce public HTTPS operation continuations", async () => {
  const rows=[{date:"2026-11-11",series:"CDI"},{date:"2026-11-12",series:"CDI"}];
  const h=makeHandler({env,freshness:FRESH,gate,fetchImpl:()=>Promise.resolve(Response.json(rows))});
  const r=await h(new Request("http://test.supabase.co/silo-api/v2/macro/series?series=CDI&from=2026-11-11&to=2026-11-12&limit=1"));
  const b=await r.json();
  assert(b.next_page_url.startsWith(base+"/macro/series?cursor="));
  assertEquals((await h(new Request(b.next_page_url))).status,200);
});

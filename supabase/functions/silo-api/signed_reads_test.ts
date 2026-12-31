// Standalone: no network access, API keys, database or third-party imports.
import { makeHandler } from "./server.ts";
import definitions from "./signed_reads.json" with { type: "json" };

const root = "https://test.supabase.co/functions/v1/silo-api/v2/";
const fixtures: Record<string, Record<string, unknown>> = {
  "funds/class-statistics": { level: "category", category: "Renda Fixa" },
  "funds/class-return-distribution": { classe_anbima: "RF", fundo_cotas: "S", month: "2026-05-01" },
  "prices/credit-market-history": { code: "TEST01", from: "2026-01-01", as_of: "2026-05-01T12:01:01-03:00" },
  "prices/credit-market-sessions": { as_of: "2026-05-01T15:01:01Z" },
  "prices/credit-implied-rate": { code: "TEST02" },
  "fidc/subordination": { cnpjs: ["00000000000001"], limit: 37, include_restatement_meta: false,
    as_of_date: "2026-05-01T12:01:01-03:00" },
  "portfolio/credit-returns": { codes: ["B", "A"], classes: [null, "II"], series: [2, null], end_month: "2026-01-01" },
};

function equal(actual: unknown, expected: unknown) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(JSON.stringify({ actual, expected }));
  }
}

function setup() {
  const state = {
    tier: "signed_in" as "signed_in" | "pro" | "anonymous", hits: 0, count: true,
    rows: [{ value: null }] as Record<string, unknown>[], calls: [] as string[],
  };
  const handle = makeHandler({
    env: name => ({ SUPABASE_URL: "https://test.supabase.co", SUPABASE_ANON_KEY: "test", SILO_CURSOR_KEY: "test-cursor-key" }[name]),
    gate: { tier: () => Promise.resolve(state.tier), hit: () => Promise.resolve(++state.hits) },
    now: () => Date.parse("2026-05-12T12:00:00Z"),
    fetchImpl: (url, init) => {
      const headers = new Headers(init.headers);
      equal(headers.get("Authorization"), null); // injected gate, no gateway key, no user token
      equal(headers.get("Prefer"), "count=exact");
      equal(headers.get("Content-Profile"), "api");
      equal(init.redirect, "error");
      state.calls.push(url.split("/").at(-1) + " " + init.body);
      return Promise.resolve(Response.json(state.rows, {
        headers: state.count ? { "content-range": "0-" + (state.rows.length - 1) + "/" + state.rows.length } : {},
      }));
    },
  });
  const post = (path: string, body: unknown, token = "test-user") => handle(new Request(
    path.startsWith("https:") ? path : root + path,
    { method: "POST", body: JSON.stringify(body), headers: token ? { Authorization: "Bearer " + token } : {} },
  ));
  return { state, post, handle };
}

Deno.test("every signed operation preserves actual RPC fields, cutoffs, nulls and order", async () => {
  const { state, post } = setup();
  equal(Object.keys(definitions).sort(), Object.keys(fixtures).sort());
  for (const [path, spec] of Object.entries(definitions)) {
    const input = fixtures[path];
    const response = await post(path, input);
    equal(response.status, 200);
    const body = await response.json();
    equal(body.data, state.rows);
    equal(body.meta.endpoint, "api." + spec.endpoint);
    equal(body.meta.tier, "signed_in");
    equal(body.meta.source, "/v2/" + path);
    equal(body.meta.data_through, null);
    const expected = Object.fromEntries(Object.entries(input).map(([k, v]) => ["p_" + k, v]));
    equal(state.calls.at(-1), spec.endpoint + " " + JSON.stringify(expected));
  }
  equal(state.hits, 7);
});

Deno.test("no anonymous, integration, guessed RPC, invalid list, missing cutoff zone or over-quota path", async () => {
  const { state, post } = setup();
  const path = "portfolio/credit-returns", body = fixtures[path];
  for (const token of ["", "silo_int_test", "sb_publishable_test"]) equal((await post(path, body, token)).status, 401);
  state.tier = "anonymous";
  equal((await post(path, body)).status, 403);
  state.tier = "signed_in";
  equal((await post("prices/rate_hit", {})).status, 404);
  for (const bad of [{}, { ...body, series: [1] }, { ...body, endpoint: "rate_hit" }, { ...body, codes: [] },
    { ...body, end_month: "2026-02-30" }, { ...body, codes: Array(71).fill("A") }]) {
    equal((await post(path, bad)).status, 400);
  }
  equal((await post("prices/credit-market-sessions", { as_of: "2025-01-01T12:00:00" })).status, 400);
  equal((await post("prices/credit-market-history", { code: "TEST", from: "2000-01-01" })).status, 403);
  equal((await post("fidc/subordination", { cnpjs: ["12345678901"] })).status, 400);
  state.hits = 30;
  equal((await post(path, body)).status, 429);
  equal(state.calls, []);
});

Deno.test("subordination requires CNPJs or a start date before fetching filings", async () => {
  const { state, post } = setup();
  const path = "fidc/subordination";
  equal((await post(path, {})).status, 400);
  equal((await post(path, { date_to: "2026-04-30" })).status, 400);
  equal(state.calls, []);
  equal((await post(path, { date_from: "2026-04-01" })).status, 200);
  equal((await post(path, { cnpjs: ["00000000000001"] })).status, 200);
});

Deno.test("a signed walk rejects a changed body, tier, operation, data or missing count", async () => {
  const { state, post } = setup();
  const path = "portfolio/credit-returns", body = fixtures[path];
  state.rows = Array.from({ length: 101 }, (_, value) => ({ value }));
  const first = await (await post(path, body)).json();
  equal(first.data.length, 100);
  const next = first.next_page_url;
  equal((await (await post(next, body)).json()).data, [{ value: 100 }]);
  equal((await post(next, { ...body, codes: ["A", "B"] })).status, 400);
  equal((await post(next.replace(path, "prices/credit-market-sessions"), {})).status, 400);
  state.tier = "pro";
  equal((await post(next, body)).status, 400);
  state.tier = "signed_in";
  state.rows[0].value = 2;
  equal((await post(next, body)).status, 409);
  state.count = false;
  equal((await post(path, body)).status, 503);
});

Deno.test("stream limit counts UTF-8 bytes and cancels on overflow even without a reliable length", async () => {
  const { state, handle } = setup();
  const url = root + "funds/class-statistics";
  const headers = { Authorization: "Bearer test-user" };
  const atLimit = "{}" + " ".repeat(65534);
  equal((await handle(new Request(url, { method: "POST", headers, body: atLimit }))).status, 200);
  for (const length of [null, "2", "65537"]) {
    let cancelled = false;
    let reads = 0;
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) {
        reads++;
        controller.enqueue(new TextEncoder().encode("é".repeat(16385)));
        if (reads > 3) controller.close();
      },
      cancel() { cancelled = true; },
    }, { highWaterMark: 0 });
    const requestHeaders = new Headers(headers);
    if (length !== null) requestHeaders.set("Content-Length", length);
    const result = await handle(new Request(url, { method: "POST", body: stream, headers: requestHeaders }));
    equal(result.status, 413);
    equal(cancelled, true);
    equal(reads, length === "65537" ? 0 : 2);
  }
  equal(state.calls.length, 1);
});

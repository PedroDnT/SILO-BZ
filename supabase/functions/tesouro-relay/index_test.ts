import { CSV_URL, handle, UNREACHABLE_HEADER } from "./index.ts";

function eq(a: unknown, b: unknown) {
  if (a !== b) throw new Error(`expected ${String(b)}, got ${String(a)}`);
}

const URL_ = "https://x.supabase.co/functions/v1/tesouro-relay";
const ok = (seen: string[]): typeof fetch =>
  ((input: string | URL | Request) => {
    seen.push(String(input));
    return Promise.resolve(new Response("Tipo Titulo;Data Vencimento\n", {
      status: 200, headers: { "content-type": "text/csv" },
    }));
  }) as typeof fetch;

Deno.test("no token configured refuses everything", async () => {
  const r = await handle(new Request(URL_, { headers: { "x-relay-token": "" } }), "");
  eq(r.status, 503);
});

Deno.test("a wrong token is refused and nothing is fetched", async () => {
  const seen: string[] = [];
  const r = await handle(new Request(URL_, { headers: { "x-relay-token": "nope" } }), "secret", ok(seen));
  eq(r.status, 401);
  eq(seen.length, 0);
});

Deno.test("a query is refused: the relay serves one fixed file", async () => {
  const seen: string[] = [];
  const req = new Request(`${URL_}?url=https://evil.example`, { headers: { "x-relay-token": "secret" } });
  eq((await handle(req, "secret", ok(seen))).status, 400);
  eq(seen.length, 0);
});

Deno.test("POST is refused", async () => {
  const req = new Request(URL_, { method: "POST", headers: { "x-relay-token": "secret" } });
  eq((await handle(req, "secret", ok([]))).status, 405);
});

Deno.test("the good token fetches the fixed file and passes the body through", async () => {
  const seen: string[] = [];
  const req = new Request(URL_, { headers: { "x-relay-token": " secret\n" } });
  const r = await handle(req, "secret", ok(seen));
  eq(r.status, 200);
  eq(seen[0], CSV_URL);
  eq(r.headers.get("content-type"), "text/csv");
  eq(await r.text(), "Tipo Titulo;Data Vencimento\n");
});

Deno.test("an upstream status is passed through unchanged", async () => {
  const f = (() => Promise.resolve(new Response("gone", { status: 404 }))) as typeof fetch;
  const r = await handle(new Request(URL_, { headers: { "x-relay-token": "secret" } }), "secret", f);
  eq(r.status, 404);
});

Deno.test("an upstream 502 passes through without the unreachable header", async () => {
  const f = (() => Promise.resolve(new Response("bad gateway", { status: 502 }))) as typeof fetch;
  const r = await handle(new Request(URL_, { headers: { "x-relay-token": "secret" } }), "secret", f);
  eq(r.status, 502);
  eq(r.headers.get(UNREACHABLE_HEADER), null);
});

Deno.test("a connect failure upstream is a 502", async () => {
  const f = (() => Promise.reject(new TypeError("connection refused"))) as typeof fetch;
  const r = await handle(new Request(URL_, { headers: { "x-relay-token": "secret" } }), "secret", f);
  eq(r.status, 502);
  eq(r.headers.get(UNREACHABLE_HEADER), "1");
});

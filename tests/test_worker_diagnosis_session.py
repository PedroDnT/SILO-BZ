"""Exercise the production Durable Object with a local Auth and engine stub."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

WORKER = Path(__file__).resolve().parents[1] / "deploy/cloudflare/src/index.ts"
LOADER = """
import { existsSync } from "node:fs";
export async function resolve(specifier, context, nextResolve) {
  if (specifier === "@cloudflare/containers") {
    const source = "export class Container { async fetch() { return Response.json(this.envVars); } } export class ContainerProxy {} export function getContainer() {}";
    return { url: "data:text/javascript," + encodeURIComponent(source), shortCircuit: true };
  }
  if (specifier.startsWith("./") && context.parentURL?.endsWith(".ts")) {
    const candidate = new URL(specifier + ".ts", context.parentURL);
    if (existsSync(candidate)) return nextResolve(candidate.href, context);
  }
  return nextResolve(specifier, context);
}
"""

RUN = """
import assert from "node:assert/strict";
const { HealthContainer } = await import(process.argv[2]);
const account = { id: "dedicated", email: "operator@example.invalid", password: "synthetic", apikey: "sb_publishable_test" };
const start = (secret) => new HealthContainer({}, { SILO_DIAGNOSIS_AUTH: secret, DEMO_ACCESS_TOKEN: "demo" });
const upload = () => new Request("http://container/diagnose", { method: "POST", headers: { "x-silo-user-id": "wrong" } });
let calls = 0;
const secret = JSON.stringify(account);
const auth = { id: "dedicated", role: "authenticated", is_anonymous: false };
const ok = { expires_in: 3600, user: auth, access_token: "signed-session", refresh_token: "private-refresh" };
let result = ok;
globalThis.fetch = async (url, init) => {
  assert.equal(url, "https://zcjbtpxuhdekpwcxmepn.supabase.co/auth/v1/token?grant_type=password");
  assert.equal(init.redirect, "manual");
  assert.equal(init.method, "POST");
  assert.equal(new Headers(init.headers).get("apikey"), account.apikey);
  assert.deepEqual(JSON.parse(init.body), { email: account.email, password: account.password });
  calls++;
  if (result === "error") throw new Error(account.password);
  if (result === "redirect") return Response.redirect("https://untrusted.invalid/", 307);
  if (result === "denied") return new Response(account.password, { status: 401 });
  return Response.json(result);
};
for (const path of ["/health", "/trace/some-id"]) {
  const out = await start(secret).fetch(new Request("http://container" + path));
  assert.equal((await out.json()).SILO_USER_JWT, undefined);
}
for (const value of [undefined, "{", "{}", JSON.stringify({...account, apikey: "sb_secret_not-a-public-key"})]) {
  assert.equal((await start(value).fetch(upload())).status, 503);
}
assert.equal(calls, 0);
for (const token of ["signed-session", "new-session"]) {
  result = { ...ok, access_token: token };
  const res = await start(secret).fetch(upload());
  const vars = await res.json();
  assert.equal(vars.SILO_USER_JWT, token);
  for (const item of [account.password, account.email, account.apikey, ok.refresh_token]) {
    assert(!JSON.stringify(vars).includes(item));
  }
}
assert.equal(calls, 2);
for (result of ["error", "denied", "redirect", {}, {...ok, expires_in: 2}, {...ok, access_token: ""},
                {...ok, user: {...auth, id: "other"}}, {...ok, user: {...auth, role: "admin"}},
                {...ok, user: {...auth, is_anonymous: true}}]) {
  const before = calls;
  const r = await start(secret).fetch(upload());
  assert.equal(calls, before + 1);
  assert.equal(r.status, 503);
  const body = await r.text();
  assert(!body.includes(account.password) && !body.includes(ok.access_token));
}
"""


def test_diagnosis_uses_a_fresh_session_and_keeps_password_out_of_the_engine(tmp_path):
    node = shutil.which("node")
    if not node or int(subprocess.check_output([node, "--version"], text=True).lstrip("v").split(".")[0]) < 22:
        pytest.skip("Worker session tests require Node 22+")
    loader = tmp_path / "loader.mjs"
    script = tmp_path / "run.mjs"
    loader.write_text(LOADER)
    script.write_text(RUN)
    subprocess.run([node, "--experimental-strip-types", "--no-warnings", "--loader",
                    str(loader), str(script), WORKER.as_uri()], check=True, timeout=30)

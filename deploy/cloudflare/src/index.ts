// The portfolio-diagnosis demo on Cloudflare (map #510, slice E step 2).
//
// GET  /          the upload page (Portuguese, token field, downloads the PDF)
// GET  /health    answered by the Worker itself, public, no container
// POST /diagnose  needs the shared token; starts a fresh engine Container for
//                 this upload alone, forwards the statement with
//                 `Authorization: Bearer`, returns the PDF, then stops it; answers the run's R2 trace key
//                 as `x-silo-trace-key` (the page links to /traces#<key>)
// GET  /traces    the owner's trace page (static shell, no data): asks for the token, lists runs, shows where an
//                 asset's exposure comes from and downloads a run's PDF; /traces#<trace key> opens one run
// GET  /api/traces, /api/traces/exposure, /api/traces/pdf, /api/traces/report, /api/traces/agents, /api/traces/investigation
//                 need the owner token; read the private R2 bucket through the binding (see below)
// Anything else   404
//
// Clients send the token as `x-demo-token` (the scheme of the first deploy) or
// as `Authorization: Bearer`. It is compared as a SHA-256 digest with
// timingSafeEqual. Invocation logs stay off in wrangler.jsonc. Persistence logs
// contain only fixed status/reason codes; no request, exception or portfolio text.
//
// Storage (ADR 0003): the uploaded statement is never stored; its bytes are only
// forwarded. After answering, each run's trace is written to the private R2
// bucket bound as TRACES (only this Worker writes it, through the binding):
// traces/YYYY/MM/DD/<trace_id>.json (OTLP/JSON, the date is UTC), the masked
// engine JSON as artifacts/<sha256>.json and the PDF as artifacts/<sha256>.pdf, and (engine 1.12) the
// public documents the investigator read as docs/<source>/<id>/<sha256>.txt.
// Holder, CPF and account are masked by the engine's readers before any of it
// exists. No KV, D1 or DO storage of our own.
import { Container, ContainerProxy, getContainer } from "@cloudflare/containers";
import { agentTimeline, type InvestigationDoc, investigationView } from "./agents";
import { type EngineDoc, exposureFlows, exposureText, topGroups, traceRootAttribute } from "./exposure";
import { PAGE, TRACES_PAGE } from "./pages";

// The outbound allow-list runs through ContainerProxy, which must be exported.
export { ContainerProxy };

export interface Env {
	ENGINE: DurableObjectNamespace<HealthContainer>;
	// Private R2 bucket silo-diagnosis-traces (wrangler.jsonc).
	TRACES: R2Bucket;
	// Workers Rate Limiting bindings (`ratelimits` in wrangler.jsonc, #892), one per route family.
	DIAGNOSE_LIMITER: RateLimit;
	TRACES_LIMITER: RateLimit;
	DEMO_ACCESS_TOKEN?: string;
	SILO_DIAGNOSIS_AUTH?: string;
	DEMO_OWNER_TOKEN?: string;
	OPENAI_API_KEY?: string;
	// Engine 1.12 (#605): the investigator of official documents and its web fallback (Exa).
	EXA_API_KEY?: string;
	SILO_INVESTIGATOR?: string;
	SILO_LLM_PROVIDER?: string;
	SILO_LLM_MODEL?: string;
	SILO_LLM_EFFORT?: string;
	SILO_LLM_EFFORT_REDATOR?: string;
	SILO_LLM_EFFORT_REVISOR?: string;
	// "allowlist" (default): only the hosts below. "open": internet on.
	EGRESS?: string;
}

export interface EngineContainer {
	fetch(request: Request): Promise<Response>;
	stop(): Promise<void>;
	destroy(): Promise<void>;
}

export interface WorkerDeps {
	getContainer?: (namespace: Env["ENGINE"], id: string) => EngineContainer;
	timingSafeEqual?: (a: ArrayBuffer, b: ArrayBuffer) => boolean;
	now?: () => number;
}

export type FetchHandler = (request: Request, env: Env, ctx: ExecutionContext) => Promise<Response>;

const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const TOKEN_HEADER = "x-demo-token";
// The engine names each run's trace here; not passed through (not in PASS_HEADERS).
const TRACE_HEADER = "x-silo-trace-id";
// The intended R2 key, not confirmation of persistence. Background work publishes the trace last.
// Reading that key still needs the token, which the caller of /diagnose already holds.
const TRACE_KEY_HEADER = "x-silo-trace-key";
const TRACE_ID = /^[0-9a-f]{32}$/;
const SHA256_KEY = /^artifacts\/[0-9a-f]{64}\.(json|html)$/;
// The owner's trace page reads only keys of these two shapes: no other path reaches the bucket.
const TRACE_KEY = /^traces\/\d{4}\/\d{2}\/\d{2}\/[0-9a-f]{32}\.json$/;
const SHA256 = /^[0-9a-f]{64}$/;
const TICKER = /^[A-Za-z0-9]{1,12}$/;
// Engine 1.12 (#605, Q35): public documents the investigator read, keyed by source, id and the text's SHA-256.
const DOC_KEY = /^docs\/(fnet|rad|web)\/[A-Za-z0-9_.-]{1,128}\/([0-9a-f]{64})\.txt$/;
// the authenticated v2 gateway, the LLM provider, and (engine 1.12, #605) the investigator's
// public sources: B3 Fundos.NET, CVM RAD and Exa. Nothing else.
const EGRESS_ALLOWED = [
	"zcjbtpxuhdekpwcxmepn.supabase.co",
	"api.openai.com",
	"fnet.bmfbovespa.com.br",
	"www.rad.cvm.gov.br",
	"api.exa.ai",
];
// Response headers of the engine passed back to the client: status, sizes,
// timings and cost only, never content.
const PASS_HEADERS = [
	"content-type",
	"content-disposition",
	"x-silo-narrative",
	"x-silo-provider",
	"x-silo-cost-usd",
	"x-silo-seconds",
	"x-silo-stage",
	"x-silo-error",
	"x-silo-error-status",
	"x-silo-error-code",
	"x-silo-engine-rev",
	"x-silo-narrative-reason",
	"x-silo-llm-calls",
	// engine 1.7: a 503 when SILO did not answer says when to try again
	"retry-after",
];

// Only the Worker receives the renewable credential. Each accepted upload
// starts a separate engine, which receives one short-lived user session.
async function diagnosisSession(value: string | undefined): Promise<string | null> {
	if (!value) return null;
	try {
		const { email, password, id, apikey } = JSON.parse(value);
		if (![email, password, id, apikey].every(v => typeof v === "string" && v.trim()) ||
			!apikey.startsWith("sb_publishable_")) return null;
		const response = await fetch("https://zcjbtpxuhdekpwcxmepn.supabase.co/auth/v1/token?grant_type=password", {
			method: "POST",
			headers: { apikey, "content-type": "application/json" },
			body: JSON.stringify({ email, password }),
			// workerd supports manual or follow. Reject all 3xx below without
			// forwarding the sign-in body or project key to another URL.
			redirect: "manual",
			signal: AbortSignal.timeout(10000),
		});
		if (!response.ok) {
			await response.body?.cancel();
			return null;
		}
		const data = await response.json<{
			user?: { id: string; role: string; is_anonymous: boolean };
			access_token?: string;
			expires_in?: number;
		}>();
		if (data.user?.id !== id || data.user?.role !== "authenticated" || data.user?.is_anonymous !== false ||
			typeof data.expires_in !== "number" || data.expires_in < 300 ||
			typeof data.access_token !== "string" || !data.access_token) return null;
		return data.access_token;
	} catch {
		// Auth errors may contain identifiers or tokens. Never return or log them.
		return null;
	}
}

// The class keeps the name of the first deploy (#519) so the Durable Object
// namespace and the Container application carry over; it now runs the engine
// image (deploy/cloudflare/engine/Dockerfile).
export class HealthContainer extends Container<Env> {
	defaultPort = 8080;
	private readonly diagnosisAuth?: string;
	// Billed while up. Each upload gets its own instance and the Worker stops it
	// after the answer; this only covers a client that went away mid-report.
	// An open request keeps the instance alive past it.
	sleepAfter = "60s";

	constructor(ctx: DurableObjectState, env: Env) {
		super(ctx, env);
		const open = (env.EGRESS ?? "allowlist") === "open";
		this.enableInternet = open;
		if (!open) {
			this.allowedHosts = EGRESS_ALLOWED;
			// Without it HTTPS is not filtered; the image trusts the platform CA.
			this.interceptHttps = true;
		}
		const vars: Record<string, string> = {
			DEMO_ACCESS_TOKEN: env.DEMO_ACCESS_TOKEN ?? "",
			SILO_LLM_PROVIDER: env.SILO_LLM_PROVIDER ?? "openai",
			SILO_TRUST_CF_CA: open ? "0" : "1",
		};
		this.diagnosisAuth = env.SILO_DIAGNOSIS_AUTH;
		if (env.OPENAI_API_KEY) vars.OPENAI_API_KEY = env.OPENAI_API_KEY;
		if (env.EXA_API_KEY) vars.EXA_API_KEY = env.EXA_API_KEY;
		if (env.SILO_INVESTIGATOR) vars.SILO_INVESTIGATOR = env.SILO_INVESTIGATOR;
		if (env.SILO_LLM_MODEL) vars.SILO_LLM_MODEL = env.SILO_LLM_MODEL;
		if (env.SILO_LLM_EFFORT) vars.SILO_LLM_EFFORT = env.SILO_LLM_EFFORT;
		if (env.SILO_LLM_EFFORT_REDATOR) vars.SILO_LLM_EFFORT_REDATOR = env.SILO_LLM_EFFORT_REDATOR;
		if (env.SILO_LLM_EFFORT_REVISOR) vars.SILO_LLM_EFFORT_REVISOR = env.SILO_LLM_EFFORT_REVISOR;
		this.envVars = vars;
	}

	override async fetch(request: Request): Promise<Response> {
		if (request.method === "POST" && new URL(request.url).pathname === "/diagnose") {
			const session = await diagnosisSession(this.diagnosisAuth);
			if (!session) return erro(503, "Não foi possível autenticar o serviço de dados.");
			this.envVars = { ...this.envVars, SILO_USER_JWT: session };
		}
		return super.fetch(request);
	}

	// The default hooks log; this one logs nothing and lets the Worker answer 503.
	override onError(error: unknown): never {
		throw error;
	}
}

function reply(status: number, body: string, type = "text/plain; charset=utf-8", extra: Record<string, string> = {}): Response {
	return new Response(body, {
		status,
		headers: { "content-type": type, "cache-control": "no-store", "x-silo-origin": "worker", ...extra },
	});
}

function erro(status: number, message: string): Response {
	return reply(status, JSON.stringify({ erro: message }), "application/json; charset=utf-8");
}

async function digest(value: string): Promise<ArrayBuffer> {
	return crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
}

async function tokenMatches(
	given: string | null,
	expected: string,
	timingSafeEqual: (a: ArrayBuffer, b: ArrayBuffer) => boolean,
): Promise<boolean> {
	if (!given) return false;
	const [a, b] = await Promise.all([digest(given), digest(expected)]);
	return timingSafeEqual(a, b);
}

function givenToken(request: Request): string | null {
	const header = request.headers.get(TOKEN_HEADER);
	if (header) return header.trim();
	const auth = request.headers.get("authorization") ?? "";
	const [scheme, ...rest] = auth.split(" ");
	return scheme.toLowerCase() === "bearer" && rest.length ? rest.join(" ").trim() : null;
}

// Reads the body up to the limit; null when it is larger. Never buffers more
// than the limit plus one chunk, whatever the client claims.
async function readCapped(body: ReadableStream<Uint8Array> | null): Promise<Uint8Array | null> {
	if (!body) return new Uint8Array(0);
	const reader = body.getReader();
	const chunks: Uint8Array[] = [];
	let size = 0;
	for (;;) {
		const { done, value } = await reader.read();
		if (done) break;
		size += value.byteLength;
		if (size > MAX_UPLOAD_BYTES) {
			await reader.cancel();
			return null;
		}
		chunks.push(value);
	}
	const out = new Uint8Array(size);
	let at = 0;
	for (const c of chunks) {
		out.set(c, at);
		at += c.byteLength;
	}
	return out;
}

async function diagnose(request: Request, env: Env, ctx: ExecutionContext, deps: Required<WorkerDeps>): Promise<Response> {
	// Fail closed: without the secret nothing is started.
	if (!env.DEMO_ACCESS_TOKEN) return erro(503, "Serviço não configurado.");
	if (!(await tokenMatches(givenToken(request), env.DEMO_ACCESS_TOKEN, deps.timingSafeEqual))) {
		return erro(401, "Acesso não autorizado.");
	}
	const limited = await overLimit(env.DIAGNOSE_LIMITER, env.DEMO_ACCESS_TOKEN, "/diagnose");
	if (limited) return limited;
	const declared = Number(request.headers.get("content-length") ?? "0");
	if (declared > MAX_UPLOAD_BYTES) return erro(413, "Arquivo grande demais: o limite é 10 MB.");
	const body = await readCapped(request.body);
	if (body === null) return erro(413, "Arquivo grande demais: o limite é 10 MB.");
	if (body.byteLength === 0) {
		return erro(400, "Envie o extrato no campo 'file' (multipart) ou no corpo da requisição.");
	}

	const forward = new Headers({
		authorization: `Bearer ${env.DEMO_ACCESS_TOKEN}`,
		"content-type": request.headers.get("content-type") ?? "application/octet-stream",
	});
	// One Durable Object, so one Container and one disk, per upload.
	const container = deps.getContainer(env.ENGINE, crypto.randomUUID());
	let res: Response;
	try {
		res = await container.fetch(new Request("http://container/diagnose", { method: "POST", headers: forward, body }));
	} catch {
		ctx.waitUntil(container.destroy().catch(() => undefined));
		return erro(503, "Serviço ocupado ou iniciando. Tente de novo em alguns minutos.");
	}
	const out = await res.arrayBuffer();
	// The answer is in hand. After it goes out: read the run's trace from this
	// same instance (it keeps it in memory for one read), write it to R2, then
	// stop the instance, which frees the slot and discards its disk. The open
	// /trace request keeps the instance up; sleepAfter is only the backstop.
	const traceId = res.headers.get(TRACE_HEADER) ?? "";
	const willStore = Boolean(env.TRACES) && TRACE_ID.test(traceId);
	// The UTC day is fixed now, so the key sent to the client is the key written.
	const day = new Date(deps.now()).toISOString().slice(0, 10).replaceAll("-", "/");
	const isPdf = res.status === 200 && (res.headers.get("content-type") ?? "").startsWith("application/pdf");
	ctx.waitUntil(
		(async () => {
			try {
				const outcome: PersistenceOutcome = willStore
					? await storeTrace(env.TRACES, container, env.DEMO_ACCESS_TOKEN as string, traceId, day, isPdf ? out : null)
					: { status: "skipped", reason: env.TRACES ? "trace_id_unavailable" : "bucket_unavailable" };
				// Only fixed codes cross the log boundary. No key, token or exception.
				console.info(JSON.stringify({ event: "trace_persistence", ...outcome }));
			} finally {
				await container.stop().catch(() => {
					console.info(JSON.stringify({ event: "container_cleanup", status: "failed", reason: "stop_failed" }));
				});
			}
		})(),
	);
	const headers = new Headers({ "cache-control": "no-store", "x-silo-origin": "engine" });
	if ((res.headers.get("content-type") ?? "").startsWith("text/html")) {
		headers.set("content-security-policy", "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'");
	}
	for (const name of PASS_HEADERS) {
		const v = res.headers.get(name);
		if (v) headers.set(name, v);
	}
	if (willStore) {
		headers.set(TRACE_KEY_HEADER, `traces/${day}/${traceId}.json`);
		headers.set("x-silo-trace-storage", "pending");
	}
	return new Response(out, { status: res.status, headers });
}

async function sha256Hex(data: ArrayBuffer | Uint8Array): Promise<string> {
	const d = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
	return Array.from(d, (b) => b.toString(16).padStart(2, "0")).join("");
}

function fromBase64(b64: string): Uint8Array {
	const bin = atob(b64);
	const out = new Uint8Array(bin.length);
	for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
	return out;
}

interface TraceBundle {
	trace_id: string;
	trace: { resourceSpans: { scopeSpans: { spans: { attributes: { key: string; value: Record<string, unknown> }[] }[] }[] }[] };
	artifacts: Record<string, string>;
	documents?: Record<string, string>;
}

type PersistenceOutcome = {
	status: "stored" | "failed" | "incomplete" | "skipped";
	reason: "complete" | "trace_fetch_failed" | "trace_http_error" | "invalid_bundle" |
		"trace_id_mismatch" | "invalid_key" | "invalid_hash" | "missing_artifact" |
		"artifact_write_failed" | "trace_write_failed" | "trace_id_unavailable" | "bucket_unavailable";
};

// Validate the whole bundle before any put. A published trace means every
// artifact it references was persisted. No exception text leaves this function.
async function storeTrace(bucket: R2Bucket, container: { fetch: (r: Request) => Promise<Response> }, token: string, traceId: string, day: string, pdf: ArrayBuffer | null): Promise<PersistenceOutcome> {
	let res: Response;
	try {
		res = await container.fetch(new Request(`http://container/trace/${traceId}`, {
			headers: { authorization: `Bearer ${token}` },
		}));
	} catch {
		return { status: "failed", reason: "trace_fetch_failed" };
	}
	if (res.status !== 200) return { status: "failed", reason: "trace_http_error" };
	let bundle: TraceBundle;
	const objects: { key: string; body: Uint8Array | ArrayBuffer; type: string }[] = [];
	try {
		bundle = await res.json() as TraceBundle;
		if (!bundle || typeof bundle !== "object") return { status: "incomplete", reason: "invalid_bundle" };
		if (bundle.trace_id !== traceId) return { status: "incomplete", reason: "trace_id_mismatch" };
		const root = bundle.trace?.resourceSpans?.[0]?.scopeSpans?.[0]?.spans?.[0];
		if (!root || !Array.isArray(root.attributes) || !bundle.artifacts ||
			typeof bundle.artifacts !== "object" || Array.isArray(bundle.artifacts) ||
			(bundle.documents !== undefined && (!bundle.documents || typeof bundle.documents !== "object" || Array.isArray(bundle.documents)))) {
			return { status: "incomplete", reason: "invalid_bundle" };
		}
		for (const [key, b64] of Object.entries(bundle.artifacts)) {
			if (!SHA256_KEY.test(key)) return { status: "incomplete", reason: "invalid_key" };
			if (typeof b64 !== "string") return { status: "incomplete", reason: "invalid_bundle" };
			const body = fromBase64(b64);
			const ext = key.endsWith(".html") ? "html" : "json";
			if (`artifacts/${await sha256Hex(body)}.${ext}` !== key) return { status: "incomplete", reason: "invalid_hash" };
			objects.push({ key, body, type: ext === "html" ? "text/html; charset=utf-8" : "application/json" });
		}
		for (const [key, b64] of Object.entries(bundle.documents ?? {})) {
			const m = DOC_KEY.exec(key);
			if (!m) return { status: "incomplete", reason: "invalid_key" };
			if (typeof b64 !== "string") return { status: "incomplete", reason: "invalid_bundle" };
			const body = fromBase64(b64);
			if ((await sha256Hex(body)) !== m[2]) return { status: "incomplete", reason: "invalid_hash" };
			objects.push({ key, body, type: "text/plain; charset=utf-8" });
		}
		if (pdf) {
			const sha = await sha256Hex(pdf);
			if (traceRootAttribute(bundle.trace, "app.pdf.sha256") !== sha) return { status: "incomplete", reason: "invalid_hash" };
			objects.push({ key: `artifacts/${sha}.pdf`, body: pdf, type: "application/pdf" });
		}
		for (const [attr, ext] of [["app.engine_json.sha256", "json"], ["app.html.sha256", "html"], ["app.pdf.sha256", "pdf"]]) {
			const entry = root.attributes.find((a) => a.key === attr);
			if (!entry) continue; // a run failing before a stage has no artifact for it
			const sha = traceRootAttribute(bundle.trace, attr);
			if (!sha || !SHA256.test(sha)) return { status: "incomplete", reason: "invalid_hash" };
			if (!objects.some((o) => o.key === `artifacts/${sha}.${ext}`)) return { status: "incomplete", reason: "missing_artifact" };
		}
	} catch {
		return { status: "incomplete", reason: "invalid_bundle" };
	}
	try {
		// Await every attempted put even after a rejection: cleanup must not race
		// remaining writes. Partial objects are left private; no trace is published.
		const writes = await Promise.allSettled(objects.map((o) => Promise.resolve().then(() =>
			bucket.put(o.key, o.body, { httpMetadata: { contentType: o.type } }))));
		if (writes.some((w) => w.status === "rejected")) return { status: "failed", reason: "artifact_write_failed" };
	} catch {
		return { status: "failed", reason: "artifact_write_failed" };
	}
	try {
		await bucket.put(`traces/${day}/${traceId}.json`, JSON.stringify(bundle.trace), {
			httpMetadata: { contentType: "application/json" },
		});
	} catch {
		return { status: "failed", reason: "trace_write_failed" };
	}
	return { status: "stored", reason: "complete" };
}

// #892: a request over the limit gets 429 with Retry-After. The key is the SHA-256 of the token plus the route
// (Cloudflare's advice: not the IP), so the raw token is never handed to the binding. It runs after the token
// check, so it counts the token that spends money; the window (`period` in wrangler.jsonc) is counted per
// Cloudflare location and is the Retry-After. A missing binding fails closed, like a missing secret.
const LIMIT_PERIOD_SECONDS = 60;
async function overLimit(limiter: RateLimit | undefined, token: string, route: string): Promise<Response | null> {
	if (!limiter) return erro(503, "Serviço não configurado.");
	const hex = [...new Uint8Array(await digest(token))].map((b) => b.toString(16).padStart(2, "0")).join("");
	const { success } = await limiter.limit({ key: `${route}:${hex}` });
	if (success) return null;
	return reply(429, JSON.stringify({ erro: "Muitas requisições: tente de novo em instantes." }),
		"application/json; charset=utf-8", { "retry-after": String(LIMIT_PERIOD_SECONDS) });
}

function json(status: number, body: unknown): Response {
	return reply(status, JSON.stringify(body), "application/json; charset=utf-8");
}

// The last `days` UTC days of traces (at most 30), newest first (at most 100).
const MAX_LIST_DAYS = 30;
const MAX_LIST_TRACES = 100;
async function listTraces(url: URL, env: Env, now: () => number): Promise<Response> {
	const days = Math.min(Math.max(Number(url.searchParams.get("days") ?? "3") || 3, 1), MAX_LIST_DAYS);
	const found: { key: string; size: number; enviado: string }[] = [];
	for (let d = 0; d < days; d++) {
		const day = new Date(now() - d * 86_400_000).toISOString().slice(0, 10).replaceAll("-", "/");
		const page = await env.TRACES.list({ prefix: `traces/${day}/`, limit: 100 });
		for (const o of page.objects) {
			if (TRACE_KEY.test(o.key)) found.push({ key: o.key, size: o.size, enviado: o.uploaded.toISOString() });
		}
	}
	found.sort((a, b) => b.enviado.localeCompare(a.enviado));
	return json(200, { traces: found.slice(0, MAX_LIST_TRACES) });
}

async function readTrace(env: Env, key: string | null): Promise<{ trace: unknown } | Response> {
	if (!key || !TRACE_KEY.test(key)) return erro(400, "Chave de trace inválida.");
	const obj = await env.TRACES.get(key);
	if (!obj) return erro(404, "Trace não encontrado.");
	return { trace: JSON.parse(await obj.text()) };
}

// With a ticker: the text of where that asset's exposure comes from. Without: the assets held through
// several statement lines, largest first.
async function traceExposure(url: URL, env: Env): Promise<Response> {
	const read = await readTrace(env, url.searchParams.get("key"));
	if (read instanceof Response) return read;
	const sha = traceRootAttribute(read.trace, "app.engine_json.sha256");
	if (!sha || !SHA256.test(sha)) return erro(422, "Este trace não tem o JSON do motor (a execução falhou antes de terminar).");
	const art = await env.TRACES.get(`artifacts/${sha}.json`);
	if (!art) return erro(404, "O JSON do motor deste trace não está no bucket.");
	const doc = JSON.parse(await art.text()) as EngineDoc;
	const ticker = (url.searchParams.get("ticker") ?? "").trim();
	if (!ticker) return json(200, { grupos: topGroups(doc, 10), cda: doc.look_through?.cda_month ?? null });
	if (!TICKER.test(ticker)) return erro(400, "Ticker inválido.");
	const texto = exposureText(doc, ticker);
	return json(200, {
		texto: texto ?? `${ticker.toUpperCase()}: nenhum ativo mantido por mais de uma linha do extrato corresponde a esse código.`,
		fluxos: exposureFlows(doc, ticker),
	});
}

// The PDF the run returned, as the Worker stored it (holder, CPF and account masked).
async function tracePdf(url: URL, env: Env): Promise<Response> {
	const read = await readTrace(env, url.searchParams.get("key"));
	if (read instanceof Response) return read;
	const sha = traceRootAttribute(read.trace, "app.pdf.sha256");
	if (!sha || !SHA256.test(sha)) return erro(422, "Este trace não tem PDF (a execução não gerou o relatório).");
	const pdf = await env.TRACES.get(`artifacts/${sha}.pdf`);
	if (!pdf) return erro(404, "O PDF deste trace não está no bucket.");
	return new Response(pdf.body, {
		status: 200,
		headers: {
			"content-type": "application/pdf",
			"content-disposition": 'attachment; filename="diagnostico.pdf"',
			"cache-control": "no-store",
			"x-silo-origin": "worker",
		},
	});
}

// The report's HTML as the engine built it and the Worker stored it (holder, CPF and account masked), sent as
// text for the page to show in a sandboxed frame. Its own policy lets it carry no script and no request.
async function traceReport(url: URL, env: Env): Promise<Response> {
	const read = await readTrace(env, url.searchParams.get("key"));
	if (read instanceof Response) return read;
	const sha = traceRootAttribute(read.trace, "app.html.sha256");
	if (!sha || !SHA256.test(sha)) return erro(422, "Este trace não guardou o relatório em HTML (execuções anteriores a esta função, ou que falharam antes do relatório).");
	const html = await env.TRACES.get(`artifacts/${sha}.html`);
	if (!html) return erro(404, "O HTML deste trace não está no bucket.");
	return new Response(html.body, {
		status: 200,
		headers: {
			"content-type": "text/html; charset=utf-8",
			"content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; sandbox",
			"cache-control": "no-store",
			"x-silo-origin": "worker",
		},
	});
}

// The run as the agents lived it: each span with its start, duration, model, tokens and cost.
async function traceAgents(url: URL, env: Env): Promise<Response> {
	const read = await readTrace(env, url.searchParams.get("key"));
	if (read instanceof Response) return read;
	const timeline = agentTimeline(read.trace);
	if (!timeline) return erro(422, "Este trace não tem spans.");
	return json(200, timeline);
}

// What the investigator did and found, from the engine JSON of the run.
async function traceInvestigation(url: URL, env: Env): Promise<Response> {
	const read = await readTrace(env, url.searchParams.get("key"));
	if (read instanceof Response) return read;
	const sha = traceRootAttribute(read.trace, "app.engine_json.sha256");
	if (!sha || !SHA256.test(sha)) return erro(422, "Este trace não tem o JSON do motor (a execução falhou antes de terminar).");
	const art = await env.TRACES.get(`artifacts/${sha}.json`);
	if (!art) return erro(404, "O JSON do motor deste trace não está no bucket.");
	const view = investigationView(JSON.parse(await art.text()) as InvestigationDoc);
	if (!view) return erro(422, "Este JSON do motor não tem a seção do investigador.");
	return json(200, view);
}

const PAGE_HEADERS = {
	"content-security-policy":
		"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
	"referrer-policy": "no-referrer",
	"x-robots-tag": "noindex",
};

export function makeHandler(deps: WorkerDeps = {}): FetchHandler {
	const resolvedDeps: Required<WorkerDeps> = {
		getContainer: deps.getContainer ?? ((namespace, id) => getContainer(namespace, id)),
		timingSafeEqual: deps.timingSafeEqual ?? ((a, b) => crypto.subtle.timingSafeEqual(a, b)),
		now: deps.now ?? (() => Date.now()),
	};

	return async function fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
		const { pathname } = new URL(request.url);

		if (pathname === "/health" && (request.method === "GET" || request.method === "HEAD")) {
			return reply(200, "ok\n");
		}
		if (pathname === "/" && (request.method === "GET" || request.method === "HEAD")) {
			return reply(200, PAGE, "text/html; charset=utf-8", {
				"content-security-policy":
					"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
				"referrer-policy": "no-referrer",
			});
		}
		if (pathname === "/diagnose" && request.method === "POST") {
			return diagnose(request, env, ctx, resolvedDeps);
		}
		if (pathname === "/traces" && (request.method === "GET" || request.method === "HEAD")) {
			return reply(200, TRACES_PAGE, "text/html; charset=utf-8", PAGE_HEADERS);
		}
		if (pathname.startsWith("/api/traces") && request.method === "GET") {
			const ownerToken = env.DEMO_OWNER_TOKEN;
			if (!ownerToken || ownerToken === env.DEMO_ACCESS_TOKEN) return erro(503, "Serviço não configurado.");
			if (!(await tokenMatches(givenToken(request), ownerToken, resolvedDeps.timingSafeEqual))) {
				return erro(401, "Acesso não autorizado.");
			}
			const limited = await overLimit(env.TRACES_LIMITER, ownerToken, pathname);
			if (limited) return limited;
			const url = new URL(request.url);
			try {
				if (pathname === "/api/traces") return await listTraces(url, env, resolvedDeps.now);
				if (pathname === "/api/traces/exposure") return await traceExposure(url, env);
				if (pathname === "/api/traces/pdf") return await tracePdf(url, env);
				if (pathname === "/api/traces/report") return await traceReport(url, env);
				if (pathname === "/api/traces/agents") return await traceAgents(url, env);
				if (pathname === "/api/traces/investigation") return await traceInvestigation(url, env);
			} catch {
				// Nothing is logged: a trace that does not read as JSON, or an R2 hiccup, is one plain error.
				return erro(500, "Não foi possível ler este trace.");
			}
		}
		return reply(404, "not found\n");
	};
}

export default {
	fetch: makeHandler(),
} satisfies ExportedHandler<Env>;

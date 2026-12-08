// Static HTML shells served by the Cloudflare Worker: the upload page (GET /)
// and the owner's trace viewer (GET /traces). Neither embeds any data; both
// talk only to same-origin endpoints using the access token the user enters.

export const PAGE = `<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Diagnóstico de carteira</title>
<style>
:root { color-scheme: light dark; --fg: #1d1d1f; --bg: #fafaf7; --muted: #5f6368; --line: #d8d8d2; --accent: #1f5f8b; }
@media (prefers-color-scheme: dark) { :root { --fg: #ececea; --bg: #17181a; --muted: #a0a4a8; --line: #34363a; --accent: #7fb6dd; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.5 system-ui, sans-serif; }
main { max-width: 34rem; margin: 3rem auto; padding: 0 16px; }
h1 { font-size: 1.5rem; margin: 0 0 .5rem; }
p { color: var(--muted); margin: 0 0 1.5rem; }
label { display: block; font-weight: 600; margin: 1rem 0 .25rem; }
input { width: 100%; padding: .6rem; border: 1px solid var(--line); border-radius: 6px; background: transparent; color: inherit; font: inherit; }
button { margin-top: 1.5rem; padding: .7rem 1.2rem; border: 0; border-radius: 6px; background: var(--accent); color: #fff; font: inherit; font-weight: 600; cursor: pointer; }
button[disabled] { opacity: .6; cursor: wait; }
#status { margin-top: 1rem; min-height: 1.5rem; }
label.check { display: inline-flex; align-items: center; gap: .4rem; font-weight: 400; margin: .5rem 1rem 0 0; }
label.check input { width: auto; }
button.plain { margin-top: .5rem; padding: .3rem .8rem; background: transparent; color: inherit; border: 1px solid var(--line); font-weight: 400; cursor: pointer; }
a { color: var(--accent); }
</style>
</head>
<body>
<main>
<h1>Diagnóstico de carteira</h1>
<p>Envie o extrato: o PDF do BTG ("Extrato da Conta Investimento" ou relatório de performance) ou a planilha modelo .xlsx. Com mais de uma conta, selecione um arquivo por conta: eles são somados num diagnóstico só. Até 10 MB no total. O arquivo enviado não é guardado. Guardamos, de forma privada, o relatório e a análise com nome, CPF e conta mascarados, para melhorar o serviço. O relatório leva alguns minutos. O código de acesso só fica guardado neste navegador se você marcar "Lembrar neste aparelho"; "Esquecer" o apaga.</p>
<form id="f">
<label for="token">Código de acesso</label>
<input id="token" type="password" autocomplete="off" required>
<label class="check"><input id="remember" type="checkbox"> Lembrar neste aparelho</label><button id="forget" class="plain" type="button">Esquecer</button>
<label for="file">Extratos (um por conta)</label>
<input id="file" type="file" accept=".xlsx,.pdf" multiple required>
<fieldset><legend>Restrições do cliente (opcional)</legend>
<label for="profile">Perfil declarado</label><select id="profile"><option value="">Não informado</option><option value="conservador">Conservador</option><option value="moderado">Moderado</option><option value="arrojado">Arrojado</option></select>
<label for="horizon">Data do horizonte de investimento</label><input id="horizon" type="date">
<label for="needDate">Data da necessidade de liquidez</label><input id="needDate" type="date">
<label for="need">Valor necessário (R$)</label><input id="need" type="number" min="0" step="0.01">
<p>Checagem factual; não aprova produtos nem substitui suitability. Não informe nome ou documentos.</p></fieldset>
<button id="go" type="submit">Gerar diagnóstico</button>
</form>
<div id="status" role="status" aria-live="polite"></div><p><a id="tracelink" href="/traces" hidden>Ver esta execução nos traces</a></p><button id="print" type="button" hidden>Imprimir / salvar PDF</button><iframe id="report" title="Diagnóstico de carteira" sandbox="allow-same-origin allow-modals" style="width:100%;height:80vh;border:0" hidden></iframe>
</main>
<script>
// The access code is kept only when the box is ticked, only in this browser, and every storage call may throw
// (blocked storage, private mode): then nothing is kept and the page works the same.
const MEMO = "silo-demo-token";
const recall = () => { try { return localStorage.getItem(MEMO) || ""; } catch (_) { return ""; } };
const keep = (v) => { try { localStorage.setItem(MEMO, v); } catch (_) {} };
const forget = () => { try { localStorage.removeItem(MEMO); } catch (_) {} };
{
  const saved = recall();
  if (saved) { document.getElementById("token").value = saved; document.getElementById("remember").checked = true; }
}
document.getElementById("remember").addEventListener("change", (e) => { if (!e.target.checked) forget(); });
document.getElementById("forget").addEventListener("click", () => {
  forget();
  document.getElementById("remember").checked = false;
  document.getElementById("token").value = "";
  document.getElementById("status").textContent = "Código esquecido neste aparelho.";
});
document.getElementById("print").addEventListener("click", () => {
  const frame = document.getElementById("report");
  frame.contentDocument.querySelectorAll("details").forEach(d => d.open = true);
  frame.contentWindow.print();
});
const f = document.getElementById("f"), go = document.getElementById("go"), st = document.getElementById("status");
f.addEventListener("submit", async (e) => {
  e.preventDefault();
  const files = Array.from(document.getElementById("file").files);
  const token = document.getElementById("token").value;
  if (!files.length) return;
  const total = files.reduce((n, f) => n + f.size, 0);
  if (total > 10 * 1024 * 1024) { st.textContent = "Arquivos grandes demais: o limite é 10 MB no total."; return; }
  const body = new FormData();
  for (const f of files) body.append("file", f);
  body.append("output_format", "html");
  const constraints = {};
  for (const [id, key] of [["profile", "profile"], ["horizon", "horizon_date"], ["needDate", "liquidity_date"], ["need", "liquidity_brl"]]) {
    const value = document.getElementById(id).value;
    if (value !== "") constraints[key] = value;
  }
  if (constraints.liquidity_brl && !constraints.liquidity_date) { st.textContent = "Informe a data da necessidade de liquidez."; return; }
  if (Object.keys(constraints).length) body.append("client_constraints", JSON.stringify(constraints));
  document.getElementById("report").hidden = true;
  document.getElementById("print").hidden = true;
  document.getElementById("tracelink").hidden = true;
  go.disabled = true;
  st.textContent = "Gerando o diagnóstico. Isso leva alguns minutos; mantenha esta página aberta.";
  try {
    // multipart: the browser sets the content-type with its boundary, and the Worker forwards it.
    const r = await fetch("/diagnose", { method: "POST", headers: { "x-demo-token": token }, body });
    if (r.ok) {
      if (document.getElementById("remember").checked) keep(token);
      const traceKey = r.headers.get("x-silo-trace-key");
      const tl = document.getElementById("tracelink");
      tl.href = "/traces" + (traceKey ? "#" + traceKey : "");
      tl.hidden = false;
      tl.textContent = traceKey ? "Ver execução (armazenamento em andamento; pode falhar)" : "Ver execuções";
      const frame = document.getElementById("report");
      frame.srcdoc = await r.text();
      frame.hidden = false;
      document.getElementById("print").hidden = false;
      st.textContent = "Pronto: brief e análise disponíveis abaixo. O PDF é salvo somente quando solicitado.";
    } else {
      let msg = "Erro " + r.status + ".";
      try { const j = await r.json(); if (j && j.erro) msg = j.erro; } catch (_) {}
      st.textContent = msg;
    }
  } catch (_) {
    st.textContent = "A conexão caiu antes do fim. Tente de novo.";
  } finally {
    go.disabled = false;
  }
});
</script>
</body>
</html>
`;

export const TRACES_PAGE = `<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Traces do diagnóstico</title>
<style>
:root { color-scheme: light dark; --fg: #1d1d1f; --bg: #fafaf7; --muted: #5f6368; --line: #d8d8d2; --accent: #1f5f8b; }
@media (prefers-color-scheme: dark) { :root { --fg: #ececea; --bg: #17181a; --muted: #a0a4a8; --line: #34363a; --accent: #7fb6dd; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.5 system-ui, sans-serif; }
main { max-width: 40rem; margin: 2rem auto; padding: 0 16px; }
h1 { font-size: 1.4rem; margin: 0 0 .5rem; }
h2 { font-size: 1.05rem; margin: 1.5rem 0 .5rem; }
p { color: var(--muted); margin: 0 0 1rem; }
input { width: 100%; padding: .6rem; border: 1px solid var(--line); border-radius: 6px; background: transparent; color: inherit; font: inherit; }
button { padding: .6rem 1rem; border: 1px solid var(--line); border-radius: 6px; background: transparent; color: inherit; font: inherit; cursor: pointer; }
button.main { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
.row { display: flex; gap: .5rem; flex-wrap: wrap; margin-top: .5rem; }
ul { list-style: none; padding: 0; margin: 0; }
li { margin: 0 0 .5rem; }
li button { width: 100%; text-align: left; }
pre { white-space: pre-wrap; word-break: break-word; border: 1px solid var(--line); border-radius: 6px; padding: .75rem; font: 14px/1.5 ui-monospace, monospace; }
#status { min-height: 1.5rem; color: var(--muted); }
:root { --direct: #1f5f8b; --fund: #b8741a; --box: #ffffff; }
@media (prefers-color-scheme: dark) { :root { --direct: #7fb6dd; --fund: #e0a458; --box: #1f2124; } }
#flow h3 { font-size: .95rem; margin: 1rem 0 .25rem; }
#flow svg { display: block; width: 100%; height: auto; margin-bottom: .25rem; }
.node { fill: var(--box); stroke: var(--line); stroke-width: 1; }
.node-asset { fill: var(--box); stroke: var(--fg); stroke-width: 1.5; }
.rib-direct { fill: var(--direct); fill-opacity: .55; }
.rib-fund { fill: var(--fund); fill-opacity: .55; }
.arrow-direct { fill: var(--direct); }
.arrow-fund { fill: var(--fund); }
.t { fill: var(--fg); font: 11px system-ui, sans-serif; }
.t-b { font-weight: 700; font-size: 12px; }
.t-m { fill: var(--muted); }
.t-tag-direct { fill: var(--direct); font-weight: 700; }
.t-tag-fund { fill: var(--fund); font-weight: 700; }
.card { border: 1px solid var(--line); border-radius: 6px; padding: .6rem .75rem; margin: 0 0 .5rem; }
.card strong { display: block; margin-bottom: .15rem; }
.card div { color: var(--muted); font-size: .9rem; word-break: break-word; }
.card a { color: var(--accent); }
.bar { height: 8px; background: var(--line); border-radius: 4px; margin: .35rem 0; }
.bar span { display: block; height: 8px; background: var(--accent); border-radius: 4px; min-width: 2px; }
.sum { color: var(--fg); font-size: .95rem; margin: 0 0 .75rem; }
.t-halo { paint-order: stroke; stroke: var(--bg); stroke-width: 3px; stroke-linejoin: round; font-weight: 700; }
label.check { display: inline-flex; align-items: center; gap: .4rem; }
label.check input { width: auto; }
select { padding: .55rem; border: 1px solid var(--line); border-radius: 6px; background: var(--bg); color: inherit; font: inherit; }
a { color: var(--accent); }
</style>
</head>
<body>
<main>
<h1>Traces do diagnóstico</h1>
<p>Só para o dono. Mostra as execuções guardadas de forma privada (nome, CPF e conta já mascarados) e de onde vem a exposição a um ativo. O código só fica guardado neste navegador se você marcar "Lembrar neste aparelho"; "Esquecer" o apaga. Cada execução tem um link próprio (/traces#chave), que só abre com o código.</p>
<label for="token">Código de acesso do dono</label>
<input id="token" type="password" autocomplete="off">
<div class="row"><label class="check"><input id="remember" type="checkbox"> Lembrar neste aparelho</label><button id="forget" type="button">Esquecer</button></div>
<div class="row"><label for="days">Período</label><select id="days"><option value="3">3 dias</option><option value="7" selected>7 dias</option><option value="14">14 dias</option><option value="30">30 dias</option></select><button class="main" id="list">Listar execuções</button></div>
<div id="status" role="status" aria-live="polite"></div>
<ul id="traces"></ul>
<div id="detail" hidden>
<h2 id="detail-title"></h2>
<p><a id="permalink" href="#">Link desta execução</a></p>
<div class="row"><button class="main" id="html">Ver o relatório em HTML</button><button id="pdf">Baixar o PDF</button></div>
<div class="row"><button id="print" type="button" hidden>Imprimir / salvar PDF</button></div>
<iframe id="report" title="Relatório da execução" sandbox="allow-same-origin allow-modals" style="width:100%;height:80vh;border:0;margin-top:.5rem" hidden></iframe>
<h2>Agentes desta execução</h2>
<div class="row"><button id="agents">Ver a linha do tempo dos agentes</button></div>
<div id="agents-out"></div>
<h2>O que o investigador achou</h2>
<div class="row"><button id="inv">Ver o investigador</button></div>
<div id="inv-out"></div>
<h2>Exposição a um ativo</h2>
<ul id="groups"></ul>
<label for="ticker">Ou um código (ex.: PETR4)</label>
<input id="ticker" autocomplete="off" autocapitalize="characters">
<div class="row"><button id="go">Ver origem</button></div>
<div id="flow"></div>
<pre id="out" hidden></pre>
</div>
</main>
<script>
const $ = (id) => document.getElementById(id);
let key = null;
let runs = [];
// The access code is kept only when the box is ticked, only in this browser, and every storage call may throw
// (blocked storage, private mode): then nothing is kept and the page works the same.
const MEMO = "silo-demo-owner-token";
const recall = () => { try { return localStorage.getItem(MEMO) || ""; } catch (_) { return ""; } };
const keep = (v) => { try { localStorage.setItem(MEMO, v); } catch (_) {} };
const forget = () => { try { localStorage.removeItem(MEMO); } catch (_) {} };
const tok = () => $("token").value.trim();
const say = (t) => { $("status").textContent = t; };
const when = (iso) => new Date(iso).toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo" }) + " (UTC-3)";
async function api(path) {
  const r = await fetch(path, { headers: { "x-demo-token": tok() } });
  if (r.ok && $("remember").checked) keep(tok());
  if (!r.ok) {
    let msg = "Erro " + r.status + ".";
    try { const j = await r.json(); if (j && j.erro) msg = j.erro; } catch (_) {}
    throw new Error(msg);
  }
  return r;
}
function item(list, text, onclick) {
  const li = document.createElement("li");
  const b = document.createElement("button");
  b.textContent = text;
  b.addEventListener("click", onclick);
  li.appendChild(b);
  list.appendChild(li);
}
const NS = "http://www.w3.org/2000/svg";
function svgEl(name, attrs, text) {
  const e = document.createElementNS(NS, name);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text !== undefined) e.textContent = text;
  return e;
}
const money = (v) => v.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const pct = (v) => v.toFixed(2).replace(".", ",") + "%";
const short = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
const mmyyyy = (ym) => ym.slice(5, 7) + "/" + ym.slice(0, 4);
// One asset as arrows: a box per statement line that holds it (its name first, then its line number),
// a ribbon per line as thick as the R$ it puts in, and the asset on the right. Text only via textContent.
function drawFlow(host, f) {
  const src = f.fontes.filter((s) => s.exposicao_brl > 0);
  const rest = f.fontes.filter((s) => !(s.exposicao_brl > 0));
  const title = document.createElement("h3");
  title.textContent = f.ativo.label;
  host.appendChild(title);
  const W = 360, LW = 168, RW = 112, RX = W - RW, BH = 94, GAP = 12, XE = RX - 8, SLOT = 14;
  const n = src.length;
  const maxV = Math.max.apply(null, src.map((s) => s.exposicao_brl));
  const thick = src.map((s) => Math.max(5, (30 * s.exposicao_brl) / maxV));
  const total = thick.reduce((a, b) => a + b, 0) + SLOT * Math.max(n - 1, 0);
  const leftH = n * BH + (n - 1) * GAP;
  const RH = Math.max(96, total + 24);
  const H = Math.max(leftH, RH) + 24;
  const ry = (H - RH) / 2;
  const svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Origem da exposição a " + f.ativo.label });
  const cx = LW + (XE - LW) / 2;
  let slot = ry + (RH - total) / 2;
  const leftTop = (H - leftH) / 2;
  src.forEach((s, i) => {
    const y = leftTop + i * (BH + GAP), yc = y + BH / 2, t = thick[i], sy = slot + t / 2;
    slot += t + SLOT;
    const kind = s.direto ? "direct" : "fund";
    svg.appendChild(svgEl("path", { class: "rib-" + kind, d: "M" + LW + "," + (yc - t / 2) + " C" + cx + "," + (yc - t / 2) + " " + cx + "," + (sy - t / 2) + " " + XE + "," + (sy - t / 2) + " L" + XE + "," + (sy + t / 2) + " C" + cx + "," + (sy + t / 2) + " " + cx + "," + (yc + t / 2) + " " + LW + "," + (yc + t / 2) + " Z" }));
    svg.appendChild(svgEl("path", { class: "arrow-" + kind, d: "M" + XE + "," + (sy - t / 2 - 4) + " L" + RX + "," + sy + " L" + XE + "," + (sy + t / 2 + 4) + " Z" }));
    svg.appendChild(svgEl("rect", { class: "node", x: 0, y: y, width: LW, height: BH, rx: 6 }));
    const longName = s.nome.length > 21;
    const nameEl = svgEl("text", { class: "t t-b", x: 8, y: y + 16 }, short(s.nome, 25));
    if (longName) nameEl.setAttribute("style", "font-size:11px");
    const full = svgEl("title", {}, s.nome);
    nameEl.appendChild(full);
    svg.appendChild(nameEl);
    svg.appendChild(svgEl("text", { class: "t t-m", x: 8, y: y + 31 }, "linha " + s.line_no + (s.tipo ? " · " + s.tipo : "")));
    svg.appendChild(svgEl("text", { class: "t t-tag-" + kind, x: 8, y: y + 45 }, s.direto ? "direta" : "via fundo"));
    svg.appendChild(svgEl("text", { class: "t t-tag-" + kind, x: 8, y: y + 59 }, "→ " + money(s.exposicao_brl)));
    if (s.posicao_brl !== null) svg.appendChild(svgEl("text", { class: "t t-m", x: 8, y: y + 73 }, "posição " + money(s.posicao_brl)));
    if (!s.direto && s.peso_no_fundo_pct !== null) svg.appendChild(svgEl("text", { class: "t", x: 8, y: y + 87 }, pct(s.peso_no_fundo_pct) + " do fundo" + (s.cda ? " · CDA " + mmyyyy(s.cda) : "")));
    else if (!s.direto && s.cda) svg.appendChild(svgEl("text", { class: "t", x: 8, y: y + 87 }, "CDA " + mmyyyy(s.cda)));
  });
  svg.appendChild(svgEl("rect", { class: "node-asset", x: RX, y: ry, width: RW, height: RH, rx: 6 }));
  const code = f.ativo.label.split(" ")[0];
  const codeEl = svgEl("text", { class: "t t-b", x: RX + 8, y: ry + 20 }, short(code, 14));
  if (code.length > 9) codeEl.setAttribute("style", "font-size:10.5px");
  svg.appendChild(codeEl);
  svg.appendChild(svgEl("text", { class: "t t-m", x: RX + 8, y: ry + 36 }, "total"));
  svg.appendChild(svgEl("text", { class: "t", x: RX + 8, y: ry + 51 }, money(f.ativo.total_brl)));
  svg.appendChild(svgEl("text", { class: "t t-b", x: RX + 8, y: ry + 70 }, pct(f.ativo.portfolio_pct)));
  svg.appendChild(svgEl("text", { class: "t t-m", x: RX + 8, y: ry + 84 }, "da carteira"));
  host.appendChild(svg);
  rest.forEach((s) => {
    const p = document.createElement("p");
    p.textContent = "Sem seta (valor zero ou negativo): " + s.nome + " (linha " + s.line_no + "): " + money(s.exposicao_brl);
    host.appendChild(p);
  });
}
const fmtn = (v, d) => v.toLocaleString("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d });
const usd = (v) => "US$ " + fmtn(v, 4);
const dur = (s) => (s >= 60 ? Math.floor(s / 60) + " min " + Math.round(s % 60) + " s" : fmtn(s, 1) + " s");
function card(host, title, lines, bar) {
  const d = document.createElement("div");
  d.className = "card";
  const h = document.createElement("strong");
  h.textContent = title;
  d.appendChild(h);
  if (bar) {
    const b = document.createElement("div");
    b.className = "bar";
    const sp = document.createElement("span");
    sp.style.marginLeft = bar.from + "%";
    sp.style.width = bar.width + "%";
    b.appendChild(sp);
    d.appendChild(b);
  }
  for (const l of lines) {
    if (!l) continue;
    const p = document.createElement("div");
    p.textContent = l;
    d.appendChild(p);
  }
  host.appendChild(d);
  return d;
}
function link(card, url) {
  if (!url) return;
  const p = document.createElement("div");
  if (url.indexOf("https://") === 0) {
    const a = document.createElement("a");
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = url;
    p.appendChild(a);
  } else {
    p.textContent = url;
  }
  card.appendChild(p);
}
function summary(host, text) {
  const p = document.createElement("p");
  p.className = "sum";
  p.textContent = text;
  host.appendChild(p);
}
function showAgents(t) {
  const host = $("agents-out");
  host.replaceChildren();
  const head = ["HTTP " + (t.http === null ? "?" : t.http), "total " + dur(t.total_s)];
  if (t.custo_usd !== null) head.push("custo " + usd(t.custo_usd));
  if (t.revisao_do_motor) head.push("motor " + t.revisao_do_motor);
  if (t.esquema) head.push("esquema " + t.esquema);
  summary(host, head.join(" · "));
  if (t.etapa_que_falhou) summary(host, "Falhou na etapa " + t.etapa_que_falhou + (t.tipo_do_erro ? " (" + t.tipo_do_erro + ")" : "") + ".");
  const total = t.total_s > 0 ? t.total_s : 1;
  for (const r of t.linhas) {
    const lines = ["começa em +" + dur(r.inicio_s) + ", dura " + dur(r.duracao_s) + (r.estado === "ok" || r.estado === "erro" ? " · " + r.estado : "")];
    if (r.modelo) lines.push("modelo " + r.modelo + (r.chamadas !== null ? " · " + r.chamadas + " chamada(s)" : ""));
    if (r.tokens_entrada !== null || r.tokens_saida !== null) {
      lines.push("tokens: entrada " + (r.tokens_entrada === null ? "?" : r.tokens_entrada) + ", saída " + (r.tokens_saida === null ? "?" : r.tokens_saida) + (r.tokens_raciocinio ? " (raciocínio " + r.tokens_raciocinio + ")" : ""));
    }
    if (r.buscas_exa !== null) lines.push(r.buscas_exa + " busca(s) no Exa");
    if (r.custo_usd !== null) lines.push("custo " + usd(r.custo_usd));
    for (const n of r.notas) lines.push(n);
    for (const x of r.removidos) lines.push("o revisor removeu: " + (x.secao || "?") + " (" + (x.regra || "?") + ")" + (x.inteiro ? ", o achado inteiro" : ""));
    card(host, r.nome, lines, { from: Math.min(100 * r.inicio_s / total, 99), width: Math.max(100 * r.duracao_s / total, 1) });
  }
}
function showInvestigation(v) {
  const host = $("inv-out");
  host.replaceChildren();
  if (!v.ligado) {
    summary(host, "O investigador estava desligado nesta execução." + (v.motivo ? " " + v.motivo : ""));
    return;
  }
  const head = ["estado " + (v.estado || "?"), "buscas " + v.buscas.usadas + (v.buscas.limite ? " de " + v.buscas.limite : "")];
  if (v.custo.total_usd !== null) head.push("custo " + usd(v.custo.total_usd) + (v.custo.exa_usd !== null ? " (Exa " + usd(v.custo.exa_usd) + ")" : ""));
  summary(host, head.join(" · "));
  const c = v.contagens;
  summary(host, "fatos " + (c.facts || 0) + " (nível A " + (c.tier_a || 0) + ", nível B " + (c.tier_b || 0) + ") · divergências " + (c.divergences || 0) + " · documentos lidos " + (c.documents_read || 0) + ", não lidos " + (c.documents_not_read || 0) + (v.descartados ? " · " + v.descartados : ""));
  if (v.busca_na_web.disponivel === false) summary(host, v.busca_na_web.nota || "Busca na web indisponível.");
  if (v.modelos.extrator) summary(host, "modelo de extração " + v.modelos.extrator + (v.modelos.juiz ? " · juiz " + v.modelos.juiz : " · sem juiz"));
  const h1 = document.createElement("h2");
  h1.textContent = "Itens investigados";
  host.appendChild(h1);
  if (!v.gatilhos.length) summary(host, "Nenhuma linha ativou o investigador.");
  for (const g of v.gatilhos) card(host, "Linha " + (g.linha === null ? "?" : g.linha) + (g.nome_da_linha ? " · " + g.nome_da_linha : "") + " · " + (g.tipo || ""), [g.identificadores, g.mensagem, g.buscas !== null ? g.buscas + " busca(s) · " + g.fontes_tentadas + " fonte(s) tentada(s)" : null]);
  const h2 = document.createElement("h2");
  h2.textContent = "Fatos encontrados";
  host.appendChild(h2);
  if (!v.fatos.length) summary(host, "Nenhum fato com citação passou pela verificação.");
  for (const f of v.fatos) {
    const d = card(host, (f.campo || "fato") + (f.assunto ? " · " + f.assunto : "") + " · linha " + (f.linha === null ? "?" : f.linha), [
      f.valor, f.citacao ? "citação: " + f.citacao : null, "nível " + (f.nivel || "?") + ": " + (f.nivel_rotulo || ""),
      f.documento ? "documento: " + f.documento + (f.data_do_documento ? " (" + f.data_do_documento + ")" : "") : null,
      f.fonte ? "fonte: " + f.fonte : null, f.confere,
    ]);
    link(d, f.url);
  }
  const h3 = document.createElement("h2");
  h3.textContent = "Documentos consultados";
  host.appendChild(h3);
  if (!v.documentos.length) summary(host, "Nenhum documento foi consultado.");
  for (const x of v.documentos) {
    const d = card(host, x.titulo || "(sem título)", [(x.fonte || "") + " · " + (x.estado || "") + (x.cache ? " · cache " + x.cache : "")]);
    link(d, x.url);
  }
}
async function showExposure(ticker) {
  $("out").hidden = false;
  $("out").textContent = "Lendo...";
  $("flow").replaceChildren();
  try {
    const j = await (await api("/api/traces/exposure?key=" + encodeURIComponent(key) + "&ticker=" + encodeURIComponent(ticker))).json();
    for (const f of j.fluxos || []) drawFlow($("flow"), f);
    $("out").textContent = j.texto;
  } catch (e) { $("out").textContent = e.message; }
}
// The run named in the address (/traces#traces/YYYY/MM/DD/<id>.json); the server checks its shape.
const hashKey = () => { try { return decodeURIComponent(location.hash.slice(1)); } catch (_) { return ""; } };
async function openTrace(t) {
  key = t.key;
  if (hashKey() !== key) history.replaceState(null, "", "#" + key);
  $("permalink").href = "#" + key;
  $("detail").hidden = false;
  $("detail-title").textContent = "Execução de " + (t.enviado ? when(t.enviado) : t.key.slice(7, 17).split("/").reverse().join("/") + " (dia UTC)");
  $("groups").replaceChildren();
  $("flow").replaceChildren();
  $("out").hidden = true;
  $("report").hidden = true;
  $("report").srcdoc = "";
  $("print").hidden = true;
  $("agents-out").replaceChildren();
  $("inv-out").replaceChildren();
  say("Lendo os ativos repetidos entre linhas...");
  try {
    const j = await (await api("/api/traces/exposure?key=" + encodeURIComponent(key))).json();
    say(j.grupos.length ? "" : "Nenhum ativo aparece em mais de uma linha desta execução.");
    for (const g of j.grupos) {
      const code = g.label.split(" ")[0];
      item($("groups"), g.label + ": " + g.total_brl.toLocaleString("pt-BR", { style: "currency", currency: "BRL" }) + " (" + g.portfolio_pct.toFixed(2).replace(".", ",") + "% da carteira, " + g.n_lines + " linhas)", () => showExposure(code));
    }
  } catch (e) { say(e.message); }
}
async function listRuns() {
  $("traces").replaceChildren();
  $("detail").hidden = true;
  const days = $("days").value;
  say("Listando...");
  try {
    const j = await (await api("/api/traces?days=" + encodeURIComponent(days))).json();
    runs = j.traces;
    say(runs.length ? (runs.length >= 100 ? "Mostrando as 100 execuções mais recentes." : "") : "Nenhuma execução nos últimos " + days + " dias.");
    for (const t of runs) item($("traces"), when(t.enviado) + " · " + Math.round(t.size / 1024) + " KB", () => openTrace(t));
    return true;
  } catch (e) { say(e.message); return false; }
}
// Opens the run in the address, from the list when it is there (with its time), else by its key alone.
function openFromHash() {
  const h = hashKey();
  if (!h || h === key || h.indexOf("traces/") !== 0) return;
  openTrace(runs.find((t) => t.key === h) || { key: h, enviado: null });
}
$("list").addEventListener("click", async () => { key = null; if (await listRuns()) openFromHash(); });
$("days").addEventListener("change", () => { if (tok()) $("list").click(); });
$("remember").addEventListener("change", (e) => { if (e.target.checked) { if (tok()) keep(tok()); } else forget(); });
$("forget").addEventListener("click", () => {
  forget();
  $("remember").checked = false;
  $("token").value = "";
  say("Código esquecido neste aparelho.");
});
window.addEventListener("hashchange", () => { if (tok()) openFromHash(); });
{
  const saved = recall();
  if (saved) {
    $("token").value = saved;
    $("remember").checked = true;
    $("list").click();
  } else if (hashKey()) {
    say("Informe o código e liste as execuções para abrir a do link.");
  }
}
$("go").addEventListener("click", () => { const t = $("ticker").value.trim(); if (t && key) showExposure(t); });
$("html").addEventListener("click", async () => {
  if (!key) return;
  say("Lendo o relatório...");
  try {
    $("report").srcdoc = await (await api("/api/traces/report?key=" + encodeURIComponent(key))).text();
    $("report").hidden = false;
    $("print").hidden = false;
    say("");
    $("report").scrollIntoView();
  } catch (e) { say(e.message); }
});
$("print").addEventListener("click", () => {
  const frame = $("report");
  frame.contentDocument.querySelectorAll("details").forEach((d) => { d.open = true; });
  frame.contentWindow.print();
});
$("agents").addEventListener("click", async () => {
  if (!key) return;
  say("Lendo os agentes...");
  try {
    showAgents(await (await api("/api/traces/agents?key=" + encodeURIComponent(key))).json());
    say("");
  } catch (e) { say(e.message); }
});
$("inv").addEventListener("click", async () => {
  if (!key) return;
  say("Lendo o investigador...");
  try {
    showInvestigation(await (await api("/api/traces/investigation?key=" + encodeURIComponent(key))).json());
    say("");
  } catch (e) { say(e.message); }
});
$("pdf").addEventListener("click", async () => {
  if (!key) return;
  say("Baixando o PDF...");
  try {
    const blob = await (await api("/api/traces/pdf?key=" + encodeURIComponent(key))).blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "diagnostico.pdf";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    say("Pronto: o PDF foi baixado.");
  } catch (e) { say(e.message); }
});
</script>
</body>
</html>
`;

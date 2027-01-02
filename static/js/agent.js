// AdHub AI: botão flutuante + painel de conversa, presente em todas as telas internas.
// Envia os filtros ativos da tela; renderiza respostas em blocos (títulos, listas, negrito)
// sem innerHTML. O estado (aberto, conversa atual) sobrevive à troca de página na aba.
import { api } from "./api.js";
import { clear, el } from "./dom.js";
import { dateTime } from "./format.js";
import { icon, toast } from "./ui.js";

const FILTER_KEYS = ["start", "end", "platform", "campaign_type", "country", "industry"];
const STATE_KEY = "adhub:agent";
const MAX_LEN = 1000;

let status = null;
let sessionId = null;
let busy = false;
let conversation = 0;                                 // muda ao abrir outra conversa: resposta atrasada não entra nela
let view = "chat"; // chat | history

const load = () => { try { return JSON.parse(sessionStorage.getItem(STATE_KEY) || "{}"); } catch { return {}; } };
const save = (patch) => { try { sessionStorage.setItem(STATE_KEY, JSON.stringify({ ...load(), ...patch })); } catch { /* ignora */ } };

function activeFilters() {
  let params = new URLSearchParams(location.search);
  if (!FILTER_KEYS.some((k) => params.get(k))) {
    try { params = new URLSearchParams(sessionStorage.getItem("adhub:filters") || ""); } catch { /* ignora */ }
  }
  const out = {};
  for (const k of FILTER_KEYS) if (params.get(k)) out[k] = params.get(k);
  return out;
}

function filtersText(f) {
  const parts = [];
  if (f.start || f.end) parts.push(`${(f.start || "início").split("-").reverse().join("/")} a ${(f.end || "fim").split("-").reverse().join("/")}`);
  for (const k of ["platform", "campaign_type", "country", "industry"]) if (f[k]) parts.push(f[k]);
  return parts.length ? parts.join(" · ") : "Todos os dados da conta";
}

// ---------------------------------------------------------------- Markdown seguro
function inline(text) {
  const nodes = [];
  text.split(/(\*\*[^*]+\*\*)/g).forEach((part) => {
    if (!part) return;
    nodes.push(part.startsWith("**") && part.endsWith("**") ? el("strong", { text: part.slice(2, -2) }) : document.createTextNode(part));
  });
  return nodes;
}

export function renderMarkdown(md) {
  const root = el("div", { class: "md" });
  let list = null;
  let para = [];
  const flushPara = () => { if (para.length) { root.append(el("p", {}, inline(para.join(" ")))); para = []; } };
  const flushList = () => { list = null; };
  for (const raw of md.split("\n")) {
    const line = raw.trimEnd();
    const h = line.match(/^#{1,4}\s+(.*)/);
    const ul = line.match(/^\s*[-•*]\s+(.*)/);
    const ol = line.match(/^\s*\d+[.)]\s+(.*)/);
    if (!line.trim()) { flushPara(); flushList(); continue; }
    if (h) { flushPara(); flushList(); root.append(el("h4", {}, inline(h[1]))); continue; }
    if (ul || ol) {
      flushPara();
      const tag = ul ? "ul" : "ol";
      if (!list || list.tagName.toLowerCase() !== tag) { list = el(tag); root.append(list); }
      list.append(el("li", {}, inline((ul || ol)[1])));
      continue;
    }
    flushList();
    para.push(line.trim());
  }
  flushPara();
  return root;
}

// ---------------------------------------------------------------- Interface
const fab = el("button", { class: "agent-fab", type: "button", "aria-label": "Abrir AdHub AI", "aria-expanded": "false", "aria-controls": "agent-panel" },
  el("span", { class: "agent-fab-icon" }, icon("sparkles")), el("span", { class: "agent-fab-text", text: "AdHub AI" }));
const statusLine = el("span", { class: "agent-status", text: "Conectando…" });
const scopeLine = el("p", { class: "agent-scope" });
const body = el("div", { class: "agent-body", role: "log", "aria-live": "polite" });
const input = el("textarea", { class: "agent-input", rows: "1", maxlength: String(MAX_LEN), placeholder: "Pergunte sobre suas campanhas…", "aria-label": "Mensagem para o AdHub AI" });
const sendBtn = el("button", { class: "agent-send", type: "submit", "aria-label": "Enviar" }, icon("send"));
const counter = el("span", { class: "agent-counter", hidden: true });
const form = el("form", { class: "agent-form" }, input, el("div", { class: "agent-form-row" }, counter, sendBtn));
const historyBtn = el("button", { class: "icon-btn agent-hbtn", type: "button", title: "Conversas anteriores", "aria-label": "Conversas anteriores" }, icon("history"));
const newBtn = el("button", { class: "icon-btn agent-hbtn", type: "button", title: "Nova conversa", "aria-label": "Nova conversa" }, icon("square-pen"));
const closeBtn = el("button", { class: "icon-btn agent-hbtn", type: "button", title: "Fechar", "aria-label": "Fechar AdHub AI" }, icon("x"));
const panel = el("aside", { class: "agent-panel", id: "agent-panel", role: "dialog", "aria-label": "AdHub AI", hidden: true },
  el("header", { class: "agent-head" },
    el("span", { class: "ai-badge agent-badge" }, icon("sparkles")),
    el("div", { class: "agent-title" }, el("h2", { text: "AdHub AI" }), statusLine),
    el("div", { class: "agent-actions" }, historyBtn, newBtn, closeBtn)),
  scopeLine, body, form);
document.body.append(fab, panel);

function updateScope() {
  clear(scopeLine).append(icon("sliders-horizontal", "icon-sm"), el("span", { text: `Considerando: ${filtersText(activeFilters())}` }));
}

// No celular o painel cobre a tela toda: a página atrás dele sai da ordem do Tab.
const fullScreen = window.matchMedia("(max-width: 760px)");
const lockPage = () => { document.getElementById("shell").inert = fullScreen.matches && !panel.hidden; };
fullScreen.addEventListener("change", lockPage);

function setOpen(open) {
  panel.hidden = !open;
  lockPage();
  fab.hidden = open;
  fab.setAttribute("aria-expanded", String(open));
  document.body.classList.toggle("agent-open", open);
  save({ open });
  if (open) { updateScope(); setTimeout(() => { autosize(); input.focus(); }, 50); } else fab.focus();
}

function welcome() {
  const sugg = status?.suggestions || [];
  return el("div", { class: "agent-welcome" },
    el("span", { class: "ai-badge" }, icon("sparkles")),
    el("h3", { text: "Como posso ajudar?" }),
    el("p", { text: "Respondo com base nos seus dados, nos filtros ativos e nos modelos do AdHub." }),
    status?.llm_enabled && status.provider !== "ollama"
      ? el("p", { class: "dim small", text: "A pergunta e um resumo dos seus números vão para este provedor de IA. O arquivo importado não vai." }) : null,
    el("div", { class: "agent-suggestions" }, sugg.map((s) => el("button", { class: "chip-btn", type: "button", onclick: () => send(s) }, s))));
}

function messageNode(m) {
  if (m.role === "user") return el("div", { class: "msg msg-user" }, el("div", { class: "bubble", text: m.content }));
  const meta = [];
  meta.push(el("span", { class: `badge ${m.provider === "regras" ? "badge-muted" : "badge-purple"}` },
    icon(m.provider === "regras" ? "bot" : "sparkles"), m.provider === "regras" ? "Modo de regras" : "IA generativa"));
  const v = m.verification?.status;
  if (v === "verified") meta.push(el("span", { class: "badge badge-success", title: "Todos os números citados existem nos seus dados. Confira a qual campanha cada um se refere." }, icon("shield-check"), "Números conferidos"));
  // No modo de regras ninguém confere a resposta depois: o texto já é montado com os números do contexto.
  if (v === "rules") meta.push(el("span", { class: "badge badge-success", title: "Resposta montada por regras, sem IA generativa" }, icon("circle-check"), "Calculado direto dos seus dados"));
  if (v === "unverified") meta.push(el("span", { class: "badge badge-warning" }, icon("shield-alert"), "Revise os números"));
  return el("div", { class: "msg msg-ai" },
    el("span", { class: "msg-avatar" }, icon("sparkles", "icon-sm")),
    el("div", { class: "msg-card" }, renderMarkdown(m.content),
      m.notice ? el("p", { class: "msg-notice" }, icon("triangle-alert", "icon-sm"), m.notice) : null,
      el("div", { class: "msg-meta" }, meta)));
}

function typing() {
  return el("div", { class: "msg msg-ai typing", "aria-label": "AdHub AI está analisando" },
    el("span", { class: "msg-avatar" }, icon("sparkles", "icon-sm")),
    el("div", { class: "msg-card" }, el("span", { class: "dots" }, el("i"), el("i"), el("i")), el("span", { class: "dim", text: "Analisando seus dados…" })));
}

const scrollDown = () => { body.scrollTop = body.scrollHeight; };

function renderChat(messages = []) {
  view = "chat";
  historyBtn.setAttribute("aria-pressed", "false");
  clear(body);
  if (!messages.length) body.append(welcome());
  messages.forEach((m) => body.append(messageNode(m)));
  form.hidden = false;
  scrollDown();
}

async function renderHistory() {
  view = "history";
  historyBtn.setAttribute("aria-pressed", "true");
  form.hidden = true;
  clear(body).append(el("p", { class: "dim agent-pad", text: "Carregando conversas…" }));
  let items = [];
  try { items = (await api("/api/agent/sessions")).sessions; } catch (err) { toast(err.message, "error"); }
  clear(body).append(el("div", { class: "agent-pad history-head" }, el("h3", { text: "Conversas anteriores" }),
    el("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => openSession(null) }, icon("square-pen", "icon-sm"), "Nova")));
  if (!items.length) { body.append(el("p", { class: "dim agent-pad", text: "Nenhuma conversa ainda." })); return; }
  body.append(el("ul", { class: "history-list" }, items.map((s) => el("li", {},
    el("button", { class: "history-item", type: "button", onclick: () => openSession(s.id) },
      icon("message-square-text", "icon-sm"), el("span", {}, el("strong", { text: s.title }), el("small", { text: dateTime(s.updated_at) }))),
    el("button", { class: "icon-btn history-del", type: "button", "aria-label": `Apagar conversa ${s.title}`,
      onclick: async () => {
        try {
          await api(`/api/agent/sessions/${s.id}`, { method: "DELETE" });
          if (s.id === sessionId) { sessionId = null; save({ sessionId: null }); }
          renderHistory();
        } catch (err) { toast(err.message, "error"); }
      } }, icon("trash-2", "icon-sm"))))));
}

async function openSession(id) {
  conversation += 1;
  busy = false; sendBtn.disabled = false;
  sessionId = id;
  save({ sessionId: id });
  if (!id) { renderChat([]); input.focus(); return; }
  try { renderChat((await api(`/api/agent/sessions/${id}`)).messages); }
  catch { sessionId = null; save({ sessionId: null }); renderChat([]); }
}

async function send(text) {
  const message = (text ?? input.value).trim();
  if (!message || busy) return;
  if (view !== "chat") renderChat([]);
  const mine = conversation;
  busy = true;
  sendBtn.disabled = true;
  input.value = ""; autosize();
  body.querySelector(".agent-welcome")?.remove();
  body.append(messageNode({ role: "user", content: message }));
  const t = typing();
  body.append(t); scrollDown();
  updateScope();
  try {
    const r = await api("/api/agent/chat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, session_id: sessionId, filters: activeFilters() }) });
    if (mine !== conversation) return;             // abriu outra conversa enquanto esta respondia
    sessionId = r.session_id; save({ sessionId });
    t.replaceWith(messageNode(r.message));
  } catch (err) {
    if (mine !== conversation) return;
    t.replaceWith(el("div", { class: "msg msg-ai" }, el("span", { class: "msg-avatar" }, icon("circle-x", "icon-sm")),
      el("div", { class: "msg-card msg-error" }, el("p", { text: err.status === 429 ? "Muitas perguntas seguidas. Aguarde um instante." : `Não consegui responder: ${err.message}` }))));
    input.value = message; autosize();
  } finally {
    if (mine === conversation) { busy = false; sendBtn.disabled = false; scrollDown(); input.focus(); }
  }
}

function autosize() {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
  const left = MAX_LEN - input.value.length;
  counter.hidden = left > 150;
  counter.textContent = `${left} caracteres`;
}

// ---------------------------------------------------------------- Eventos
fab.addEventListener("click", () => setOpen(true));
closeBtn.addEventListener("click", () => setOpen(false));
newBtn.addEventListener("click", () => openSession(null));
historyBtn.addEventListener("click", () => (view === "history" ? openSession(sessionId) : renderHistory()));
form.addEventListener("submit", (e) => { e.preventDefault(); send(); });
input.addEventListener("input", autosize);
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !panel.hidden) setOpen(false); });
window.addEventListener("filters:changed", updateScope);
// Outras telas podem abrir o agente com uma pergunta (ex.: "Perguntar sobre esta recomendação").
window.addEventListener("agent:ask", (e) => { setOpen(true); send(e.detail?.question); });

(async () => {
  try {
    status = await api("/api/agent/status");
    statusLine.textContent = status.llm_enabled ? status.label : "Modo de regras";
    statusLine.title = status.llm_enabled ? status.label : "IA generativa não configurada. Defina LLM_PROVIDER no .env para ativá-la.";
  } catch { statusLine.textContent = "Indisponível no momento"; }
  const st = load();
  sessionId = st.sessionId || null;
  if (sessionId) await openSession(sessionId); else renderChat([]);
  if (st.open) setOpen(true);
})();

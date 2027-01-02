// Comportamentos globais: sidebar (recolher/abrir), notificações e mensagens flash.
import { api } from "./api.js";
import { clear, el } from "./dom.js";
import { fieldError, icon, toast } from "./ui.js";

const shell = document.getElementById("shell");
const sidebar = document.getElementById("sidebar");
const KEY = "adhub:sidebar-collapsed";

// Recolher/expandir no desktop (preferência guardada por navegador).
const collapseBtn = document.getElementById("collapse-btn");
const setCollapsed = (v) => {
  shell.classList.toggle("is-collapsed", v);
  collapseBtn?.setAttribute("aria-expanded", String(!v));
  const use = collapseBtn?.querySelector("use");
  if (use) use.setAttribute("href", use.getAttribute("href").replace(/#i-.*/, v ? "#i-panel-left-open" : "#i-panel-left-close"));
  const label = collapseBtn?.querySelector(".nav-text");
  if (label) label.textContent = v ? "Expandir menu" : "Recolher menu";
  if (collapseBtn) collapseBtn.title = v ? "Expandir menu" : "Recolher menu";
};
try { setCollapsed(localStorage.getItem(KEY) === "1"); } catch { /* sem armazenamento */ }
collapseBtn?.addEventListener("click", () => {
  const v = !shell.classList.contains("is-collapsed");
  setCollapsed(v);
  try { localStorage.setItem(KEY, v ? "1" : "0"); } catch { /* ignora */ }
});

// Menu em gaveta (até 1100 px). Aberto, recebe o foco e o resto da página fica inerte; ao fechar, o foco volta ao botão.
const menuBtn = document.getElementById("menu-btn");
const scrim = document.getElementById("scrim");
const setOpen = (open) => {
  if (open === sidebar.classList.contains("is-open")) return;
  sidebar.classList.toggle("is-open", open);
  document.body.classList.toggle("menu-open", open);
  document.querySelector(".main").inert = open;
  scrim.hidden = !open;
  menuBtn.setAttribute("aria-expanded", String(open));
  (open ? document.getElementById("menu-close") : menuBtn).focus();
};
menuBtn?.addEventListener("click", () => setOpen(true));
document.getElementById("menu-close")?.addEventListener("click", () => setOpen(false));
scrim?.addEventListener("click", () => setOpen(false));
window.matchMedia("(min-width: 1101px)").addEventListener("change", (e) => { if (e.matches) setOpen(false); });

// Com a página rolada, o botão do AdHub AI encolhe para o ícone e cobre menos dados e botões.
const shrinkFab = () => document.querySelector(".agent-fab")?.classList.toggle("is-compact", window.scrollY > 40);
window.addEventListener("scroll", shrinkFab, { passive: true });

/** Quem sai com Tab da lista aberta (ou do botão dela) não a deixa por cima da página. */
function closeOnLeave(list, button, close) {
  for (const node of [list, button]) node?.addEventListener("focusout", ({ relatedTarget: to }) => {
    if (to && !list.hidden && !list.contains(to) && !button.contains(to)) close();
  });
}

// Notificações: anomalias negativas detectadas nos dados do workspace (sem filtros).
const notifBtn = document.getElementById("notif-btn");
const pop = document.getElementById("notif-pop");
const count = document.getElementById("notif-count");
let alerts = null;

let openTotal = 0;
async function loadAlerts() {
  // Alertas persistidos do workspace (problemas e riscos abertos), do motor de alertas.
  try {
    const r = await api("/api/alerts?status=open&kind=problem,risk&per_page=5");
    alerts = r.alerts; openTotal = r.total;
  } catch { alerts = []; openTotal = 0; }
  count.textContent = openTotal > 9 ? "9+" : String(openTotal);
  count.hidden = !openTotal;
  notifBtn.setAttribute("aria-label", openTotal ? `Alertas: ${count.textContent} ${openTotal === 1 ? "aberto" : "abertos"}` : "Alertas: nenhum aberto");
  if (!pop.hidden) renderPop();
}

function renderPop() {
  clear(pop);
  pop.append(el("div", { class: "popover-head" }, el("h2", { text: "Alertas" }),
    el("span", { class: "badge badge-muted", text: alerts === null ? "…" : `${openTotal}` })));
  if (alerts === null) { pop.append(el("p", { class: "popover-empty", text: "Carregando…" })); return; }
  if (!alerts.length) {
    pop.append(el("p", { class: "popover-empty", text: "Nenhum problema ou risco aberto." }));
  }
  for (const a of alerts) {
    const tone = a.priority === "critical" || a.priority === "high" ? "tone-error" : "tone-warning";
    pop.append(el("a", { class: "popover-item", href: "/alertas" },
      el("span", { class: `list-icon ${tone}` }, icon(a.kind === "risk" ? "trending-down" : "triangle-alert")),
      el("span", {}, el("p", { text: a.title }), el("small", { text: `${a.kind === "risk" ? "Risco" : "Problema"} · prioridade ${a.priority_label.toLowerCase()}` }))));
  }
  pop.append(el("a", { class: "popover-item", href: "/alertas" }, el("span"), el("small", { text: openTotal > alerts.length ? `Ver os ${openTotal} problemas e riscos` : "Abrir a página de alertas" })));
}

notifBtn?.addEventListener("click", (e) => {
  e.stopPropagation();
  const open = pop.hidden;
  pop.hidden = !open;
  notifBtn.setAttribute("aria-expanded", String(open));
  if (open) renderPop();
});
const closePop = () => { pop.hidden = true; notifBtn.setAttribute("aria-expanded", "false"); };
document.addEventListener("click", (e) => { if (!pop.hidden && !pop.contains(e.target)) closePop(); });
closeOnLeave(pop, notifBtn, closePop);
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  setOpen(false);
  if (!pop.hidden) { closePop(); notifBtn.focus(); }
});
if (notifBtn) { loadAlerts(); window.addEventListener("alerts:changed", loadAlerts); }   // metas e alertas mudam o sino

// A página recarregou porque o workspace era outro (ver api.js).
try {
  const changed = sessionStorage.getItem("adhub:ws-changed");
  sessionStorage.removeItem("adhub:ws-changed");
  if (changed) {
    toast(`Agora você está em "${document.body.dataset.workspaceName}": o workspace mudou em outra aba ou seu acesso ao anterior acabou.${
      changed === "write" ? " O que você enviou não foi salvo." : ""}`, "error");
  }
} catch { /* ignora */ }

// Seletor de workspace: a troca é validada no servidor; depois recarrega a página inteira.
const wsBtn = document.getElementById("ws-btn");
const wsMenu = document.getElementById("ws-menu");
if (wsBtn && wsMenu) {
  const setMenu = (open) => { wsMenu.hidden = !open; wsBtn.setAttribute("aria-expanded", String(open)); };
  wsBtn.addEventListener("click", (e) => { e.stopPropagation(); setMenu(wsMenu.hidden); });
  document.addEventListener("click", (e) => { if (!wsMenu.hidden && !wsMenu.contains(e.target)) setMenu(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !wsMenu.hidden) { setMenu(false); wsBtn.focus(); } });
  closeOnLeave(wsMenu, wsBtn, () => setMenu(false));
  wsMenu.querySelectorAll("[data-ws]").forEach((item) => item.addEventListener("click", async () => {
    if (item.classList.contains("is-current")) { setMenu(false); return; }
    try {
      await api(`/api/workspaces/${item.dataset.ws}/switch`, { method: "POST" });
      // Filtros e conversa aberta pertencem ao workspace anterior: limpa antes de trocar.
      try { sessionStorage.removeItem("adhub:filters"); sessionStorage.removeItem("adhub:agent"); } catch { /* ignora */ }
      window.location.href = location.pathname;
    } catch (err) { toast(err.message, "error"); }
  }));
}

// Mensagens flash do servidor viram toasts.
// "error:campo" mostra o erro junto do campo com esse id.
document.querySelectorAll("#flashes li").forEach((li) => {
  const [kind, field] = li.dataset.kind.split(":");
  const input = field && document.getElementById(field);
  if (input) fieldError(input, li.textContent);
  else toast(li.textContent, kind === "error" ? "error" : "success");
});


// ---------------------------------------------------------------- tema claro/escuro
document.getElementById("theme-btn")?.addEventListener("click", async () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  document.documentElement.removeAttribute("data-theme-server");
  try { localStorage.setItem("adhub:theme", next); } catch { /* sem persistência local */ }
  window.dispatchEvent(new CustomEvent("theme:changed", { detail: next }));
  try {   // salva na conta: vale em outros aparelhos e depois de sair e entrar
    await api("/api/me/theme", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ theme: next }) });
  } catch { /* fica salvo neste navegador mesmo se a conta não responder */ }
});

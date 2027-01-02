// Teclado e leitor de tela, igual em todas as telas: pular o menu, devolver o foco depois que a tela se
// redesenha e avisar quando os dados mudam.
import { announce } from "./ui.js";

const main = document.getElementById("conteudo");
const page = document.getElementById("page");             // Configurações não tem

// Por script, e não pela âncora: a tela de Alertas guarda a aba aberta no endereço (#history).
document.querySelector(".skip-link")?.addEventListener("click", (e) => { e.preventDefault(); main.focus(); });

// ---------------------------------------------------------------- foco
// Filtro, aba e ordenação apagam e recriam os controles, e o foco cairia no começo da página.
// Guarda qual controle estava em uso e devolve o foco ao equivalente assim que ele reaparece.
const AREAS = [page, document.getElementById("header-filters"), document.getElementById("more-filters")].filter(Boolean);
const nameOf = (n) => (n.getAttribute("aria-label") || n.textContent).replace(/[\d.,↑↓]+/g, "").trim();   // contagens e seta mudam
const alike = (area, selector, name) => [...area.querySelectorAll(selector)].filter((n) => nameOf(n) === name);
let used = null;

document.addEventListener("focusin", ({ target }) => {
  const area = AREAS.find((a) => a.contains(target));
  if (!area) { used = null; return; }
  const role = target.getAttribute("role");
  const selector = role ? `${target.tagName}[role="${role}"]` : target.tagName;
  const name = nameOf(target);
  used = { target, area, id: target.id, selector, name, nth: alike(area, selector, name).indexOf(target) };
});
// Saiu por vontade da pessoa (o controle continua na página): não há o que devolver.
document.addEventListener("focusout", ({ target }) => queueMicrotask(() => {
  if (used?.target === target && target.isConnected && !target.disabled) used = null;
}));

function restoreFocus() {
  if (!used || document.activeElement !== document.body) return;
  const list = used.id ? [] : alike(used.area, used.selector, used.name);
  const node = used.id ? document.getElementById(used.id) : list[Math.min(used.nth, list.length - 1)];
  node?.focus({ preventScroll: true });
}
AREAS.forEach((a) => new MutationObserver(restoreFocus).observe(a, { childList: true, subtree: true }));

// ---------------------------------------------------------------- tabela que rola para o lado
// Sem foco, quem usa só o teclado não alcança as colunas escondidas.
const widths = new ResizeObserver((entries) => entries.forEach(({ target }) => {
  const box = target.parentElement;
  if (!box) return;
  if (box.scrollWidth <= box.clientWidth) { box.removeAttribute("tabindex"); box.removeAttribute("role"); box.removeAttribute("aria-label"); return; }
  box.tabIndex = 0;
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", `Tabela: ${box.closest(".card")?.querySelector("h2, h3")?.textContent || "role para o lado"}`);
}));
const watchTables = () => main.querySelectorAll(".table-scroll > table").forEach((t) => widths.observe(t));
new MutationObserver(watchTables).observe(main, { childList: true, subtree: true });

// ---------------------------------------------------------------- aviso de dados atualizados
if (page) {
  let filtered = false, timer;
  const busy = () => page.matches(".is-loading") || !!page.querySelector(".is-loading, .skeleton");
  const settle = () => {
    page.setAttribute("aria-busy", String(busy()));
    clearTimeout(timer);
    if (filtered) timer = setTimeout(() => {
      if (busy()) return;
      filtered = false;
      const empty = page.querySelector(".empty h2"), scope = page.querySelector(".scope-line");
      // O erro já é lido sozinho (role="alert").
      announce(page.querySelector(".alert-error") ? "" : empty ? empty.textContent : `Dados atualizados. ${scope ? scope.textContent : ""}`);
    }, 300);
  };
  new MutationObserver(settle).observe(page, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
  window.addEventListener("filters:changed", () => { filtered = true; announce("Atualizando os dados…"); settle(); });
}

// Componentes de interface compartilhados: ícones, toasts, modal de confirmação, skeletons.
import { el } from "./dom.js";

const SPRITE = document.body?.dataset.icons || "/static/assets/icons.svg";
const SVG_NS = "http://www.w3.org/2000/svg";

export function icon(name, cls = "") {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", `icon ${cls}`.trim());
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", `${SPRITE}#i-${name}`);
  svg.append(use);
  return svg;
}

const TOAST_ICONS = { success: "circle-check", error: "circle-x", info: "info", warning: "triangle-alert" };
export function toast(message, kind = "success", ms = 4500) {
  const host = document.getElementById("toasts");
  if (!host) return;
  const node = el("div", { class: `toast toast-${kind}`, role: kind === "error" ? "alert" : "status" },
    icon(TOAST_ICONS[kind] || "info"), el("span", { text: message }));
  host.append(node);
  const leave = () => { node.classList.add("is-leaving"); setTimeout(() => node.remove(), 220); };
  // Erro fica até a pessoa fechar; os outros avisos somem sozinhos.
  if (kind === "error") node.append(el("button", { class: "toast-close", type: "button", "aria-label": "Fechar aviso", onclick: leave }, icon("x")));
  else setTimeout(leave, ms);
}

/** Frase curta para o leitor de tela; nada aparece na tela. */
export function announce(text) {
  const line = document.getElementById("status-line");
  if (line) line.textContent = text;
}

/** Modal de confirmação. Resolve true/false. O <dialog> do navegador prende o foco e deixa o resto da página inerte. */
export function confirmDialog({ title, text, confirmLabel = "Confirmar", danger = false }) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const close = (value) => { dialog.remove(); previous?.focus?.(); resolve(value); };
    const cancel = el("button", { class: "btn btn-secondary", type: "button", onclick: () => close(false) }, "Cancelar");
    const ok = el("button", { class: `btn ${danger ? "btn-danger" : "btn-primary"}`, type: "button", onclick: () => close(true) }, confirmLabel);
    const outside = (e) => { const r = dialog.getBoundingClientRect(); return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom; };
    const dialog = el("dialog", { class: "modal", "aria-labelledby": "modal-title", "aria-describedby": "modal-text",
      oncancel: (e) => { e.preventDefault(); close(false); }, onclick: (e) => { if (e.target === dialog && outside(e)) close(false); } },
      el("h2", { id: "modal-title", text: title }), el("p", { id: "modal-text", text }), el("div", { class: "modal-actions" }, cancel, ok));
    document.body.append(dialog);
    dialog.showModal();
    (danger ? cancel : ok).focus();                // um Enter a mais não pode apagar nada
  });
}

/** Marca o campo com erro: mensagem fixa embaixo dele, ligada ao campo, e foco nele. Some quando a pessoa corrige. */
export function fieldError(input, message) {
  const id = `${input.id}-error`;
  document.getElementById(id)?.remove();
  input.closest(".field").append(el("p", { class: "field-error", id, role: "alert", text: message }));
  input.setAttribute("aria-invalid", "true");
  input.setAttribute("aria-describedby", id);
  input.focus();
  input.addEventListener("input", () => { document.getElementById(id)?.remove(); input.removeAttribute("aria-invalid"); input.removeAttribute("aria-describedby"); }, { once: true });
}

export function alertBox(kind, title, text, iconName) {
  const icons = { info: "info", warning: "triangle-alert", error: "circle-x", demo: "database" };
  return el("div", { class: `alert alert-${kind}`, role: kind === "error" ? "alert" : null },
    icon(iconName || icons[kind] || "info"), el("div", {}, el("strong", { text: title }), text ? " " + text : null));
}

/** Erro ao carregar uma tela ou um bloco dela: diz o que houve e oferece nova tentativa. */
export function errorBox(title, err, retry) {
  const box = alertBox("error", title, err.message);
  box.lastElementChild.append(el("button", { class: "btn btn-secondary btn-sm alert-retry", type: "button", onclick: (e) => {
    document.getElementById("conteudo")?.focus({ preventScroll: true });   // o botão some com a tela nova; o foco fica no conteúdo
    e.currentTarget.disabled = true;
    retry();
  } },
    icon("refresh-cw", "icon-sm"), "Tentar de novo"));
  return box;
}

/** Aviso único de base de demonstração, igual em todas as telas. */
export function demoBanner() {
  return alertBox("demo", "Dados de demonstração.", "Conjunto sintético de exemplo; os números não representam uma conta real.");
}

export function emptyState({ iconName = "database", title, text, actions = [] }) {
  return el("section", { class: "card empty" },
    el("div", { class: "empty-icon" }, icon(iconName, "icon-lg")),
    el("h2", { text: title }), el("p", { text }),
    actions.length ? el("div", { class: "empty-actions" }, actions) : null);
}

/** O workspace ainda não tem nenhum dado: leva à importação quem pode importar. */
export function noData({ iconName, title = "Ainda não há dados para mostrar", text, more = [] }) {
  return emptyState({ iconName, title, text, actions: document.body.dataset.canImport === "true"
    ? [el("a", { class: "btn btn-primary", href: "/importacao" }, icon("upload", "icon-sm"), "Importar dados"), ...more]
    : [el("p", { class: "muted", text: "Peça a um administrador ou analista para importar os dados." })] });
}

/** A conta tem dados, mas os filtros não devolvem nada. */
export function noResults(onReset) {
  return emptyState({ iconName: "search", title: "Nenhum dado para estes filtros", text: "Amplie o período ou remova algum filtro.",
    actions: [el("button", { class: "btn btn-secondary", type: "button", onclick: onReset }, "Limpar filtros")] });
}

export function skeleton(...classes) {
  return classes.map((c) => el("div", { class: `skeleton ${c}`, "aria-hidden": "true" }));
}

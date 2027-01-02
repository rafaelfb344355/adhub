// Filtros globais: período e plataforma no header, demais em "Mais filtros";
// estado na URL (e na sessão da aba), evento "filters:changed".
// Os presets de período são ancorados na última data dos dados (não em "hoje"),
// porque arquivos importados costumam ser históricos.
import { setPlatformColors } from "./charts.js";
import { api } from "./api.js";
import { clear, el } from "./dom.js";
import { date as fmtDate } from "./format.js";
import { icon } from "./ui.js";

const DIMENSIONS = [
  ["platform", "Plataforma", "Todas as plataformas"],
  ["campaign_type", "Tipo de campanha", "Todos os tipos"],
  ["country", "País", "Todos os países"],
  ["industry", "Setor", "Todos os setores"],
];
const STORAGE_KEY = "adhub:filters";
const FILTER_KEYS = ["p", "start", "end", ...DIMENSIONS.map((d) => d[0])];
const PRESETS = [
  ["all", "Todo o período"],
  ["30d", "Últimos 30 dias"],
  ["90d", "Últimos 90 dias"],
  ["6m", "Últimos 6 meses"],
  ["12m", "Últimos 12 meses"],
  ["custom", "Personalizado"],
];

// Em tela estreita o seletor tem cerca de 90 px de texto: rótulos curtos, sem cortar palavra.
const narrow = window.matchMedia("(max-width: 900px)");
const short = (label) => (narrow.matches ? label.replace("Últimos ", "").replace("Todo o período", "Período todo").replace("Todas as plataformas", "Plataformas").replace("Personalizado", "Por datas") : label);

const iso = (d) => d.toISOString().slice(0, 10);
function presetRange(key, maxDate) {
  const end = new Date(maxDate + "T00:00:00Z");
  const start = new Date(end);
  if (key === "30d") start.setUTCDate(start.getUTCDate() - 29);
  else if (key === "90d") start.setUTCDate(start.getUTCDate() - 89);
  // Vai ao dia seguinte antes de voltar os meses: 31/12 menos 6 meses daria 31/06, que não existe.
  else if (key === "6m") { start.setUTCDate(start.getUTCDate() + 1); start.setUTCMonth(start.getUTCMonth() - 6); }
  else if (key === "12m") { start.setUTCDate(start.getUTCDate() + 1); start.setUTCFullYear(start.getUTCFullYear() - 1); }
  else return { start: null, end: null };
  return { start: iso(start), end: iso(end) };
}

export class GlobalFilters {
  constructor(root = document.getElementById("header-filters"), more = document.getElementById("more-filters")) {
    this.root = root;
    this.more = more;
    this.moreOpen = false;
    this.params = new URLSearchParams(location.search);
    this.options = null;
    // Filtros globais acompanham a navegação entre páginas na mesma aba.
    if (this.hasActive()) this.syncUrl();          // o filtro que veio no link passa a valer nas outras telas
    else {
      try {
        const saved = sessionStorage.getItem(STORAGE_KEY);
        if (saved) {
          for (const [k, v] of new URLSearchParams(saved)) if (!this.params.has(k)) this.params.set(k, v);
          this.syncUrl();
        }
      } catch { /* armazenamento indisponível: segue só com a URL */ }
    }
  }

  syncUrl() {
    const keep = new URLSearchParams();
    for (const k of FILTER_KEYS) { const v = this.params.get(k); if (v) keep.set(k, v); }
    try { sessionStorage.setItem(STORAGE_KEY, keep.toString()); } catch { /* ignora */ }
    // Reescreve só as chaves de filtro; parâmetros da página (agrupamento, A/B) ficam.
    const url = new URLSearchParams(location.search);
    for (const k of FILTER_KEYS) url.delete(k);
    for (const [k, v] of keep) url.set(k, v);
    const qs = url.toString();
    history.replaceState(null, "", location.pathname + (qs ? "?" + qs : ""));
  }

  async init() {
    this.options = await api("/api/filters/options");
    setPlatformColors(this.options.platform_colors);
    this.moreOpen = this.params.get("p") === "custom" && !narrow.matches;   // no celular não reabre sozinho em cada tela
    this.render();
    return this;
  }

  /** Query string só com os filtros que o backend entende. */
  query() {
    const q = new URLSearchParams();
    for (const k of FILTER_KEYS.filter((k) => k !== "p")) {
      const v = this.params.get(k);
      if (v) q.set(k, v);
    }
    return q.toString();
  }

  hasActive() { return this.query() !== ""; }

  /** O workspace tem algum dado importado, mesmo que os filtros atuais não devolvam nada. */
  hasData() { return !!this.options?.max_date; }

  /** keepFields: não refaz os campos, para não tirar o foco de quem está digitando uma data. */
  set(changes, { keepFields = false } = {}) {
    for (const [k, v] of Object.entries(changes)) {
      if (v) this.params.set(k, v); else this.params.delete(k);
    }
    this.syncUrl();
    if (!keepFields) this.render();
    window.dispatchEvent(new CustomEvent("filters:changed", { detail: { query: this.query() } }));
  }

  reset() {
    for (const k of FILTER_KEYS) this.params.delete(k);
    this.set({});
    document.getElementById("f-more")?.focus();      // "Limpar filtros" some da tela: o foco vai para o botão que fica
  }

  render() {
    const o = this.options;
    clear(this.root);
    clear(this.more);
    if (!o || !o.max_date) { this.more.hidden = true; return; }

    const preset = this.params.get("p") || (this.params.get("start") || this.params.get("end") ? "custom" : "all");
    const period = el("select", { class: "select select-sm", id: "f-period", "aria-label": "Período",
      onchange: (e) => {
        const key = e.target.value;
        if (key === "custom") {
          this.moreOpen = true;
          this.set({ p: "custom", start: this.params.get("start") || o.min_date, end: this.params.get("end") || o.max_date });
        } else {
          const r = presetRange(key, o.max_date);
          this.set({ p: key === "all" ? null : key, start: r.start, end: r.end });
        }
      } }, PRESETS.map(([k, label]) => el("option", { value: k, selected: k === preset }, short(label))));

    const [pKey, , pAll] = DIMENSIONS[0];
    const platform = el("select", { class: "select select-sm", id: `f-${pKey}`, "aria-label": "Plataforma",
      onchange: (e) => this.set({ [pKey]: e.target.value }) },
      el("option", { value: "" }, short(pAll)),
      (o[pKey] || []).map((v) => el("option", { value: v, selected: v === (this.params.get(pKey) || "") }, v)));

    const extraActive = DIMENSIONS.slice(1).filter(([k]) => this.params.get(k)).length;
    const moreBtn = el("button", { class: `btn btn-secondary btn-sm filter-btn ${extraActive ? "has-active" : ""}`, type: "button", id: "f-more",
      "aria-label": extraActive ? `Filtros, ${extraActive} ${extraActive === 1 ? "ativo" : "ativos"}` : "Filtros",
      "aria-expanded": String(this.moreOpen), "aria-controls": "more-filters",
      onclick: () => { this.moreOpen = !this.moreOpen; this.render(); if (this.moreOpen) this.more.scrollIntoView({ block: "nearest" }); } },
      icon("sliders-horizontal", "icon-sm"), el("span", { class: "filter-label", text: "Filtros" }),
      extraActive ? el("span", { class: "filter-count", text: String(extraActive) }) : null);
    this.root.append(period, platform, moreBtn);

    // Painel "mais filtros"
    this.more.hidden = !this.moreOpen;
    this.more.closest(".header").classList.toggle("has-panel", this.moreOpen);
    const fields = [];
    if (preset === "custom") {
      for (const [key, label] of [["start", "De"], ["end", "Até"]]) {
        fields.push(el("div", { class: "field" }, el("label", { for: `f-${key}`, text: label }),
          el("input", { type: "date", id: `f-${key}`, value: this.params.get(key) || "", min: o.min_date, max: o.max_date,
            onchange: (e) => this.set({ [key]: e.target.value }, { keepFields: true }) })));
      }
    }
    for (const [key, label, all] of DIMENSIONS.slice(1)) {
      const current = this.params.get(key) || "";
      fields.push(el("div", { class: "field" }, el("label", { for: `f-${key}`, text: label }),
        el("select", { id: `f-${key}`, onchange: (e) => this.set({ [key]: e.target.value }) },
          el("option", { value: "" }, all),
          (o[key] || []).map((v) => el("option", { value: v, selected: v === current }, v)))));
    }
    const meta = el("div", { class: "meta" },
      icon("calendar", "icon-sm"), el("span", { text: `Dados de ${fmtDate(o.min_date)} a ${fmtDate(o.max_date)}` }),
      this.hasActive() ? el("button", { class: "btn btn-link", type: "button", onclick: () => this.reset() }, "Limpar filtros") : null);
    this.more.append(...fields, meta);
  }
}

// Parâmetros próprios de cada página (fora dos filtros globais), também na URL.
export function pageParam(key, fallback = "") {
  return new URLSearchParams(location.search).get(key) ?? fallback;
}

export function setPageParams(changes) {
  const url = new URLSearchParams(location.search);
  for (const [k, v] of Object.entries(changes)) { if (v) url.set(k, v); else url.delete(k); }
  const qs = url.toString();
  history.replaceState(null, "", location.pathname + (qs ? "?" + qs : ""));
}

import { api } from "../api.js";
import { chartCard, COMPARE, dataTable, lineChart, platformColor } from "../charts.js";
import { clear, el } from "../dom.js";
import { GlobalFilters, pageParam, setPageParams } from "../filters.js";
import { KPI_DEFS, num, roas } from "../format.js";
import { alertBox, demoBanner, emptyState, icon, noResults } from "../ui.js";

const root = document.getElementById("page");
const DIMS = { platform: "Plataforma", campaign_type: "Tipo de campanha", country: "País", industry: "Setor", campaign: "Campanha" };
const ROW_LABELS = { ad_spend: "Investimento", revenue: "Receita", roas: "ROAS", cpa: "CPA", ctr: "CTR", cpc: "CPC",
  conversions: "Conversões", impressions: "Impressões", clicks: "Cliques" };

let filters;
let seq = 0;
let state = { dim: pageParam("dim", "platform"), a: pageParam("a"), b: pageParam("b") };
if (!DIMS[state.dim]) state.dim = "platform";
let entities = [];

const fmtMetric = (m, v, cur) => (m === "impressions" || m === "clicks" ? num(v) : KPI_DEFS[m].fmt(v, cur));
const colors = (dim, a, b) => (dim === "platform" ? { a: platformColor(a), b: platformColor(b) } : COMPARE);
const persist = () => setPageParams({ dim: state.dim === "platform" ? "" : state.dim, a: state.a, b: state.b });

function picker(side, label) {
  const id = `pick-${side}`;
  const values = entities.map((e) => e.value);
  if (state.dim === "campaign") {
    const listId = `${id}-list`;
    const input = el("input", { id, list: listId, value: state[side], placeholder: "Digite para buscar uma campanha", autocomplete: "off",
      onchange: (e) => {
        if (values.includes(e.target.value)) { e.target.removeAttribute("aria-invalid"); state[side] = e.target.value; persist(); loadCompare(); }
        else e.target.setAttribute("aria-invalid", "true");
      } });
    return el("div", { class: "field field-grow" }, el("label", { for: id, text: label }), input,
      el("datalist", { id: listId }, values.map((v) => el("option", { value: v }))));
  }
  return el("div", { class: "field" }, el("label", { for: id, text: label }),
    el("select", { id, onchange: (e) => { state[side] = e.target.value; persist(); loadCompare(); } },
      values.map((v) => el("option", { value: v, selected: v === state[side] }, v))));
}

function toolbar() {
  return el("div", { class: "toolbar" },
    el("div", { class: "field" }, el("label", { for: "dim", text: "Comparar por" }),
      el("select", { id: "dim", onchange: (e) => { state = { dim: e.target.value, a: "", b: "" }; persist(); loadEntities(); } },
        Object.entries(DIMS).map(([k, v]) => el("option", { value: k, selected: k === state.dim }, v)))),
    picker("a", "Elemento A"),
    el("button", { class: "btn btn-secondary", type: "button", "aria-label": "Trocar A e B", disabled: entities.length < 2,
      onclick: () => { state = { ...state, a: state.b, b: state.a }; persist(); render(); loadCompare(); } }, icon("arrow-left-right", "icon-sm"), "Trocar"),
    picker("b", "Elemento B"));
}

const result = el("div", { class: "page" });

function vsHeader(data, c) {
  const side = (s) => {
    const sw = el("span", { class: "swatch" }); sw.style.backgroundColor = c[s];
    const st = data.strengths[s];
    return el("div", { class: `vs-side vs-${s}` }, el("span", { class: "vs-tag" }, sw, `Elemento ${s.toUpperCase()}`),
      el("h2", { class: "vs-name", text: data[s].name }),
      el("p", { class: "vs-strength" }, st.length ? [el("strong", { text: "Mais eficiente em: " }), st.join(", ")]
        : "Sem vantagem de eficiência acima de 5%."));
  };
  return el("section", { class: "card vs" }, side("a"), el("div", { class: "vs-mid", "aria-hidden": "true", text: "vs." }), side("b"));
}

function metricCard(r, c, cur) {
  const max = Math.max(r.a || 0, r.b || 0);
  const row = (s) => {
    const bar = el("div", { class: "pair-bar" });
    bar.style.width = max ? `${((r[s] || 0) / max) * 100}%` : "0"; bar.style.backgroundColor = c[s];
    return el("div", { class: "pair-row" }, el("span", { class: "pair-tag", text: s.toUpperCase() }), el("div", { class: "pair-track" }, bar),
      el("span", { class: "pair-value" }, r.better === s ? icon("circle-check") : null, fmtMetric(r.metric, r[s], cur)));
  };
  let badge;
  if (r.diff_pct == null) badge = el("span", { class: "badge badge-muted", text: "—" });
  else {
    const txt = `${r.diff_pct > 0 ? "+" : ""}${num(r.diff_pct, 1)}%`;
    const tone = r.better == null ? "muted" : r.better === "a" ? "success" : "error";
    badge = el("span", { class: `badge badge-${tone}`, title: "A em relação a B" },
      Math.abs(r.diff_pct) < 0.05 ? icon("minus") : icon(r.diff_pct > 0 ? "trending-up" : "trending-down"), txt);
  }
  const hint = r.higher_is_better === false ? "menor é melhor" : r.higher_is_better == null ? "volume" : "maior é melhor";
  return el("article", { class: "card metric-card" },
    el("div", { class: "metric-card-head" }, el("h3", {}, ROW_LABELS[r.metric], el("small", { text: hint })), badge),
    el("div", { class: "pair" }, row("a"), row("b")),
    r.better ? el("p", { class: `delta-note ${r.better === "a" ? "text-success" : "text-error"}`, text: r.better === "a" ? "A é melhor" : "B é melhor" })
      : r.higher_is_better != null && r.diff_pct != null ? el("p", { class: "delta-note", text: "Equivalentes (menos de 5% de diferença)" }) : null);
}

function roasChart(data, c) {
  const r = data.roas_monthly;
  const card = chartCard({ title: "Evolução mensal do ROAS", subtitle: "Meses sem dados ficam em branco",
    legend: [{ label: `A: ${data.a.name}`, color: c.a }, { label: `B: ${data.b.name}`, color: c.b }] });
  lineChart(card.chartHost, { labels: r.labels, ariaLabel: "ROAS mensal de A e B",
    series: [{ label: data.a.name, color: c.a, values: r.a }, { label: data.b.name, color: c.b, values: r.b }], yFormat: roas, tooltipFormat: roas });
  dataTable(card.tableHost, [{ label: "Mês", value: (x) => x.label }, { label: "A", numeric: true, value: (x) => roas(x.a) },
    { label: "B", numeric: true, value: (x) => roas(x.b) }], r.labels.map((label, i) => ({ label, a: r.a[i], b: r.b[i] })));
  return card.card;
}

function volumeLine(data) {
  if (!data.volume.length) return null;
  const parts = data.volume.map((v) => {
    const mine = data[v.larger].metrics[v.metric];
    const other = data[v.larger === "a" ? "b" : "a"].metrics[v.metric];
    return `${data[v.larger].name} tem ${other ? num((mine / other - 1) * 100, 0) + "% mais" : "mais"} ${v.label}`;
  });
  return el("p", { class: "scope-line", text: `Volume: ${parts.join("; ")}. Volume maior não significa desempenho melhor.` });
}

function renderResult(data) {
  clear(result);
  const c = colors(data.meta.dimension, data.a.name, data.b.name);
  const m = data.meta;
  const cur = m.currency;
  if (m.is_demo) result.append(demoBanner());
  if (m.ignored_filters.length) result.append(alertBox("info", "Filtro não aplicado:", `${m.ignored_filters.join(", ")}, porque é a própria dimensão comparada.`));
  if (m.dimension === "campaign") result.append(alertBox("info", "Como as campanhas são definidas:", `${m.campaign_rule} Na comparação de campanhas vale só o filtro de período.`));
  for (const n of m.notes) result.append(alertBox("warning", "Atenção:", n));
  const eff = data.rows.filter((r) => r.higher_is_better != null);
  const vol = data.rows.filter((r) => r.higher_is_better == null);
  result.append(vsHeader(data, c), volumeLine(data) || "",
    el("div", { class: "section-title" }, el("div", {}, el("h2", { text: "Eficiência" }), el("p", { text: "Diferença de A em relação a B. Verde: A melhor; vermelho: B melhor." }))),
    el("div", { class: "metric-cards metric-cards-4" }, eff.map((r) => metricCard(r, c, cur))),
    el("div", { class: "section-title" }, el("div", {}, el("h2", { text: "Volume" }), el("p", { text: "Crescem com o investimento; não indicam desempenho." }))),
    el("div", { class: "metric-cards" }, vol.map((r) => metricCard(r, c, cur))),
    roasChart(data, c));
}

function render() { clear(root).append(toolbar(), result); }

async function loadCompare() {
  const my = ++seq;
  if (!state.a || !state.b) { clear(result); return; }
  if (state.a === state.b) { clear(result).append(alertBox("warning", "Escolha dois elementos diferentes.", "A e B estão iguais.")); return; }
  result.classList.add("is-loading");
  try {
    const q = new URLSearchParams(filters.query());
    q.set("dimension", state.dim); q.set("a", state.a); q.set("b", state.b);
    const data = await api("/api/analytics/compare?" + q);
    if (my === seq) renderResult(data);
  } catch (err) {
    if (my === seq) clear(result).append(alertBox(err.status === 404 ? "warning" : "error",
      err.status === 404 ? "Sem dados para comparar:" : "Não foi possível comparar.", err.message));
  } finally { if (my === seq) result.classList.remove("is-loading"); }
}

async function loadEntities() {
  root.classList.add("is-loading");
  try {
    const q = new URLSearchParams(filters.query());
    q.set("dimension", state.dim);
    entities = (await api("/api/analytics/entities?" + q)).values;
  } catch (err) { clear(root).append(alertBox("error", "Não foi possível carregar as opções.", err.message)); return; }
  finally { root.classList.remove("is-loading"); }
  const values = entities.map((e) => e.value);
  if (!values.length && filters.hasActive()) { clear(root).append(toolbar(), noResults(() => filters.reset())); return; }
  if (values.length < 2) {
    clear(root).append(toolbar(), emptyState({ iconName: "git-compare-arrows",
      title: values.length ? "Só há um elemento para comparar" : "Nada para comparar ainda",
      text: values.length ? "Escolha outra dimensão ou amplie os filtros." : "Importe seus dados para comparar plataformas, campanhas, países ou setores.",
      actions: values.length ? [] : [el("a", { class: "btn btn-primary", href: "/importacao" }, "Importar dados")] }));
    return;
  }
  if (!values.includes(state.a)) state.a = values[0];
  if (!values.includes(state.b) || state.b === state.a) state.b = values.find((v) => v !== state.a);
  persist(); render(); loadCompare();
}

(async () => {
  try { filters = await new GlobalFilters().init(); }
  catch (err) { clear(root).append(alertBox("error", "Não foi possível carregar os filtros.", err.message)); return; }
  window.addEventListener("filters:changed", loadEntities);
  loadEntities();
})();

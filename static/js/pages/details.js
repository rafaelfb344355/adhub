import { api } from "../api.js";
import { CATEGORICAL, barChart, chartCard, clusterColors, dataTable, entityColor, lineChart, METRIC_COLORS, scatterChart, viewToggle } from "../charts.js";
import { downloadCsv } from "../csv.js";
import { clear, el } from "../dom.js";
import { GlobalFilters, pageParam, setPageParams } from "../filters.js";
import { count, date as fmtDate, KPI_DEFS, money, moneyCompact, num, pct, roas } from "../format.js";
import { alertBox, demoBanner, emptyState, icon, noResults, skeleton } from "../ui.js";

const root = document.getElementById("page");
const DIMS = { platform: "Plataforma", campaign_type: "Tipo de campanha", country: "País", industry: "Setor", campaign: "Campanha" };
const PAGE_SIZE = 25;
const MAX_BARS = 15;
const DECIMALS = { ad_spend: 2, revenue: 2, cpa: 2, cpc: 2, roas: 4, ctr: 4, spend_share: 4, conversions: 0 };
const round = (v, d) => (v == null ? null : Math.round(v * 10 ** d) / 10 ** d);
const CLASS_STYLE = {
  Escalar: { tone: "success", icon: "trending-up" }, Manter: { tone: "info", icon: "circle-check" },
  Otimizar: { tone: "warning", icon: "sliders-horizontal" }, Pausar: { tone: "error", icon: "circle-x" },
};

let filters;
let seq = 0;
let firstLoad = true;
let state = { g1: pageParam("g", "platform"), g2: pageParam("g2", ""), sort: "ad_spend", dir: -1, shown: PAGE_SIZE, query: "",
  segTab: "classes", entity: "campaign", highlight: null, classTab: "Escalar", classShown: 10 };
if (!DIMS[state.g1]) state.g1 = "platform";
if (!DIMS[state.g2] || state.g2 === state.g1) state.g2 = "";

// --------------------------------------------------------------------------- //
// Agrupamento
// --------------------------------------------------------------------------- //
function toolbar() {
  const s1 = el("select", { id: "g1", onchange: (e) => update({ g1: e.target.value, g2: state.g2 === e.target.value ? "" : state.g2 }) },
    Object.entries(DIMS).map(([k, v]) => el("option", { value: k, selected: k === state.g1 }, v)));
  const s2 = el("select", { id: "g2", onchange: (e) => update({ g2: e.target.value }) }, el("option", { value: "" }, "Nenhum"),
    Object.entries(DIMS).filter(([k]) => k !== state.g1).map(([k, v]) => el("option", { value: k, selected: k === state.g2 }, v)));
  return el("div", { class: "toolbar" },
    el("div", { class: "field" }, el("label", { for: "g1", text: "Agrupar por" }), s1),
    el("div", { class: "field" }, el("label", { for: "g2", text: "E depois por" }), s2),
    el("a", { class: "btn btn-secondary", href: "#segmentacao" }, icon("layers", "icon-sm"), "Segmentação inteligente"));
}

function update(changes) {
  state = { ...state, ...changes, shown: PAGE_SIZE, query: "" };
  setPageParams({ g: state.g1 === "platform" ? "" : state.g1, g2: state.g2 });
  load();
}

const segLabel = (row, dims) => dims.map((d) => row[d.key]).join(" · ");
// "n/d" = o segmento não informa a métrica de base (ex.: cliques numa plataforma de áudio); nunca vira zero.
const nd = (r, deps, text) => (r.unavailable && deps.some((d) => r.unavailable.includes(d)) ? "n/d" : text);
const metricColumns = (cur) => [
  { key: "ad_spend", label: "Investimento", fmt: (r) => money(r.ad_spend, cur) },
  { key: "spend_share", label: "% do invest.", fmt: (r) => pct(r.spend_share, 1) },
  { key: "revenue", label: "Receita", fmt: (r) => nd(r, ["revenue"], money(r.revenue, cur)) },
  { key: "roas", label: "ROAS", fmt: (r) => nd(r, ["revenue"], roas(r.roas)) },
  { key: "acos", label: "ACoS", fmt: (r) => nd(r, ["revenue"], pct(r.acos, 1)) },
  { key: "cpa", label: "CPA", fmt: (r) => nd(r, ["conversions"], money(r.cpa, cur, 2)) },
  { key: "ctr", label: "CTR", fmt: (r) => nd(r, ["clicks", "impressions"], pct(r.ctr)) },
  { key: "cpc", label: "CPC", fmt: (r) => nd(r, ["clicks"], money(r.cpc, cur, 2)) },
  { key: "conversions", label: "Conversões", fmt: (r) => nd(r, ["conversions"], num(r.conversions)) },
];

function summaryStrip(t, cur) {
  const items = [["ad_spend", "wallet"], ["revenue", "banknote"], ["roas", "gauge"], ["cpa", "target"], ["ctr", "mouse-pointer-click"]];
  return el("section", { class: "kpis", "aria-label": "Indicadores do recorte" }, items.map(([k, ic]) => {
    const i = el("span", { class: "kpi-icon" }, icon(ic, "icon-sm")); i.style.color = METRIC_COLORS[k];
    const v = KPI_DEFS[k].fmt(t[k], cur);
    return el("div", { class: "card kpi" }, el("div", { class: "kpi-top" }, i, KPI_DEFS[k].label),
      el("p", { class: "kpi-value", text: (k === "ad_spend" || k === "revenue") && t[k] >= 1e6 ? moneyCompact(t[k], cur) : v }));
  }));
}

function roasBars(data) {
  const dims = data.group_by;
  const cur = data.meta.currency;
  const single = dims.length === 1 && dims[0].key !== "campaign";
  const allValues = single ? (filters.options[dims[0].key] || []) : [];
  const top = [...data.rows].sort((a, b) => (b.ad_spend || 0) - (a.ad_spend || 0)).slice(0, MAX_BARS)
    .filter((r) => r.roas != null).sort((a, b) => b.roas - a.roas);
  const many = data.row_count > MAX_BARS;
  const card = chartCard({ title: `ROAS por ${dims.map((d) => d.label.toLowerCase()).join(" e ")}`,
    subtitle: many ? `Os ${MAX_BARS} maiores em investimento, de ${num(data.row_count)}. A linha marca o ROAS do recorte.` : "A linha marca o ROAS do recorte inteiro.",
    height: Math.max(220, top.length * 34 + 80) });
  barChart(card.chartHost, { ariaLabel: "ROAS por segmento", labels: top.map((r) => segLabel(r, dims)), values: top.map((r) => r.roas),
    colors: top.map((r) => (single ? entityColor(dims[0].key, r[dims[0].key], allValues) : METRIC_COLORS.roas)),
    format: roas, labelWidth: single ? 22 : 26, reference: { value: data.totals.roas, label: `Recorte: ${roas(data.totals.roas)}` } });
  dataTable(card.tableHost, [{ label: "Segmento", value: (r) => segLabel(r, dims) },
    { label: "Investimento", numeric: true, value: (r) => money(r.ad_spend, cur) }, { label: "ROAS", numeric: true, value: (r) => roas(r.roas) }], top);
  return card.card;
}

function trendChart(data) {
  const t = data.trend;
  const allValues = t.dimension === "campaign" ? [] : (filters.options[t.dimension] || []);
  const colors = t.series.map((s, i) => (t.dimension === "campaign" ? CATEGORICAL[i % CATEGORICAL.length] : entityColor(t.dimension, s.name, allValues)));
  const card = chartCard({ title: "ROAS mensal dos maiores segmentos",
    subtitle: t.omitted ? `${t.series.length} maiores em investimento; ${t.omitted === 1 ? "1 outro fica" : `${num(t.omitted)} outros ficam`} fora do gráfico.` : "Todos os segmentos do recorte.",
    legend: t.series.map((s, i) => ({ label: s.name, color: colors[i] })) });
  lineChart(card.chartHost, { labels: t.labels, ariaLabel: "ROAS mensal por segmento",
    series: t.series.map((s, i) => ({ label: s.name, color: colors[i], values: s.values })), yFormat: roas, tooltipFormat: roas });
  dataTable(card.tableHost, [{ label: "Mês", value: (r) => r.label }, ...t.series.map((s, i) => ({ label: s.name, numeric: true, value: (r) => roas(r.values[i]) }))],
    t.labels.map((label, m) => ({ label, values: t.series.map((s) => s.values[m]) })));
  return card.card;
}

function evolution(monthly, cur) {
  const specs = [["roas", "ROAS", roas, roas], ["cpa", `CPA (${cur})`, (v) => money(v, cur), (v) => money(v, cur, 2)], ["ctr", "CTR", (v) => pct(v, 1), (v) => pct(v)]];
  const { card, chartHost: wrap, tableHost } = chartCard({ title: "Evolução dos indicadores", subtitle: "Um gráfico por métrica, cada um na sua escala", extraClass: "span-all" });
  wrap.className = "multiples";
  for (const [k, title, yf, tf] of specs) {
    const host = el("div", { class: "chart-host chart-small" });
    const key = el("span", { class: "key-line" }); key.style.backgroundColor = METRIC_COLORS[k];
    wrap.append(el("div", { class: "multiple" }, el("h3", {}, key, title), host));
    queueMicrotask(() => lineChart(host, { labels: monthly.map((m) => m.label), ariaLabel: `${title} por mês`,
      series: [{ label: title, color: METRIC_COLORS[k], values: monthly.map((m) => m[k]) }], yFormat: yf, tooltipFormat: tf }));
  }
  dataTable(tableHost, [{ label: "Mês", value: (m) => m.label },
    ...specs.map(([k, title, , tf]) => ({ label: title, numeric: true, value: (m) => tf(m[k]) }))], monthly);
  return card;
}

function ranking(rk, cur) {
  const list = (title, side, items, tone) => el("section", { class: "card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: title }), el("p", { class: "card-sub", text: `Só campanhas ${side} da média do recorte` }))),
    !items.length ? el("p", { class: "card-pad muted", text: `Nenhuma campanha com investimento relevante ficou ${side} da média.` }) : el("ol", { class: "rank-list" }, items.map((c) => el("li", {},
      el("span", { class: "rank-name", text: c.campaign }), el("span", { class: `rank-roas text-${tone}`, text: roas(c.roas) }),
      el("span", { class: "rank-meta", text: `${money(c.ad_spend, cur)} investidos · CPA ${money(c.cpa, cur, 2)}` })))));
  const wrap = el("div", { class: "span-all page" }, el("div", { class: "section-title" }, el("div", {},
    el("h2", { text: "Campanhas com melhor e pior retorno" }),
    el("p", { text: rk.insufficient ? "Há poucas campanhas com investimento relevante para montar um ranking confiável."
      : `Entre as ${num(rk.eligible)} campanhas com investimento a partir de ${money(rk.min_spend, cur)} (a mediana do recorte), de ${num(rk.total)}.` }))));
  if (!rk.insufficient) wrap.append(el("div", { class: "grid-2" }, list("Maiores ROAS", "acima", rk.best, "success"), list("Menores ROAS", "abaixo", rk.worst, "error")));
  return wrap;
}

function detailTable(data) {
  const dims = data.group_by;
  const cur = data.meta.currency;
  const cols = metricColumns(cur);
  const body = el("div");
  // Seta além da cor: quem não distingue verde de vermelho também lê.
  const side = (r) => (r.roas == null ? { tone: "", mark: "" } : r.roas >= data.totals.roas ? { tone: "text-success", mark: "▲ " } : { tone: "text-error", mark: "▼ " });
  const sorted = () => {
    const q = state.query.trim().toLowerCase();
    const rows = q ? data.rows.filter((r) => segLabel(r, dims).toLowerCase().includes(q)) : data.rows;
    return [...rows].sort((a, b) => {
      const x = a[state.sort], y = b[state.sort];
      if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
      return typeof x === "string" ? x.localeCompare(y) * state.dir : (x - y) * state.dir;
    });
  };
  const header = (key, label, numeric) => {
    const active = state.sort === key;
    return el("th", { class: `${numeric ? "num" : ""} ${active ? "th-active" : ""}`, "aria-sort": active ? (state.dir > 0 ? "ascending" : "descending") : "none" },
      el("button", { class: "sort-btn", type: "button", onclick: () => { state.dir = state.sort === key ? -state.dir : (numeric ? -1 : 1); state.sort = key; draw(); } },
        label, active ? el("span", { "aria-hidden": "true", text: state.dir > 0 ? "↑" : "↓" }) : null));
  };
  function draw() {
    const rows = sorted();
    clear(body).append(el("div", { class: "table-scroll" }, el("table", { class: "table" },
      el("thead", {}, el("tr", {}, dims.map((d) => header(d.key, d.label, false)), cols.map((c) => header(c.key, c.label, true)))),
      el("tbody", {}, rows.slice(0, state.shown).map((r) => el("tr", {},
        dims.map((d) => el("td", { class: "seg-cell strong", text: r[d.key] })),
        cols.map((c) => el("td", { class: `num ${c.key === "roas" ? side(r).tone : ""}`, text: `${c.key === "roas" ? side(r).mark : ""}${c.fmt(r)}` }))))),
      el("tfoot", {}, el("tr", {}, el("th", { colspan: String(dims.length), text: "Total do recorte" }),
        cols.map((c) => el("td", { class: "num", text: c.key === "spend_share" ? "100%" : c.fmt(data.totals) })))))));
    if (!rows.length) body.append(el("p", { class: "card-pad muted", text: "Nenhum segmento encontrado para essa busca." }));
    if (rows.length > state.shown) body.append(el("div", { class: "more" }, el("button", { class: "btn btn-secondary btn-sm", type: "button",
      onclick: () => { state.shown += PAGE_SIZE * 2; draw(); } }, `Mostrar mais (${num(rows.length - state.shown)} restantes)`)));
  }
  draw();
  const search = data.row_count > PAGE_SIZE ? el("input", { class: "input table-search", type: "search", placeholder: "Buscar segmento",
    "aria-label": "Buscar segmento", value: state.query, oninput: (e) => { state.query = e.target.value; state.shown = PAGE_SIZE; draw(); } }) : null;
  const exportBtn = el("button", { class: "btn btn-secondary btn-sm", type: "button", onclick: () => downloadCsv(
    `adhub-detalhamento-${dims.map((d) => d.key).join("-")}.csv`,
    [...dims.map((d) => ({ label: d.label, raw: (r) => r[d.key] })), ...cols.map((c) => ({ label: c.label, raw: (r) => round(r[c.key], DECIMALS[c.key] ?? 2) }))],
    sorted()) }, icon("download", "icon-sm"), "Exportar CSV");
  return el("section", { class: "card span-all" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Métricas detalhadas" }),
      el("p", { class: "card-sub", text: `${num(data.row_count)} ${data.row_count === 1 ? "segmento" : "segmentos"}${data.truncated ? " (mostrando os 2.000 maiores)" : ""}. Clique no título de uma coluna para ordenar; ROAS com ▲ está acima do recorte e com ▼, abaixo. ACoS = investimento ÷ receita (usado em marketplaces); n/d = métrica não informada pela plataforma.` })),
      el("div", { class: "table-tools" }, search, exportBtn)), body);
}

// --------------------------------------------------------------------------- //
// Segmentação inteligente: clustering + classificação
// --------------------------------------------------------------------------- //
const segHost = el("section", { class: "card span-all", id: "segmentacao" });
let segCache = {};

function segHeader() {
  const tab = (key, label, ic) => el("button", { class: "tab", type: "button", role: "tab", "aria-selected": String(state.segTab === key),
    onclick: () => { state.segTab = key; renderSeg(); } }, icon(ic, "icon-sm"), label);
  return el("header", { class: "card-head" },
    el("div", {}, el("h2", {}, "Segmentação inteligente"),
      el("p", { class: "card-sub", text: "Grupos de comportamento parecido (K-Means) e recomendação por campanha" })),
    el("div", { class: "tabs", role: "tablist" }, tab("classes", "Classificação", "layers"), tab("clusters", "Agrupamentos", "chart-scatter")));
}

let segSeq = 0;

async function renderSeg() {
  const my = ++segSeq;                       // descarta respostas de pedidos antigos (filtro/aba mudou)
  clear(segHost).append(segHeader());
  const qs = filters.query();
  const tab = state.segTab;
  const key = tab === "clusters" ? `c:${state.entity}:${qs}` : `k:${qs}`;
  const body = el("div");
  segHost.append(body);
  let data = segCache[key];
  if (!data) {
    body.append(el("p", { class: "card-pad muted", text: "Calculando…" }));
    const url = tab === "clusters" ? `/api/ml/clusters?entity=${state.entity}${qs ? "&" + qs : ""}` : `/api/ml/classification${qs ? "?" + qs : ""}`;
    try { data = await api(url); }
    catch (err) {
      if (my === segSeq) clear(body).append(el("div", { class: "card-pad" }, alertBox("error", "Não foi possível calcular.", err.message)));
      return;
    }
    if (my !== segSeq) return;
    segCache[key] = data;
  }
  clear(body);
  if (tab === "clusters") renderClusters(body, data); else renderClasses(body, data);
}

function renderClusters(body, r) {
  const cur = r.meta?.currency || "USD";
  const entitySel = el("select", { id: "entity", onchange: (e) => { state.entity = e.target.value; state.highlight = null; renderSeg(); } },
    [["campaign", "Campanhas"], ["country_industry", "País × setor"], ["platform_type", "Plataforma × tipo"]].map(([k, v]) =>
      el("option", { value: k, selected: k === state.entity }, v)));
  const tools = el("div", { class: "toolbar card-pad" }, el("div", { class: "field" }, el("label", { for: "entity", text: "Agrupar" }), entitySel));
  body.append(tools);
  if (r.status !== "ok") { body.append(el("p", { class: "card-pad muted", text: r.message || "Sem dados suficientes." })); return; }

  const colors = clusterColors(r.groups.length);
  const names = Object.fromEntries(r.groups.map((g) => [g.id, `${g.id}. ${g.name}`]));
  const chartHost = el("div", { class: "chart-host chart-tall" });
  const cards = el("div", { class: "cluster-cards" }, r.groups.map((g) => {
    const n = el("span", { class: "cluster-num", text: String(g.id) }); n.style.backgroundColor = colors[g.id - 1];
    return el("button", { class: "cluster-card", type: "button", "aria-pressed": String(state.highlight === g.id),
      onclick: () => { state.highlight = state.highlight === g.id ? null : g.id; renderClusters(clear(body), r); } }, n,
      el("div", {}, el("h3", { text: g.name }), el("p", { text: g.summary }),
        el("p", { class: "ex", text: `Ex.: ${g.examples.slice(0, 2).join("; ")}` })));
  }));
  const tableHost = el("div", { class: "table-host", hidden: true });
  const layout = el("div", { class: "seg-layout" }, el("div", {},
    el("ul", { class: "legend" }, r.groups.map((g) => { const k = el("span", { class: "key-dot" }); k.style.backgroundColor = colors[g.id - 1]; return el("li", {}, k, names[g.id]); })),
    chartHost), cards);
  dataTable(tableHost, [{ label: "Item", value: (p) => p.name }, { label: "Grupo", value: (p) => names[p.cluster] },
    { label: "Investimento", numeric: true, value: (p) => money(p.ad_spend, cur) }, { label: "ROAS", numeric: true, value: (p) => roas(p.roas) }],
  [...r.points].sort((a, b) => a.cluster - b.cluster || b.ad_spend - a.ad_spend));
  tools.append(viewToggle(tableHost, layout));
  body.append(layout, tableHost);
  scatterChart(chartHost, { points: r.points, colors, highlight: state.highlight, groupNames: names,
    xFormat: (v) => moneyCompact(v, cur), yFormat: roas, ariaLabel: "Investimento e ROAS por item, colorido por grupo" });
  body.append(el("p", { class: "method-note", text:
    `K-Means sobre ${r.features.join(", ")}, padronizados. ${r.k} grupos escolhidos pelo silhouette (${num(r.silhouette_best, 2)}, separação ${r.quality}); `
    + `grupos numerados do maior para o menor ROAS. ${num(r.used)} itens usados${r.dropped ? `, ${num(r.dropped)} sem métricas completas ficaram fora` : ""}.`
    + (r.campaign_rule ? ` ${r.campaign_rule}` : "") }));
}

function renderClasses(body, r) {
  if (r.status !== "ok") { body.append(el("p", { class: "card-pad muted", text: r.message || "Sem dados suficientes." })); return; }
  const cur = r.meta?.currency || "USD";
  body.append(el("div", { class: "class-cards" }, r.summary.map((s) => {
    const st = CLASS_STYLE[s.class];
    return el("div", { class: "class-card" }, el("span", { class: `badge badge-${st.tone}` }, icon(st.icon), s.class),
      el("p", { class: "v", text: num(s.count) }),
      el("p", { class: "k", text: `${moneyCompact(s.ad_spend, cur)} investidos · ROAS ${roas(s.roas)}` }));
  })));

  const ml = r.ml;
  const mlBox = el("div", { class: "ml-box" },
    el("div", {}, el("h3", { text: "Como a classificação é feita" }),
      el("ul", { class: "factor-list" }, r.rules.map((x) => el("li", { text: x }))),
      el("p", { class: "dim", text: `${count(r.classified, "campanha classificada", "campanhas classificadas")}; ${num(r.not_classified)} sem classe${r.not_classified ? ":" : "."}` }),
      r.not_classified_rows?.length ? el("ul", { class: "factor-list" }, [...r.not_classified_rows.slice(0, 10).map((x) => el("li", { text: `${x.campaign}: ${x.reason}` })),
        r.not_classified > 10 ? el("li", { text: `e mais ${num(r.not_classified - 10)}. ${r.not_classified_reason}` }) : null].filter(Boolean)) : null),
    ml.status === "ok" ? el("div", {}, el("h3", { text: `Modelo supervisionado: ${ml.algorithm}` }),
      el("p", { text: `Treinado com ${ml.trained_on}. Validação cruzada (${ml.cv_folds} partes): acurácia ${pct(ml.accuracy * 100, 1)}, F1 ${num(ml.f1_macro, 2)}. ${num(ml.disagreements)} casos de borda em que o modelo discorda das regras.` }),
      ...ml.importance.slice(0, 4).map((i) => { const b = el("div", { class: "imp-bar" }); b.style.width = `${Math.max(2, (i.importance / ml.importance[0].importance) * 100)}%`;
        return el("div", { class: "imp-row" }, el("span", { text: i.feature }), el("div", { class: "imp-track" }, b), el("span", { class: "num dim", text: num(i.importance, 2) })); }),
      el("p", { class: "dim", text: ml.note }))
      : el("div", {}, el("h3", { text: "Modelo supervisionado" }), el("p", { text: ml.message })));
  body.append(mlBox);

  const tabs = el("div", { class: "tabs", role: "tablist" }, r.summary.map((s) => el("button", { class: "tab", type: "button", role: "tab",
    "aria-selected": String(state.classTab === s.class), onclick: () => { state.classTab = s.class; state.classShown = 10; renderClasses(clear(body), r); } },
    s.class, el("span", { class: "count", text: num(s.count) }))));
  const rows = r.rows.filter((x) => x.class === state.classTab);
  body.append(...[el("div", { class: "card-pad" }, tabs),
    el("div", { class: "table-scroll" }, el("table", { class: "table" },
      el("thead", {}, el("tr", {}, ["Campanha", "Por quê", "Investimento", "ROAS", "CPA", ...(ml.status === "ok" ? ["Modelo"] : [])].map((h, i) => el("th", { class: [2, 3, 4].includes(i) ? "num" : null, text: h })))),
      el("tbody", {}, rows.slice(0, state.classShown).map((x) => el("tr", {},
        el("td", { class: "seg-cell strong" }, x.campaign, x.class_confidence == null ? null : el("div", {}, el("span", { class: `badge class-conf ${x.borderline ? "badge-warning" : "badge-muted"}` },
          `Confiança ${pct(x.class_confidence * 100, 0)}${x.borderline ? " · caso de borda" : ""}`))),
        el("td", { class: "seg-cell" }, el("ul", { class: "factor-list" }, x.factors.map((f) => el("li", { text: f })))),
        el("td", { class: "num", text: money(x.ad_spend, cur) }), el("td", { class: "num", text: roas(x.roas) }),
        el("td", { class: "num", text: money(x.cpa, cur, 2) }),
        ml.status !== "ok" ? null : el("td", {}, x.ml_class == null ? "—" : x.agrees ? el("span", { class: "badge badge-muted" }, icon("circle-check"), `concorda (${pct(x.ml_confidence * 100, 0)})`)
          : el("span", { class: "badge badge-warning" }, icon("triangle-alert"), `sugere ${x.ml_class}`))))))),
    rows.length > state.classShown ? el("div", { class: "more" }, el("button", { class: "btn btn-secondary btn-sm", type: "button",
      onclick: () => { state.classShown += 20; renderClasses(clear(body), r); } }, `Mostrar mais (${num(rows.length - state.classShown)} restantes)`)) : null,
    el("p", { class: "method-note", text: r.confidence_method || "Confiança de cada classe não calculada: são precisas 8 semanas de dados." }),
    el("p", { class: "method-note", text: "Pausar usa limites relativos à sua conta. Uma campanha com ROAS acima de 1x pode dar lucro, dependendo da sua margem; confirme antes de pausar." })].filter(Boolean));
}

// --------------------------------------------------------------------------- //
// Montagem
// --------------------------------------------------------------------------- //
function render(data, overviewMonthly) {
  clear(root).append(toolbar());
  const m = data.meta;
  if (m.is_demo) root.append(demoBanner());
  if (data.empty) {
    root.append(m.has_any_data
      ? noResults(() => filters.reset())
      : emptyState({ iconName: "table-2", title: "Nenhum dado para detalhar", text: "Depois da primeira importação, você poderá agrupar por plataforma, tipo, país, setor e campanha.",
          actions: [el("a", { class: "btn btn-primary", href: "/importacao" }, "Importar dados")] }));
    return;
  }
  for (const n of m.notes) root.append(alertBox("warning", "Atenção:", n));
  if (m.campaign_rule) root.append(alertBox("info", "Como as campanhas são definidas:", m.campaign_rule));
  const cur = m.currency;
  root.append(summaryStrip(data.totals, cur),
    el("p", { class: "scope-line", text: `${fmtDate(m.period.start)} a ${fmtDate(m.period.end)} · ${count(data.totals.rows, "registro", "registros")}` }));
  const grid = el("div", { class: "grid-2" });
  root.append(grid);
  const bars = roasBars(data);
  if (data.trend && data.trend.series.length > 1) grid.append(bars, trendChart(data)); else { bars.classList.add("span-all"); grid.append(bars); }
  if (overviewMonthly?.length > 1) grid.append(evolution(overviewMonthly, cur));
  grid.append(ranking(data.ranking, cur), detailTable(data), segHost);
  renderSeg();
}

async function load() {
  const my = ++seq;
  segCache = {};
  if (firstLoad) clear(root).append(toolbar(), ...(document.body.dataset.demo === "true" ? [demoBanner()] : []), ...skeleton("sk-kpi is-short", "sk-chart"));
  else root.classList.add("is-loading");
  try {
    const q = new URLSearchParams(filters.query());
    const overviewQ = q.toString();
    q.set("group_by", [state.g1, state.g2].filter(Boolean).join(","));
    const [data, ov] = await Promise.all([api("/api/analytics/breakdown?" + q), api("/api/dashboard/overview" + (overviewQ ? "?" + overviewQ : ""))]);
    if (my === seq) render(data, ov.monthly);
    if (my === seq && location.hash === "#segmentacao") segHost.scrollIntoView();
  } catch (err) {
    if (my !== seq) return;
    clear(root).append(toolbar(), alertBox("error", "Não foi possível carregar o detalhamento.", err.message),
      el("div", {}, el("button", { class: "btn btn-secondary", type: "button", onclick: load }, icon("refresh-cw", "icon-sm"), "Tentar de novo")));
  } finally {
    if (my === seq) { root.classList.remove("is-loading"); firstLoad = false; }
  }
}

(async () => {
  try { filters = await new GlobalFilters().init(); }
  catch (err) { clear(root).append(alertBox("error", "Não foi possível carregar os filtros.", err.message)); return; }
  window.addEventListener("filters:changed", load);
  load();
})();

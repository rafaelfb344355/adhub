// Gráficos (Chart.js servido localmente em window.Chart) no tema Dark Premium.
// Cores de métricas vêm do documento de identidade; plataformas e grupos foram
// validados para daltonismo no fundo #171722. A cor segue a entidade, nunca a posição.
import { clear, el } from "./dom.js";
import { icon } from "./ui.js";

// Paletas por tema. No claro, as mesmas oito matizes vêm em passos escuros o bastante para o fundo branco:
// contraste de 3:1 ou mais e distância OKLab mínima de 9,6 entre duas cores, também com protanopia e deuteranopia. A cor segue a entidade nos dois temas.
const THEMES = {
  dark: {
    metric: { revenue: "#22C55E", ad_spend: "#8B5CF6", roas: "#06B6D4", cpa: "#F59E0B", ctr: "#C084FC" },
    palette: ["#1D66EE", "#F46904", "#45BBA4", "#FCC233", "#B2458F", "#B9ECD1", "#7E9DFE", "#BB350C"],
    categorical: ["#3B82F6", "#EA580C", "#DB2777", "#06B6D4", "#F59E0B", "#22C55E", "#C084FC", "#EF4444"],
    ramp: ["#E9E3FF", "#8A5BF5", "#2BB3F3", "#12967F", "#F6A112"],
    compare: { a: "#8B5CF6", b: "#06B6D4" }, other: "#646477", band: "rgba(139, 92, 246, 0.16)",
    ink: { text: "#F8FAFC", secondary: "#A1A1B5", dim: "#8E8EA4", grid: "rgba(41, 41, 58, 0.75)", axis: "#29293A",
      tooltip: "#1D1D2B", surface: "#171722", accent: "#C084FC" },
  },
  light: {
    metric: { revenue: "#16A34A", ad_spend: "#7C3AED", roas: "#0891B2", cpa: "#D97706", ctr: "#A855F7" },
    palette: ["#1E3A8A", "#B74410", "#2D7B78", "#E06D00", "#D966DB", "#1AA77F", "#6D55E0", "#8F102C"],
    categorical: ["#2563EB", "#EA580C", "#DB2777", "#0891B2", "#D97706", "#16A34A", "#9333EA", "#DC2626"],
    ramp: ["#4C1D95", "#A33BEF", "#0369A1", "#0A5F57", "#B45309"],
    compare: { a: "#7C3AED", b: "#0891B2" }, other: "#6B7280", band: "rgba(124, 58, 237, 0.12)",
    ink: { text: "#111827", secondary: "#4B5563", dim: "#5F6673", grid: "rgba(17, 24, 39, 0.08)", axis: "#D1D5DB",
      tooltip: "#FFFFFF", surface: "#FFFFFF", accent: "#7C3AED" },
  },
};
export const currentTheme = () => (document.documentElement.dataset.theme === "light" ? "light" : "dark");
let active = currentTheme();
const T = THEMES[active];
export const METRIC_COLORS = { ...T.metric };
export const PLATFORM_COLORS = {};
let serverPlatformColors = {};
// O servidor devolve as cores do tema escuro; no claro, cada cor vira o mesmo passo da paleta clara.
export function setPlatformColors(map) {
  serverPlatformColors = { ...serverPlatformColors, ...(map || {}) };
  for (const [k, v] of Object.entries(serverPlatformColors)) PLATFORM_COLORS[k] = toTheme(v, active);
}
function toTheme(color, theme) {
  const i = THEMES.dark.palette.indexOf(String(color).toUpperCase());
  if (i >= 0) return THEMES[theme].palette[i];
  if (String(color).toUpperCase() === THEMES.dark.other.toUpperCase()) return THEMES[theme].other;
  return color;
}
setPlatformColors({ "Google Ads": "#1D66EE", "Meta Ads": "#F46904", "TikTok Ads": "#B2458F" });
const CLUSTER_RAMP = [...T.ramp];
/** Cores de k grupos, as mais distantes entre si primeiro (2 grupos: roxo e âmbar). */
export const clusterColors = (k) => ([[1], [1, 4], [1, 2, 4], [0, 1, 2, 4]][k - 1] || [0, 1, 2, 3, 4]).map((i) => CLUSTER_RAMP[i]);
export const CATEGORICAL = [...T.categorical];
export const COMPARE = { ...T.compare };
export let OTHER = T.other;
export let FORECAST_BAND = T.band;
const INK = { ...T.ink };
const FONT = '"Inter", system-ui, sans-serif';

export const platformColor = (name) => PLATFORM_COLORS[name] || OTHER;
/** O relatório é sempre papel branco, mesmo no tema escuro. */
export const paperColor = (name) => toTheme(serverPlatformColors[name] || THEMES.dark.other, "light");
export function entityColor(dimension, value, allValues = []) {
  if (dimension === "platform") return platformColor(value);
  const i = allValues.indexOf(value);
  return i >= 0 && allValues.length <= CATEGORICAL.length ? CATEGORICAL[i] : OTHER;
}
export const truncate = (t, n = 30) => (String(t).length > n ? String(t).slice(0, n - 1) + "…" : String(t));

const registry = new WeakMap();
const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

if (window.Chart) {
  window.Chart.defaults.font.family = FONT;
  window.Chart.defaults.color = INK.secondary;
}

const crosshair = {
  id: "crosshair",
  afterDatasetsDraw(chart) {
    const active = chart.tooltip?.getActiveElements?.() || [];
    if (!active.length || chart.config.type !== "line") return;
    const x = active[0].element.x;
    const { top, bottom } = chart.chartArea;
    const ctx = chart.ctx;
    ctx.save();
    ctx.strokeStyle = "rgba(161, 161, 181, 0.35)";
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, bottom); ctx.stroke();
    ctx.restore();
  },
};

// Faixa "Previsão" atrás dos meses projetados.
const forecastZone = {
  id: "forecastZone",
  beforeDatasetsDraw(chart, _a, opts) {
    if (opts?.from == null) return;
    const x = chart.scales.x;
    const left = (x.getPixelForValue(opts.from - 1) + x.getPixelForValue(opts.from)) / 2;
    const { top, bottom, right } = chart.chartArea;
    const ctx = chart.ctx;
    ctx.save();
    ctx.fillStyle = "rgba(139, 92, 246, 0.06)";
    ctx.fillRect(left, top, right - left, bottom - top);
    ctx.strokeStyle = "rgba(139, 92, 246, 0.45)";
    ctx.setLineDash([3, 4]);
    ctx.beginPath(); ctx.moveTo(left, top); ctx.lineTo(left, bottom); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = INK.accent;
    ctx.font = `600 11px ${FONT}`;
    ctx.fillText("Previsão", left + 8, top + 12);
    ctx.restore();
  },
};

const refLine = {
  id: "refLine",
  afterDatasetsDraw(chart, _a, opts) {
    if (opts?.value == null) return;
    const x = chart.scales.x.getPixelForValue(opts.value);
    const { top, bottom, right } = chart.chartArea;
    const ctx = chart.ctx;
    ctx.save();
    ctx.strokeStyle = INK.text;
    ctx.globalAlpha = 0.7;
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(x, top - 16); ctx.lineTo(x, bottom); ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.font = `12px ${FONT}`;
    ctx.fillStyle = INK.secondary;
    ctx.textAlign = x > right - 130 ? "right" : "left";
    ctx.fillText(opts.label, x + (ctx.textAlign === "left" ? 6 : -6), top - 7);
    ctx.restore();
  },
};

const barEndLabels = {
  id: "barEndLabels",
  afterDatasetsDraw(chart, _a, opts) {
    if (!opts?.format) return;
    const ctx = chart.ctx;
    ctx.save();
    ctx.font = `600 12px ${FONT}`;
    ctx.fillStyle = INK.text;
    ctx.textBaseline = "middle";
    chart.getDatasetMeta(0).data.forEach((bar, i) => {
      const v = chart.data.datasets[0].data[i];
      if (v == null) return;
      const text = opts.format(v);
      // Fundo do cartão atrás do número: a linha de referência não risca o valor.
      ctx.fillStyle = INK.surface;
      ctx.fillRect(bar.x + 4, bar.y - 9, ctx.measureText(text).width + 8, 18);
      ctx.fillStyle = INK.text;
      ctx.fillText(text, bar.x + 8, bar.y);
    });
    ctx.restore();
  },
};

function base() {
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: reduced() ? false : { duration: 450, easing: "easeOutQuart" },
    interaction: { mode: "index", intersect: false },
    layout: { padding: { top: 6 } },
    plugins: {
      legend: { display: false },
      tooltip: {
        backgroundColor: INK.tooltip, borderColor: INK.axis, borderWidth: 1, padding: 12, cornerRadius: 10,
        titleColor: INK.secondary, bodyColor: INK.text, usePointStyle: true, boxPadding: 6,
        titleFont: { family: FONT, size: 12, weight: "500" }, bodyFont: { family: FONT, size: 13, weight: "600" },
      },
    },
    scales: {
      x: { grid: { display: false }, border: { color: INK.axis },
        ticks: { color: INK.secondary, font: { size: 11 }, maxRotation: 0, autoSkipPadding: 14 } },
      y: { grid: { color: INK.grid }, border: { display: false }, beginAtZero: true,
        ticks: { color: INK.secondary, font: { size: 11 }, maxTicksLimit: 5, padding: 8 } },
    },
  };
}

function mount(host, config) {
  registry.get(host)?.destroy();
  clear(host);
  const canvas = el("canvas", { role: "img", "aria-label": config.ariaLabel || "Gráfico" });
  host.append(canvas);
  const chart = new window.Chart(canvas, config);
  registry.set(host, chart);
  return chart;
}

/** Linhas numa mesma escala. series: [{label, color, values, dashed?}] */
export function lineChart(host, { labels, series, yFormat, tooltipFormat, ariaLabel, beginAtZero = true }) {
  const o = base();
  o.scales.y.beginAtZero = beginAtZero;
  o.scales.y.ticks.callback = (v) => yFormat(v);
  o.plugins.tooltip.callbacks = { label: (c) => ` ${c.dataset.label}: ${tooltipFormat(c.parsed.y)}` };
  return mount(host, {
    type: "line", ariaLabel,
    data: { labels, datasets: series.map((s) => ({
      label: s.label, data: s.values, borderColor: s.color, backgroundColor: s.color, borderWidth: 2,
      borderDash: s.dashed ? [6, 5] : [], pointRadius: labels.length === 1 ? 5 : 0, pointHoverRadius: 5,
      pointHoverBorderWidth: 2, pointHoverBorderColor: INK.surface, tension: 0.3, pointStyle: labels.length === 1 ? "circle" : "line",
    })) },
    options: o, plugins: [crosshair],
  });
}

/**
 * Histórico + previsão. history: {labels, revenue[], spend[]}; forecast: {labels, revenue{value,lo,hi}[], spend[]}.
 * Valores projetados ficam tracejados; a faixa roxa translúcida é o intervalo de 80% da receita.
 */
export function forecastChart(host, { history, forecast, yFormat, tooltipFormat }) {
  const n = history.labels.length;
  const labels = [...history.labels, ...(forecast?.labels || [])];
  const pad = (arr, before, after) => [...Array(before).fill(null), ...arr, ...Array(after).fill(null)];
  const m = forecast?.labels.length || 0;
  const ds = [
    { label: "Receita", data: pad(history.revenue, 0, m), borderColor: METRIC_COLORS.revenue, backgroundColor: METRIC_COLORS.revenue },
    { label: "Investimento", data: pad(history.spend, 0, m), borderColor: METRIC_COLORS.ad_spend, backgroundColor: METRIC_COLORS.ad_spend },
  ];
  if (m) {
    const last = n - 1;
    const join = (hist, fut) => [...Array(last).fill(null), hist[last], ...fut];
    ds.push(
      { label: "Faixa de 80% (receita)", data: join(history.revenue, forecast.revenue.map((p) => p.hi)), borderWidth: 0,
        backgroundColor: FORECAST_BAND, fill: "+1", pointRadius: 0, tooltipHidden: true },
      { label: "lo", data: join(history.revenue, forecast.revenue.map((p) => p.lo)), borderWidth: 0, pointRadius: 0, fill: false, tooltipHidden: true },
      { label: "Receita prevista", data: join(history.revenue, forecast.revenue.map((p) => p.value)), borderColor: METRIC_COLORS.revenue,
        backgroundColor: METRIC_COLORS.revenue, borderDash: [6, 5] },
      { label: "Investimento previsto", data: join(history.spend, forecast.spend.map((p) => p.value)), borderColor: METRIC_COLORS.ad_spend,
        backgroundColor: METRIC_COLORS.ad_spend, borderDash: [6, 5] },
    );
  }
  // Um mês só não forma linha: mostra o ponto.
  const DEFAULTS = { borderWidth: 2, pointRadius: n === 1 ? 5 : 0, pointHoverRadius: 5, tension: 0.3, pointStyle: n === 1 ? "circle" : "line",
    pointHoverBorderColor: INK.surface, pointHoverBorderWidth: 2 };
  const datasets = ds.map((d) => ({ ...DEFAULTS, ...d }));
  const o = base();
  o.scales.y.ticks.callback = (v) => yFormat(v);
  o.plugins.forecastZone = { from: m ? n : null };
  o.plugins.tooltip.filter = (item) => !item.dataset.tooltipHidden && !(item.dataIndex === n - 1 && item.dataset.borderDash?.length);
  o.plugins.tooltip.callbacks = {
    label: (c) => ` ${c.dataset.label}: ${tooltipFormat(c.parsed.y)}`,
    afterBody: (items) => {
      const i = items[0]?.dataIndex;
      if (!m || i < n) return "";
      const p = forecast.revenue[i - n];
      return `Receita entre ${tooltipFormat(p.lo)} e ${tooltipFormat(p.hi)} (80%)`;
    },
  };
  return mount(host, { type: "line", ariaLabel: "Receita e investimento por mês, com previsão", data: { labels, datasets },
    options: o, plugins: [crosshair, forecastZone] });
}

/** Barras horizontais, cor pela entidade, com rótulo no fim e linha de referência opcional. */
export function barChart(host, { labels, values, colors, format, ariaLabel, reference, labelWidth = 30 }) {
  const o = base();
  if (host.clientWidth < 420) labelWidth = Math.min(labelWidth, 17);   // no celular o eixo tem metade da largura
  o.indexAxis = "y";
  o.interaction = { mode: "nearest", intersect: true, axis: "y" };
  o.scales.x = { grid: { color: INK.grid }, border: { display: false }, beginAtZero: true, grace: "18%",
    ticks: { color: INK.secondary, font: { size: 11 }, maxTicksLimit: 5, callback: (v) => format(v) } };
  o.scales.y = { grid: { display: false }, border: { color: INK.axis },
    ticks: { color: INK.text, font: { size: 12 }, autoSkip: false, callback(v) { return truncate(this.getLabelForValue(v), labelWidth); } } };
  o.plugins.tooltip.callbacks = { title: (it) => it[0].label, label: (c) => ` ${format(c.parsed.x)}` };
  o.plugins.barEndLabels = { format };
  o.layout.padding.right = 48;      // espaço do rótulo da maior barra
  if (reference) { o.plugins.refLine = reference; o.layout.padding.top = 22; }
  return mount(host, {
    type: "bar", ariaLabel,
    data: { labels, datasets: [{ data: values, backgroundColor: colors, borderRadius: 4, borderSkipped: "start",
      maxBarThickness: 26, categoryPercentage: 0.72 }] },
    options: o, plugins: [refLine, barEndLabels],
  });
}

/** Dispersão investimento (log) x ROAS, cor por grupo; `highlight` destaca um grupo. */
export function scatterChart(host, { points, colors, highlight, xFormat, yFormat, ariaLabel, groupNames }) {
  const byGroup = {};
  for (const p of points) (byGroup[p.cluster] ||= []).push({ x: p.ad_spend, y: p.roas, name: p.name });
  const o = base();
  o.interaction = { mode: "nearest", intersect: false };
  o.scales.x = { type: "logarithmic", grid: { color: INK.grid }, border: { color: INK.axis },
    title: { display: true, text: "Investimento (escala log)", color: INK.secondary, font: { size: 11 } },
    // Só 1, 2 e 5 vezes as potências de 10: valores redondos que não se encostam.
    afterBuildTicks: (s) => { s.ticks = s.ticks.filter((t) => [1, 2, 5].includes(Number((t.value / 10 ** Math.floor(Math.log10(t.value) + 1e-9)).toFixed(3)))); },
    ticks: { color: INK.secondary, font: { size: 11 }, maxRotation: 0, callback: (v) => xFormat(v) } };
  o.scales.y.title = { display: true, text: "ROAS", color: INK.secondary, font: { size: 11 } };
  o.scales.y.ticks.callback = (v) => yFormat(v);
  o.plugins.tooltip.callbacks = {
    title: (it) => it[0].raw.name,
    label: (c) => ` ${groupNames[c.dataset.groupId]} · ROAS ${yFormat(c.parsed.y)} · ${xFormat(c.parsed.x)}`,
  };
  return mount(host, {
    type: "scatter", ariaLabel,
    data: { datasets: Object.entries(byGroup).map(([g, pts]) => {
      const dim = highlight != null && Number(g) !== highlight;
      return { groupId: Number(g), label: groupNames[g], data: pts, pointRadius: dim ? 3 : 5.5, pointHoverRadius: 7,
        backgroundColor: dim ? "rgba(100, 100, 119, 0.35)" : colors[Number(g) - 1], borderColor: INK.surface, borderWidth: 1 };
    }) },
    options: o,
  });
}

/** Tabela equivalente ao gráfico. */
export function dataTable(host, columns, rows) {
  clear(host);
  host.append(el("div", { class: "table-scroll" }, el("table", { class: "table" },
    el("thead", {}, el("tr", {}, columns.map((c) => el("th", { scope: "col", class: c.numeric ? "num" : null, text: c.label })))),
    el("tbody", {}, rows.map((r) => el("tr", {}, columns.map((c) => el("td", { class: c.numeric ? "num" : null, text: c.value(r) }))))))));
}

/** Botão que troca o gráfico pela tabela equivalente, e volta. */
export function viewToggle(tableHost, ...chartNodes) {
  const toggle = el("button", { class: "btn btn-ghost btn-sm view-toggle", type: "button", "aria-pressed": "false",
    onclick: () => {
      const showTable = tableHost.hidden;
      tableHost.hidden = !showTable; chartNodes.forEach((n) => { n.hidden = showTable; });
      toggle.replaceChildren(icon(showTable ? "chart-line" : "table-2", "icon-sm"), showTable ? "Gráfico" : "Tabela");
      toggle.setAttribute("aria-pressed", String(showTable));
    } }, icon("table-2", "icon-sm"), "Tabela");
  return toggle;
}

/** Cartão com alternância Gráfico/Tabela. legend: [{label, color, shape: line|dash|band|rect|dot}] */
export function chartCard({ title, subtitle, legend = [], size = "", extraClass = "", height, id }) {
  const chartHost = el("div", { class: `chart-host ${size}` });
  if (height) chartHost.style.height = `${height}px`;
  const tableHost = el("div", { class: "table-host", hidden: true });
  const legendNode = el("ul", { class: "legend" }, legend.map((l) => {
    const key = el("span", { class: `key-${l.shape || "line"}` });
    if (l.shape === "dash") key.style.borderColor = l.color; else key.style.backgroundColor = l.color;
    return el("li", {}, key, l.label);
  }));
  const toggle = viewToggle(tableHost, chartHost, legendNode);
  const card = el("section", { class: `card ${extraClass}`, id },
    el("header", { class: "card-head" },
      el("div", {}, el("h2", { text: title }), subtitle ? el("p", { class: "card-sub", text: subtitle }) : null), toggle),
    legend.length ? legendNode : null, chartHost, tableHost);
  return { card, chartHost, tableHost };
}

// Série diária com previsão: histórico (linha cheia), previsão (tracejada) e faixa de 80%.
export function seriesForecastChart(host, { history, future, color, label, yFormat, tooltipFormat }) {
  const n = history.labels.length;
  const m = future.length;
  const labels = [...history.labels, ...future.map((p) => p.date)];
  const join = (fut) => [...Array(n - 1).fill(null), history.values[n - 1], ...fut];
  const DEFAULTS = { borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.25, pointStyle: "line" };
  const datasets = [
    { ...DEFAULTS, label, data: [...history.values, ...Array(m).fill(null)], borderColor: color, backgroundColor: color },
    { ...DEFAULTS, label: "Faixa de 80%", data: join(future.map((p) => p.high)), borderWidth: 0, backgroundColor: FORECAST_BAND, fill: "+1", tooltipHidden: true },
    { ...DEFAULTS, label: "lo", data: join(future.map((p) => p.low)), borderWidth: 0, fill: false, tooltipHidden: true },
    { ...DEFAULTS, label: `${label} prevista`, data: join(future.map((p) => p.value)), borderColor: color, backgroundColor: color, borderDash: [6, 5] },
  ];
  const o = base();
  o.scales.y.ticks.callback = (v) => yFormat(v);
  const br = (iso) => iso.split("-").reverse().join("/");
  o.scales.x.ticks.maxTicksLimit = 10;
  o.scales.x.ticks.callback = function (v) { return br(this.getLabelForValue(v)).slice(0, 5); };
  o.plugins.forecastZone = { from: n };
  o.plugins.tooltip.filter = (item) => !item.dataset.tooltipHidden && !(item.dataIndex === n - 1 && item.dataset.borderDash?.length);
  o.plugins.tooltip.callbacks = {
    title: (items) => (items.length ? br(items[0].label) : ""),
    label: (c) => ` ${c.dataset.label}: ${tooltipFormat(c.parsed.y)}`,
    afterBody: (items) => {
      const i = items[0]?.dataIndex;
      if (i == null || i < n) return "";
      const p = future[i - n];
      return `Entre ${tooltipFormat(p.low)} e ${tooltipFormat(p.high)} (80%)`;
    },
  };
  return mount(host, { type: "line", ariaLabel: `${label}: histórico diário e previsão`, data: { labels, datasets }, options: o,
    plugins: [crosshair, forecastZone] });
}


// ---------------------------------------------------------------- troca de tema sem recarregar
function swapColors(value, map) {
  if (Array.isArray(value)) return value.map((v) => swapColors(v, map));
  return typeof value === "string" && map.has(value.toUpperCase()) ? map.get(value.toUpperCase()) : value;
}

export function applyTheme(theme) {
  if (theme === active) return;
  const from = THEMES[active], to = THEMES[theme];
  const map = new Map();
  const pair = (a, b) => { if (typeof a === "string") map.set(a.toUpperCase(), b); };
  Object.keys(from.metric).forEach((k) => pair(from.metric[k], to.metric[k]));
  from.palette.forEach((c, i) => pair(c, to.palette[i]));
  from.categorical.forEach((c, i) => pair(c, to.categorical[i]));
  from.ramp.forEach((c, i) => pair(c, to.ramp[i]));
  pair(from.compare.a, to.compare.a); pair(from.compare.b, to.compare.b);
  pair(from.other, to.other); pair(from.band, to.band);
  Object.keys(from.ink).forEach((k) => pair(from.ink[k], to.ink[k]));
  active = theme;
  Object.assign(METRIC_COLORS, to.metric); Object.assign(COMPARE, to.compare); Object.assign(INK, to.ink);
  CLUSTER_RAMP.splice(0, CLUSTER_RAMP.length, ...to.ramp); CATEGORICAL.splice(0, CATEGORICAL.length, ...to.categorical);
  OTHER = to.other; FORECAST_BAND = to.band;
  setPlatformColors({});
  // Legendas, ícones e barras têm a cor escrita no elemento: troca junto com os gráficos.
  const hex = (c) => (c.startsWith("rgb(") ? "#" + c.match(/\d+/g).map((n) => Number(n).toString(16).padStart(2, "0")).join("") : c).toUpperCase();
  for (const node of document.querySelectorAll("[style]")) {
    for (const prop of ["color", "backgroundColor", "borderColor"]) {
      const next = node.style[prop] && map.get(hex(node.style[prop]));
      if (next) node.style[prop] = next;
    }
  }
  if (!window.Chart) return;
  window.Chart.defaults.color = INK.secondary;
  for (const chart of Object.values(window.Chart.instances || {})) {
    const o = chart.options;
    for (const sc of Object.values(o.scales || {})) {
      if (sc.ticks) sc.ticks.color = INK.secondary;
      if (sc.grid && sc.grid.color) sc.grid.color = INK.grid;
      if (sc.border && sc.border.color) sc.border.color = INK.axis;
      if (sc.title) sc.title.color = INK.secondary;
    }
    const tt = o.plugins?.tooltip;
    if (tt) Object.assign(tt, { backgroundColor: INK.tooltip, borderColor: INK.axis, titleColor: INK.secondary, bodyColor: INK.text });
    for (const ds of chart.data.datasets) {
      for (const key of ["borderColor", "backgroundColor", "pointBackgroundColor", "pointBorderColor", "pointHoverBorderColor", "hoverBackgroundColor"]) {
        if (ds[key] !== undefined && typeof ds[key] !== "function") ds[key] = swapColors(ds[key], map);
      }
    }
    chart.update("none");
  }
}
window.addEventListener("theme:changed", (e) => applyTheme(e.detail));

// Previsões diárias (7 a 90 dias) com intervalo, comparação, validação dos modelos e fatores.
import { api } from "../api.js";
import { chartCard, dataTable, FORECAST_BAND, METRIC_COLORS, seriesForecastChart } from "../charts.js";
import { clear, el } from "../dom.js";
import { GlobalFilters } from "../filters.js";
import { count, date as fmtDate, dateTime, money, moneyCompact, num, pct, roas } from "../format.js";
import { alertBox, demoBanner, errorBox, icon, noData, noResults, skeleton } from "../ui.js";

const root = document.getElementById("page");
const filters = new GlobalFilters();
const HORIZONS = [7, 15, 30, 60, 90];
const COLORS = { revenue: METRIC_COLORS.revenue, ad_spend: METRIC_COLORS.ad_spend, conversions: METRIC_COLORS.roas, new_customers: METRIC_COLORS.cpa };
const MONEY = new Set(["revenue", "ad_spend"]);
const REL = { alta: "badge-success", média: "badge-warning", baixa: "badge-error", indefinida: "badge-muted" };
let horizon = Number(sessionStorage.getItem("adhub:horizon")) || 30;
let target = "revenue";
let seq = 0;

const fmtVal = (key, v, cur) => (MONEY.has(key) ? money(v, cur) : num(v));
const fmtShort = (key, v, cur) => (MONEY.has(key) ? moneyCompact(v, cur) : num(v));

function horizonBar() {
  return el("div", { class: "tabs", role: "group", "aria-label": "Horizonte da previsão" },
    HORIZONS.map((h) => el("button", { type: "button", class: `tab ${h === horizon ? "is-active" : ""}`, "aria-pressed": String(h === horizon),
      onclick: () => { horizon = h; sessionStorage.setItem("adhub:horizon", h); load(); } }, `${h} dias`)));
}

function targetCard(key, t, cur) {
  if (t.status !== "ok") {
    return el("article", { class: "card kpi is-muted" }, el("div", { class: "kpi-top", text: t.label }),
      el("p", { class: "dim small", text: t.message || "Indisponível." }));
  }
  const up = t.change_pct > 0;
  const tone = t.change_pct == null || key === "ad_spend" ? "" : up ? "is-up" : "is-down";   // gastar menos não é bom nem ruim
  return el("article", { class: `card kpi fc-card ${key === target ? "is-selected" : ""}`, role: "button", tabindex: "0",
    "aria-pressed": String(key === target), onclick: () => { target = key; render(last); },
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); target = key; render(last); } } },
    el("div", { class: "kpi-top fc-top" }, el("span", { text: t.label }),
      el("span", { class: `badge ${REL[t.reliability] || "badge-muted"}`, title: "Confiabilidade estimada pelo erro do total no backtest" }, `Confiabilidade ${t.reliability}`)),
    el("p", { class: "kpi-value", text: fmtShort(key, t.total, cur) }),
    el("p", { class: "dim small", text: `Faixa de 80%: ${fmtShort(key, t.low, cur)} a ${fmtShort(key, t.high, cur)}` }),
    el("p", { class: `kpi-delta ${tone}` },
      t.change_pct == null ? "Sem período anterior comparável" : `${up ? "+" : ""}${pct(t.change_pct, 1)} vs. ${horizon} dias anteriores · ${t.trend}`));
}

function derivedCard(d, cur) {
  const items = [
    ["ROAS previsto", roas(d.roas)], ["ROI de mídia", pct(d.media_roi_pct, 1)], ["Resultado sobre a mídia", money(d.media_result, cur)],
    ["CPA previsto", money(d.cpa, cur, 2)], ["CAC previsto", d.cac == null ? "n/d" : money(d.cac, cur, 2)], ["Ticket médio", money(d.avg_ticket, cur, 2)],
  ];
  if (d.gross_profit != null) items.push(["Lucro bruto estimado", money(d.gross_profit, cur)]);
  if (d.net_result != null) items.push(["Lucro líquido estimado", money(d.net_result, cur)]);
  return el("section", { class: "card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Indicadores previstos para o período" }),
      el("p", { class: "card-sub", text: "Calculados a partir dos totais previstos acima." }))),
    el("div", { class: "card-pad mini-grid" }, items.map(([l, v]) => el("div", { class: "mini-kpi" }, el("span", { text: l }), el("strong", { text: v })))),
    el("p", { class: "card-pad method-note", text: d.profit_note }));
}

function validationCard(t, cur, key) {
  const v = t.validation;
  const rows = Object.entries(v.models).sort((a, b) => (a[1].mae ?? 1e18) - (b[1].mae ?? 1e18)).map(([name, m]) =>
    el("tr", { class: name === v.chosen ? "is-chosen" : "" },
      el("td", {}, name === v.chosen ? el("strong", { text: `${m.label} (escolhido)` }) : m.label),
      el("td", { class: "num", text: fmtVal(key, m.mae, cur) }), el("td", { class: "num", text: fmtVal(key, m.rmse, cur) }),
      el("td", { class: "num", text: pct(m.mape, 1) }), el("td", { class: "num", text: pct(m.total_error_pct, 1) })));
  return el("section", { class: "card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: `Validação dos modelos · ${t.label}` }),
      el("p", { class: "card-sub", text: `Backtest com ${count(v.folds, "corte", "cortes")} no tempo, cada um prevendo ${horizon} dias só com o passado. ` +
        (v.beats_baseline ? `O modelo escolhido erra ${pct(v.gain_vs_baseline_pct, 0)} menos que a referência (MAE).` : "Nenhum modelo superou a referência; ela é usada.") }))),
    el("div", { class: "table-scroll" }, el("table", { class: "table" },
      el("thead", {}, el("tr", {}, ["Modelo", "MAE", "RMSE", "MAPE", "Erro do total"].map((h, i) => el("th", { class: i ? "num" : "", text: h })))),
      el("tbody", {}, rows))),
    el("p", { class: "card-pad method-note", text: "MAE e RMSE: erro médio diário (na unidade da métrica). MAPE: erro percentual médio nos dias com valor. Erro do total: diferença entre o total previsto e o realizado no período testado." }));
}

let last = null;
function render(data) {
  last = data;
  const cur = data.currency || data.meta?.currency;
  const parts = [el("div", { class: "page-tools" }, horizonBar(),
    el("span", { class: "dim small", text: `Modelo atualizado em ${dateTime(data.generated_at)}${data.cached ? " (resultado salvo)" : ""}` }))];
  if (data.meta?.is_demo) parts.push(demoBanner());
  if (data.status !== "ok") {
    parts.push(alertBox("info", "Dados insuficientes para esta previsão.", data.message,
      "info"));
    clear(root).append(...parts);
    return;
  }
  if (data.targets[target]?.status !== "ok") target = "ad_spend";
  const t = data.targets[target];
  parts.push(el("div", { class: "grid-4" }, ["revenue", "ad_spend", "conversions", "new_customers"].map((k) => targetCard(k, data.targets[k], cur))));
  const { card, chartHost, tableHost } = chartCard({ title: `${t.label}: últimos dias e próximos ${horizon} dias`,
    subtitle: `Histórico de ${fmtDate(data.first_date)} a ${fmtDate(data.last_date)} · ${t.model_label}`, size: "chart-tall",
    legend: [{ label: "Histórico", color: COLORS[target] }, { label: "Previsão (tracejado)", color: COLORS[target], shape: "dash" }, { label: "Faixa de 80%", color: FORECAST_BAND, shape: "band" }] });
  parts.push(card);
  parts.push(derivedCard(data.derived, cur));
  parts.push(el("section", { class: "card" }, el("header", { class: "card-head" }, el("h2", { text: "O que influenciou a previsão" })),
    el("ul", { class: "card-pad factor-list" }, t.factors.map((f) => el("li", {}, icon("info", "icon-sm"), f)))));
  parts.push(validationCard(t, cur, target));
  parts.push(el("p", { class: "method-note", text: `${data.method} Previsões são estimativas estatísticas, não garantia de resultado.` }));
  parts.push(el("p", { class: "method-note", text: "Cada prazo é calculado em separado, com o modelo que menos errou nos testes daquele prazo. Por isso os primeiros 30 dias da previsão de 90 não repetem a previsão de 30, nem o modelo mensal da Visão geral." }));
  data.notes.forEach((n) => parts.push(el("p", { class: "method-note", text: n })));
  clear(root).append(...parts);
  const hist = data.history.filter((h) => h[target] != null);
  dataTable(tableHost, [
    { label: "Dia", value: (r) => fmtDate(r.date) }, { label: "Tipo", value: (r) => (r.low == null ? "Real" : "Previsão") },
    { label: t.label, numeric: true, value: (r) => fmtVal(target, r.value, cur) },
    { label: "Faixa de 80%", numeric: true, value: (r) => (r.low == null ? "—" : `${fmtVal(target, r.low, cur)} a ${fmtVal(target, r.high, cur)}`) },
  ], [...t.daily, ...hist.map((h) => ({ date: h.date, value: h[target] })).reverse()]);
  seriesForecastChart(chartHost, {
    history: { labels: hist.map((h) => h.date), values: hist.map((h) => h[target]) }, future: t.daily,
    color: COLORS[target], label: t.label, yFormat: (v) => fmtShort(target, v, cur), tooltipFormat: (v) => fmtVal(target, v, cur) });
}

async function load() {
  const my = ++seq;
  clear(root).append(el("div", { class: "page-tools" }, horizonBar()), ...skeleton("sk-kpi", "sk-chart"));
  const qs = filters.query();
  try {
    const data = await api(`/api/ml/forecast/daily?horizon=${horizon}${qs ? "&" + qs : ""}`);
    if (my !== seq) return;
    if (data.status === "empty") {
      clear(root).append(filters.hasData() ? noResults(() => filters.reset())
        : noData({ iconName: "trending-up", text: "Importe seus dados para o AdHub projetar investimento, receita e conversões." }));
      return;
    }
    render(data);
  } catch (err) {
    if (my === seq) clear(root).append(errorBox("Não foi possível calcular a previsão.", err, load));
  }
}

filters.init().then(load, (err) => clear(root).append(errorBox("Não foi possível carregar os filtros.", err, () => location.reload())));
window.addEventListener("filters:changed", load);

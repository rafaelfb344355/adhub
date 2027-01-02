import { api } from "../api.js";
import { chartCard, dataTable, FORECAST_BAND, forecastChart, METRIC_COLORS, OTHER, platformColor } from "../charts.js";
import { clear, el } from "../dom.js";
import { GlobalFilters } from "../filters.js";
import { count, date as fmtDate, KPI_DEFS, money, moneyCompact, num, pct, roas, verdict } from "../format.js";
import { alertBox, demoBanner, emptyState, icon, noResults, skeleton, toast } from "../ui.js";

const root = document.getElementById("page");
// Sem histórico o detector não roda: "nenhuma anomalia" seria um falso "está tudo bem".
const anomaliesNotChecked = (ins) => `Não foi possível verificar anomalias neste período. ${ins.anomaly_message || ""} Amplie o período.`;
// Com poucas campanhas ou poucos dias não há comparação: "nenhuma está abaixo" também seria falso.
const noRecommendation = (ins) => `${ins.classification_message ? `Sem recomendação prioritária para este recorte. ${ins.classification_message}`
  : "Nenhuma recomendação prioritária para este recorte: nenhuma campanha está muito abaixo das demais."} ${
  ins.anomaly_status === "ok" ? "Não há anomalias negativas recentes." : anomaliesNotChecked(ins)}`;
const canImport = document.body.dataset.canImport === "true";
const MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const monthLabel = (ym) => { const [y, m] = ym.split("-"); return `${MONTHS[Number(m) - 1]}/${y.slice(2)}`; };
const KPI_ICONS = { ad_spend: "wallet", revenue: "banknote", roas: "gauge", cpa: "target", ctr: "mouse-pointer-click" };
let filters;
let seq = 0;
let firstLoad = true;

// --------------------------------------------------------------------------- //
// Bloco 1: AI Insights
// --------------------------------------------------------------------------- //
function aiCard(ins) {
  const head = el("div", { class: "ai-head" },
    el("span", { class: "ai-badge" }, icon("sparkles")),
    el("div", {}, el("p", { class: "ai-label", text: "O que fazer agora" }),
      el("p", { class: "ai-source", text: ins?.narrative?.text ? "Redigido por IA a partir dos modelos do AdHub" : (ins?.source || "Modelos do AdHub aplicados aos seus dados") })));
  if (!ins || ins.status !== "ok" || !ins.top) {
    return el("section", { class: "ai-card" }, head,
      el("p", { class: "ai-text", text: ins?.status === "ok" ? noRecommendation(ins)
        : "Não foi possível gerar recomendações para este recorte." }));
  }
  const t = ins.top;
  const facts = el("div", { class: "ai-facts" },
    el("div", { class: "ai-fact" }, el("p", { class: "k", text: t.indicator.label }), el("p", { class: "v", text: t.indicator.value })),
    el("div", { class: "ai-fact" }, el("p", { class: "k", text: "Impacto potencial" }),
      el("p", { class: `v ${t.impact.value != null ? (t.kind === "alerta" ? "negative" : "positive") : ""}`, text: t.impact.text })));
  const more = ins.recommendations.length - 1;
  return el("section", { class: "ai-card", "aria-labelledby": "ai-title" }, head,
    el("div", { class: "ai-body" },
      el("div", {},
        el("h2", { class: "ai-title", id: "ai-title", text: t.title }),
        ins.narrative?.text
          ? el("p", { class: "ai-narrative", text: ins.narrative.text })
          : el("div", { class: "ai-text" }, el("p", {}, el("strong", { text: "Situação: " }), t.problem),
              el("p", {}, el("strong", { text: "Por quê: " }), t.reason)),
        el("div", { class: "ai-action" }, icon("lightbulb"), el("span", {}, el("strong", { text: "Ação recomendada: " }), t.action)),
        t.caveat ? el("p", { class: "ai-caveat", text: t.caveat }) : null,
        el("div", { class: "ai-ask" },
          el("button", { class: "btn btn-secondary btn-sm", type: "button",
            onclick: () => window.dispatchEvent(new CustomEvent("agent:ask", { detail: { question: "Onde devo investir mais verba?" } })) },
            icon("message-square-text", "icon-sm"), "Perguntar ao AdHub AI"),
          more > 0 ? el("a", { class: "btn btn-link", href: "#oportunidades" }, `Ver mais ${more} ${more === 1 ? "recomendação" : "recomendações"}`) : null)),
      facts));
}

// --------------------------------------------------------------------------- //
// Bloco 2: KPIs
// --------------------------------------------------------------------------- //
function kpiCard(key, value, cur, cmp) {
  const def = KPI_DEFS[key];
  const isMoney = key === "ad_spend" || key === "revenue";
  const compact = isMoney && value != null && Math.abs(value) >= 1e6;
  const change = cmp?.change_pct?.[key];
  let delta = el("span", { class: "delta-note", text: "Sem período anterior para comparar" });
  if (change != null) {
    const flat = Math.abs(change) < 0.05;
    const up = change > 0;
    const word = verdict(change, def.higherIsBetter);
    const tone = { melhorou: "good", piorou: "bad" }[word] || "neutral";
    delta = el("div", { class: "kpi-delta-row" },
      el("span", { class: `delta delta-${tone}` }, icon(flat ? "minus" : up ? "trending-up" : "trending-down"),
        `${up ? "+" : ""}${num(change, 1)}%`),
      el("span", { class: "delta-note", text: [word, cmp.label].filter(Boolean).join(" · ") }));
  }
  const ic = el("span", { class: "kpi-icon" }, icon(KPI_ICONS[key], "icon-sm"));
  ic.style.color = METRIC_COLORS[key];
  return el("div", { class: "card kpi" },
    el("div", { class: "kpi-top" }, ic, def.label),
    el("p", { class: "kpi-value", text: compact ? moneyCompact(value, cur) : def.fmt(value, cur) }),
    compact ? el("p", { class: "kpi-exact", text: def.fmt(value, cur) }) : null,
    delta);
}

// --------------------------------------------------------------------------- //
// Bloco 3: receita x investimento com previsão
// --------------------------------------------------------------------------- //
function mainChart(ov, fc) {
  const cur = ov.meta.currency;
  const ok = fc?.status === "ok" || fc?.status === "partial";
  const rev = ok && fc.series.revenue?.status === "ok" ? fc.series.revenue : null;
  const sp = ok && fc.series.ad_spend?.status === "ok" ? fc.series.ad_spend : null;
  const forecast = rev && sp ? {
    labels: rev.points.map((p) => monthLabel(p.month)),
    revenue: rev.points.map((p) => ({ value: p.value, lo: p.lo80, hi: p.hi80 })),
    spend: sp.points.map((p) => ({ value: p.value })),
  } : null;
  const legend = [{ label: "Receita", color: METRIC_COLORS.revenue }, { label: "Investimento", color: METRIC_COLORS.ad_spend }];
  if (forecast) legend.push({ label: "Previsão (tracejado)", color: OTHER, shape: "dash" }, { label: "Faixa de 80% (receita)", color: FORECAST_BAND, shape: "band" });
  const card = chartCard({ title: "Receita e investimento", subtitle: `Mensal, em ${cur}${forecast ? ", com previsão dos próximos 3 meses" : ""}`,
    legend, size: "chart-tall", id: "previsao" });
  const history = { labels: ov.monthly.map((m) => m.label), revenue: ov.monthly.map((m) => m.revenue), spend: ov.monthly.map((m) => m.ad_spend) };
  forecastChart(card.chartHost, { history, forecast, yFormat: (v) => moneyCompact(v, cur), tooltipFormat: (v) => money(v, cur) });
  const rows = [...ov.monthly.map((m) => ({ label: m.label, kind: "Real", revenue: m.revenue, spend: m.ad_spend, range: "" })),
    ...(forecast ? forecast.labels.map((l, i) => ({ label: l, kind: "Previsão", revenue: forecast.revenue[i].value,
      spend: forecast.spend[i].value, range: `${money(forecast.revenue[i].lo, cur)} a ${money(forecast.revenue[i].hi, cur)}` })) : [])];
  dataTable(card.tableHost, [
    { label: "Mês", value: (r) => r.label }, { label: "Tipo", value: (r) => r.kind },
    { label: "Receita", numeric: true, value: (r) => money(r.revenue, cur) },
    { label: "Investimento", numeric: true, value: (r) => money(r.spend, cur) },
    { label: "Faixa de 80% da receita", numeric: true, value: (r) => r.range || "—" },
  ], rows);

  let note;
  if (fc === undefined) note = "Calculando a previsão…";
  else if (!fc) note = "Não foi possível calcular a previsão agora. O histórico acima continua válido.";
  else if (fc.status === "insufficient") note = fc.message;
  else if (fc.status === "empty") note = null;
  else note = [...(fc.explanation || []).slice(0, 1), ...(fc.notes || []),
    `Este gráfico usa o modelo mensal. ${document.body.dataset.core === "true" ? "Os alertas usam" : "A tela Previsões e os alertas usam"} outro modelo, dia a dia, por isso os valores do mesmo mês podem ser diferentes: compare as faixas de 80%.`].join(" ").trim();
  if (note) card.card.append(el("div", { class: "forecast-note" }, icon("chart-line", "icon-sm"), el("p", { text: note })));
  return card.card;
}

// --------------------------------------------------------------------------- //
// Bloco 4: plataformas
// --------------------------------------------------------------------------- //
function platformCards(rows, cur) {
  const real = rows.filter((r) => !r.is_other);
  const best = real.reduce((b, r) => (r.roas != null && (!b || r.roas > b.roas) ? r : b), null);
  return el("div", { class: "grid-3" }, rows.map((r) => {
    const color = r.is_other ? OTHER : platformColor(r.platform);
    const sw = el("span", { class: "swatch" }); sw.style.backgroundColor = color;
    const fill = el("div", { class: "share-fill" }); fill.style.width = `${r.spend_share || 0}%`; fill.style.backgroundColor = color;
    const retail = r.category === "retail";
    // Marketplaces leem ACoS (investimento ÷ vendas, o inverso do ROAS); as demais, CPA.
    const third = retail ? ["ACoS", r.acos == null ? "n/d" : pct(r.acos, 1)]
      : ["CPA", r.unavailable?.includes("conversions") ? "n/d" : money(r.cpa, cur, 2)];
    return el("article", { class: "card platform-card" },
      el("div", { class: "platform-head" }, el("span", { class: "platform-name" }, sw, r.is_other ? `Outras (${r.members.length})` : r.platform),
        real.length > 1 && best === r ? el("span", { class: "best-tag", text: "Melhor ROAS" }) : null),
      r.is_other ? el("p", { class: "dim small", text: r.members.join(", ") }) : null,
      el("p", { class: "platform-roas" }, roas(r.roas), el("small", { text: "ROAS" })),
      el("div", { class: "mini-stats" },
        el("div", {}, el("span", { text: "Investimento" }), el("strong", { text: moneyCompact(r.ad_spend, cur) })),
        el("div", {}, el("span", { text: "Receita" }), el("strong", { text: moneyCompact(r.revenue, cur) })),
        el("div", {}, el("span", { text: third[0] }), el("strong", { text: third[1] }))),
      el("div", { class: "share" }, el("div", { class: "share-track" }, fill),
        el("div", { class: "share-label" }, el("span", { text: "Participação no investimento" }), el("span", { text: pct(r.spend_share, 1) }))));
  }));
}

// --------------------------------------------------------------------------- //
// Bloco 5: alertas e oportunidades
// --------------------------------------------------------------------------- //
function listCard(title, sub, items, emptyText, id) {
  return el("section", { class: "card", id },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: title }), sub ? el("p", { class: "card-sub", text: sub }) : null)),
    items.length ? el("ul", { class: "list" }, items) : el("p", { class: "card-pad muted", text: emptyText }));
}

const item = (iconName, tone, title, sub, value, valueClass = "") => el("li", { class: "list-item" },
  el("span", { class: `list-icon tone-${tone}` }, icon(iconName)),
  el("div", { class: "list-main" }, el("p", { class: "list-title", text: title }), sub ? el("p", { class: "list-sub", text: sub }) : null),
  value ? el("span", { class: `list-value ${valueClass}`, text: value }) : el("span"));

function budgetPlan(ins, cur) {
  const p = ins?.budget_plan;
  if (!p || p.status === "empty") return null;
  const head = (sub) => el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Plano de verba" }), el("p", { class: "card-sub", text: sub })));
  if (p.status !== "ok") return el("section", { class: "card", id: "plano" }, head("Como dividir o mesmo orçamento entre as campanhas"), el("p", { class: "card-pad muted", text: p.message }));
  const host = el("div");
  dataTable(host, [
    { label: "Campanha", value: (r) => r.campaign },
    { label: `Verba em ${p.days} dias`, numeric: true, value: (r) => money(r.spend, cur) },
    { label: "Sugerida", numeric: true, value: (r) => money(r.suggested, cur) },
    { label: "Mudança", numeric: true, value: (r) => (Math.abs(r.change_pct) < 2 ? "manter" : `${r.change_pct > 0 ? "+" : ""}${num(r.change_pct, 0)}%`) },
    { label: "ROAS médio", numeric: true, value: (r) => roas(r.roas) },
    { label: `Retorno de mais ${money(1, cur)} (${p.basis})`, numeric: true, value: (r) => money(r.marginal_return, cur, 2) },
  ], p.rows);
  return el("section", { class: "card", id: "plano" },
    head(`Mesmo total de ${money(p.total_spend, cur)}: ganho estimado de ${money(p.gain, cur)} de ${p.basis} em ${p.days} dias (faixa de 80%: ${money(p.gain_low, cur)} a ${money(p.gain_high, cur)})`),
    host,
    p.new_customers_note ? el("p", { class: "card-pad", text: p.new_customers_note }) : null,
    el("p", { class: "card-pad method-note", text: `${p.method} Cada campanha muda no máximo ${num(p.max_change_pct, 0)}% por vez. Para quem está na classe Pausar, pausar é o destino e este plano é o primeiro passo.`
      + (p.history_end ? ` Calculado com o histórico até ${fmtDate(p.history_end)}.` : "")
      + (p.left_out ? ` ${p.left_out === 1 ? "1 campanha com poucas conversões ficou" : `${num(p.left_out)} campanhas com poucas conversões ficaram`} fora.` : "")
      + " É uma estimativa a partir do histórico, não de um experimento." }));
}

function alertsBlock(ins, cur) {
  if (!ins || ins.status !== "ok") return null;
  const rule = ins.ranking_min_spend != null ? `Com investimento a partir de ${money(ins.ranking_min_spend, cur)}` : null;
  const best = ins.best_campaigns.map((c) => item("award", "success", c.campaign, `${money(c.ad_spend, cur)} investidos · CPA ${money(c.cpa, cur, 2)}`, roas(c.roas), "text-success"));
  const worst = ins.worst_campaigns.map((c) => item("trending-down", "error", c.campaign, `${money(c.ad_spend, cur)} investidos · CPA ${money(c.cpa, cur, 2)}`, roas(c.roas), "text-error"));
  const anomalies = ins.anomalies.map((a) => item("triangle-alert", "warning", `${a.metric_label} em ${a.kind} · ${a.scope}`,
    `${a.period.label} · esperado ${fmtMetric(a.metric, a.expected, cur)}`, `${a.change_pct > 0 ? "+" : ""}${num(a.change_pct, 0)}%`, "text-error"));
  const opps = ins.recommendations.slice(1).map((r) => item(r.kind === "alerta" ? "triangle-alert" : "zap", r.kind === "alerta" ? "warning" : "purple",
    r.title, r.action, r.impact.value == null ? null : r.kind === "alerta" ? `−${moneyCompact(r.impact.value, cur)}` : `+${moneyCompact(r.impact.value, cur)}`,
    r.kind === "alerta" ? "text-error" : "text-success"));
  const peaks = (ins.anomaly_seasonal || []).slice(0, 2).map((e) => el("li", { class: "list-item" },
    el("span", { class: "list-icon tone-success" }, icon("trending-up")),
    el("div", { class: "list-main" }, el("p", { class: "list-title" }, e.count === 1 ? "1 alta esperada nesta época" : `${num(e.count)} altas esperadas nesta época`),
      el("p", { class: "list-sub", text: `Receita ou investimento acima do normal, a última na ${e.label}` })),
    el("span", { class: "badge badge-muted" }, `Data forte: ${e.event}`)));
  const checked = ins.anomaly_status === "ok";
  const gran = checked ? `Detecção ${ins.anomaly_granularity}; ${num(ins.anomaly_total)} anomalias no total` : null;
  return el("section", { class: "grid-2", id: "alertas" },
    listCard("Melhores campanhas", rule && `${rule} e ROAS acima da média`, best, "Poucas campanhas com investimento relevante para montar um ranking."),
    listCard("Campanhas com baixo desempenho", rule && `${rule} e ROAS abaixo da média`, worst, best.length ? "Nenhuma campanha com investimento relevante está abaixo da média." : "Poucas campanhas com investimento relevante para montar um ranking."),
    listCard("Anomalias", gran, [...anomalies, ...peaks], checked ? "Nenhuma anomalia negativa no recorte." : anomaliesNotChecked(ins)),
    listCard("Oportunidades de otimização", ins.recommendations.slice(1).some((r) => r.impact.value != null) ? "Ordenadas pelo impacto estimado" : null, opps, "Nenhuma outra oportunidade identificada.", "oportunidades"));
}

const fmtMetric = (m, v, cur) => (m === "roas" ? roas(v) : m === "ctr" ? pct(v) : m === "cpa" ? money(v, cur, 2) : money(v, cur));

// --------------------------------------------------------------------------- //
// Montagem
// --------------------------------------------------------------------------- //
function renderEmpty(meta) {
  if (!meta.has_any_data) {
    root.append(emptyState({ iconName: "cloud-upload", title: "Ainda não há dados para mostrar",
      text: "Importe um arquivo de campanhas de Meta, Google, TikTok ou marketplaces para ver indicadores, previsões e recomendações.",
      actions: canImport ? [el("a", { class: "btn btn-primary", href: "/importacao" }, icon("upload", "icon-sm"), "Importar arquivo"),
        el("button", { class: "btn btn-secondary", type: "button", onclick: loadDemo }, "Usar dados de demonstração")]
        : [el("p", { class: "muted", text: "Peça a um administrador ou analista para importar os dados." })] }));
  } else {
    root.append(noResults(() => filters.reset()));
  }
}

async function loadDemo(e) {
  e.currentTarget.disabled = true;
  try { await api("/api/imports/demo", { method: "POST" }); toast("Dados de demonstração carregados."); location.reload(); }
  catch (err) { toast(err.message, "error"); e.currentTarget.disabled = false; }
}

function render(ov, ins, fc) {
  clear(root);
  const m = ov.meta;
  if (m.is_demo) root.append(demoBanner());
  if (ov.empty) { renderEmpty(m); return; }
  for (const n of m.notes) root.append(alertBox("warning", "Atenção:", n));
  const cur = m.currency;
  root.append(...[
    el("section", { class: "kpis", "aria-label": "Indicadores principais" },
      ["ad_spend", "revenue", "roas", "cpa", "ctr"].map((k) => kpiCard(k, ov.kpis[k], cur, ov.comparison))),
    el("p", { class: "scope-line", text: `${fmtDate(m.period.start)} a ${fmtDate(m.period.end)} · ${count(ov.kpis.rows, "registro", "registros")}` }),
    ins === undefined ? skeleton("sk-ai")[0] : aiCard(ins),
    mainChart(ov, fc),
    el("div", { class: "section-title" }, el("div", {}, el("h2", { text: "Performance por plataforma" }),
      el("p", { text: "ROAS, investimento e participação de cada canal no recorte" }))),
    platformCards(ov.by_platform, cur),
    m.attribution_note ? el("p", { class: "method-note", text: m.attribution_note }) : null,
    el("div", { class: "section-title" }, el("div", {}, el("h2", { text: "Alertas e oportunidades" }),
      el("p", { text: "Rankings, anomalias detectadas e recomendações dos modelos" }))),
  ].filter(Boolean));
  const alerts = alertsBlock(ins, cur);
  const plan = budgetPlan(ins, cur);
  if (plan) root.append(plan);
  if (alerts) root.append(alerts);
  else if (ins === undefined) root.append(skeleton("sk-chart")[0]);
  else root.append(alertBox("error", "Não foi possível calcular alertas e oportunidades agora.", "Os indicadores acima continuam válidos."));
  if (location.hash && ins) document.querySelector(location.hash)?.scrollIntoView();
}

async function load() {
  const my = ++seq;
  if (!firstLoad) root.classList.add("is-loading");   // na primeira vez, o esqueleto já veio no HTML
  const qs = filters.query();
  const q = qs ? "?" + qs : "";
  try {
    const ov = await api("/api/dashboard/overview" + q);
    if (my !== seq) return;
    root.classList.remove("is-loading");
    if (ov.empty) { render(ov); return; }
    render(ov, undefined, undefined);              // números primeiro; modelos em seguida
    const [ins, fc] = await Promise.all([api("/api/ml/insights" + q).catch(() => null), api("/api/ml/forecast" + q).catch(() => null)]);
    if (my === seq) render(ov, ins, fc);
  } catch (err) {
    if (my !== seq) return;
    clear(root).append(alertBox("error", "Não foi possível carregar o dashboard.", err.message),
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

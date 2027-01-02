// Relatório do recorte atual em layout de papel: tabelas e barras em HTML (imprimem bem
// em qualquer impressora). "Salvar em PDF" usa a impressão do navegador.
import { api } from "../api.js";
import { clear, el } from "../dom.js";
import { GlobalFilters } from "../filters.js";
import { date as fmtDate, money, num, pct, roas } from "../format.js";
import { alertBox, icon } from "../ui.js";
import { OTHER, paperColor } from "../charts.js";

const root = document.getElementById("page");
const wsName = document.body.dataset.workspaceName || "";
const filters = new GlobalFilters();
let seq = 0;

const section = (title, ...children) => el("section", { class: "rp-section" }, el("h2", { text: title }), ...children);
const table = (head, rows) => el("table", { class: "rp-table" },
  el("thead", {}, el("tr", {}, head.map((h, i) => el("th", { class: i ? "num" : "", text: h })))),
  el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c, i) => el("td", { class: i ? "num" : "" }, c))))));

const goalFmt = (metric, v, cur) => (v == null ? "—" : metric === "roas_min" ? roas(v) : ["acos_max", "roi_min"].includes(metric) ? pct(v, 1)
  : money(v, cur, ["cpa_max", "cac_max"].includes(metric) ? 2 : 0));

function filterLabel(f) {
  const parts = [];
  for (const [k, label] of [["platform", "Plataforma"], ["campaign_type", "Tipo"], ["country", "País"], ["industry", "Setor"]]) {
    if (f[k]?.length) parts.push(`${label}: ${f[k].join(", ")}`);
  }
  if (parts.length) return parts.join(" · ");
  return f.start || f.end ? "Todas as plataformas" : "Sem filtros (todos os dados do workspace)";
}

function render(ov, ins, goals) {
  const m = ov.meta;
  const cur = m.currency;
  const k = ov.kpis;
  const bar = (share, color) => { const f = el("span", { class: "rp-bar-fill" }); f.style.width = `${share || 0}%`; f.style.backgroundColor = color; return el("span", { class: "rp-bar" }, f); };
  const paper = el("article", { class: "rp-paper" },
    el("header", { class: "rp-head" },
      el("div", {}, el("p", { class: "rp-kicker", text: "AdHub · Relatório de performance" }), el("h1", { text: wsName }),
        el("p", { class: "rp-meta", text: `${fmtDate(m.period.start)} a ${fmtDate(m.period.end)} · ${filterLabel(m.filters)} · valores em ${cur}` })),
      el("p", { class: "rp-meta", text: `Gerado em ${new Date().toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" })}` })),
    m.is_demo ? el("p", { class: "rp-flag", text: "Dados de demonstração: conjunto sintético, não representa uma conta real." }) : null,
    section("Indicadores", el("div", { class: "rp-kpis" },
      [["Investimento", money(k.ad_spend, cur)], ["Receita", money(k.revenue, cur)], ["ROAS", roas(k.roas)], ["CPA", money(k.cpa, cur, 2)],
        ["CTR", pct(k.ctr)], ["ACoS", pct(k.acos, 1)], ["Conversões", num(k.conversions)], ["Registros", num(k.rows)]]
        .map(([l, v]) => el("div", { class: "rp-kpi" }, el("span", { text: l }), el("strong", { text: v })))),
      ov.comparison ? el("p", { class: "rp-note", text: `Comparação ${ov.comparison.label}: investimento ${pct(ov.comparison.change_pct.ad_spend, 1)}, receita ${pct(ov.comparison.change_pct.revenue, 1)}, ROAS ${pct(ov.comparison.change_pct.roas, 1)}.` }) : null),
    section("Por plataforma", table(["Plataforma", "Investimento", "Participação", "Receita", "ROAS", "CPA / ACoS"],
      ov.by_platform.map((r) => [
        el("span", { class: "rp-plat" }, bar(100, r.is_other ? OTHER : paperColor(r.platform)), r.is_other ? `Outras (${r.members.join(", ")})` : r.platform),
        money(r.ad_spend, cur), el("span", { class: "rp-share" }, bar(r.spend_share, r.is_other ? OTHER : paperColor(r.platform)), pct(r.spend_share, 1)),
        money(r.revenue, cur), roas(r.roas), r.category === "retail" ? `${pct(r.acos, 1)} ACoS` : money(r.cpa, cur, 2)])),
      m.attribution_note ? el("p", { class: "rp-note", text: m.attribution_note }) : null),
    section("Evolução mensal", table(["Mês", "Investimento", "Receita", "ROAS", "Conversões"],
      ov.monthly.map((r) => [r.label, money(r.ad_spend, cur), money(r.revenue, cur), roas(r.roas), num(r.conversions)]))),
    ins?.recommendations?.length ? section("Recomendações", el("ol", { class: "rp-list" }, ins.recommendations.slice(0, 5).map((r) =>
      el("li", {}, el("strong", { text: r.title }), el("p", { text: `${r.problem} ${r.action}` }),
        r.impact?.value != null || r.caveat ? el("p", { class: "rp-note", text: `${r.impact?.value != null ? `Impacto estimado: ${r.impact.text}. ` : ""}${r.caveat || ""}` }) : null)))) : null,
    ins?.anomalies?.length ? section("Anomalias", table(["Anomalia", "Período", "Variação vs. esperado"],
      ins.anomalies.map((a) => [`${a.metric_label} em ${a.kind} · ${a.scope}`, a.period.label, `${a.change_pct > 0 ? "+" : ""}${pct(a.change_pct, 0)}`]))) : null,
    goals?.items?.length ? section(`Metas (${goals.period?.label || "—"})`, table(["Meta", "Alvo", "Realizado", "Situação"],
      goals.items.map((i) => [`${i.metric_label} · ${i.scope}`, goalFmt(i.metric, i.value, goals.base_currency), goalFmt(i.metric, i.actual, goals.currency || goals.base_currency),
        { ok: "Dentro da meta", breach: "Fora da meta", no_data: "Sem comparação" }[i.status]]))) : null,
    m.notes.length ? section("Observações", el("ul", { class: "rp-list" }, m.notes.map((n) => el("li", { text: n })))) : null,
    el("footer", { class: "rp-foot", text: "Métricas calculadas pelo AdHub a partir dos dados importados. Recomendações e alertas vêm dos modelos do AdHub e devem ser revisados antes de qualquer decisão." }));
  clear(root).append(
    el("div", { class: "rp-actions no-print" },
      el("p", { class: "muted", text: "O relatório usa os filtros do topo. Para PDF, escolha \"Salvar como PDF\" na janela de impressão." }),
      el("button", { class: "btn btn-primary", type: "button", onclick: () => window.print() }, icon("download", "icon-sm"), "Imprimir / salvar em PDF")),
    paper);
}

async function load() {
  const my = ++seq;
  clear(root).append(alertBox("info", "Montando o relatório…", ""));
  const qs = filters.query();
  try {
    const [ov, ins, goals] = await Promise.all([api(`/api/dashboard/overview${qs ? "?" + qs : ""}`),
      api(`/api/ml/insights${qs ? "?" + qs : ""}`).catch(() => null), api("/api/goals").catch(() => null)]);
    if (my !== seq) return;
    if (ov.empty) { clear(root).append(alertBox("info", "Sem dados no recorte.", "Importe dados ou ajuste os filtros.")); return; }
    render(ov, ins, goals);
  } catch (err) {
    if (my === seq) clear(root).append(alertBox("error", "Não foi possível montar o relatório.", err.message));
  }
}

filters.init().then(load, (err) => clear(root).append(alertBox("error", "Não foi possível carregar os filtros.", err.message)));
window.addEventListener("filters:changed", load);

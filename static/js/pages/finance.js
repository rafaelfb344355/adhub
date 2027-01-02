// Rentabilidade: resultado sobre a mídia, ROI, ROAS, CPA, CAC, ticket médio, lucro e margem.
import { api } from "../api.js";
import { clear, el } from "../dom.js";
import { GlobalFilters } from "../filters.js";
import { date as fmtDate, money, moneyCompact, num, pct, roas, verdict } from "../format.js";
import { demoBanner, errorBox, noData, noResults, skeleton } from "../ui.js";

const root = document.getElementById("page");
const filters = new GlobalFilters();
const GROUPS = { platform: "Plataforma", campaign: "Campanha", product: "Produto", country: "País", industry: "Setor", campaign_type: "Tipo de campanha" };
let group = sessionStorage.getItem("adhub:fin-group") || "platform";
let seq = 0;

// Para custos, subir é ruim: a cor da variação segue o sentido "bom".
const CARDS = [
  ["revenue", "Receita", (v, c) => moneyCompact(v, c), true],
  ["ad_spend", "Investimento em mídia", (v, c) => moneyCompact(v, c), null],
  ["media_result", "Resultado sobre a mídia", (v, c) => moneyCompact(v, c), true, "Receita − investimento. Não é lucro."],
  ["media_roi_pct", "ROI de mídia", (v) => pct(v, 1), true, "(Receita − investimento) ÷ investimento."],
  ["roas", "ROAS", (v) => roas(v), true],
  ["cpa", "CPA", (v, c) => money(v, c, 2), false],
  ["cac", "CAC", (v, c) => money(v, c, 2), false, "Investimento ÷ novos clientes."],
  ["avg_ticket", "Ticket médio", (v, c) => money(v, c, 2), true, "Receita ÷ conversões."],
  ["gross_profit", "Lucro bruto", (v, c) => moneyCompact(v, c), true, "Receita − custo dos produtos."],
  ["gross_margin_pct", "Margem bruta", (v) => pct(v, 1), true],
  ["after_media", "Sobra depois da mídia", (v, c) => moneyCompact(v, c), true, "Receita − custo dos produtos − anúncios. Antes de taxas, frete e impostos."],
  ["breakeven_roas", "ROAS de equilíbrio", (v) => roas(v), false, "ROAS mínimo para a margem dos produtos pagar o anúncio."],
  ["net_profit", "Lucro líquido estimado", (v, c) => moneyCompact(v, c), true, "Receita − custos dos produtos − outros custos − mídia."],
  ["net_margin_pct", "Margem líquida", (v) => pct(v, 1), true],
];

function kpis(s) {
  const cur = s.meta.currency;
  return el("div", { class: "mini-grid fin-grid" }, CARDS.map(([k, label, fmt, goodUp, hint]) => {
    const v = s.current[k];
    const ch = s.comparison?.change_pct?.[k];
    const word = verdict(ch, goodUp);
    const tone = { melhorou: "is-up", piorou: "is-down" }[word] || "";
    return el("div", { class: "mini-kpi", title: hint || "" }, el("span", { text: label }),
      el("strong", { text: v == null ? "n/d" : fmt(v, cur) }),
      el("small", { class: `kpi-delta ${tone}`, text: ch == null ? (v == null ? "sem dados para calcular" : "sem comparação") : [`${ch >= 0 ? "+" : ""}${pct(ch, 1)}`, word, s.comparison.label || "vs. anterior"].filter(Boolean).join(" · ") }));
  }));
}

function groupTable(b, cur) {
  const tabs = el("div", { class: "tabs", role: "group", "aria-label": "Agrupar por" }, Object.entries(GROUPS).map(([k, l]) =>
    el("button", { type: "button", class: "tab", "aria-pressed": String(k === group),
      onclick: () => { group = k; sessionStorage.setItem("adhub:fin-group", k); loadGroup(); } }, l)));
  const head = [GROUPS[group], "Investimento", "Receita", "Resultado mídia", "ROI mídia", "ROAS", "ROAS de equilíbrio", "Sobra depois da mídia", "CPA", "Ticket", "Margem bruta"];
  const body = b.rows.map((r) => el("tr", {}, el("td", { class: "seg-cell", text: r.key }),
    el("td", { class: "num", text: money(r.ad_spend, cur) }), el("td", { class: "num", text: money(r.revenue, cur) }),
    el("td", { class: `num ${r.media_result < 0 ? "neg" : ""}`, text: money(r.media_result, cur) }),
    el("td", { class: `num ${r.media_roi_pct < 0 ? "neg" : ""}`, text: pct(r.media_roi_pct, 1) }), el("td", { class: "num", text: roas(r.roas) }),
    el("td", { class: "num", text: r.breakeven_roas == null ? "n/d" : roas(r.breakeven_roas) }),
    el("td", { class: `num ${r.after_media < 0 ? "neg" : ""}`, text: r.after_media == null ? "n/d" : money(r.after_media, cur) }),
    el("td", { class: "num", text: money(r.cpa, cur, 2) }), el("td", { class: "num", text: money(r.avg_ticket, cur, 2) }),
    el("td", { class: "num", text: r.gross_margin_pct == null ? "n/d" : pct(r.gross_margin_pct, 1) })));
  return el("section", { class: "card", id: "fin-group" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: `Rentabilidade por ${GROUPS[group].toLowerCase()}` }),
      el("p", { class: "card-sub", text: `${b.period ? `${b.period.label} (${fmtDate(b.period.start)} a ${fmtDate(b.period.end)}). ` : ""}Ordenado por investimento. Em vermelho: a receita não cobriu o anúncio (resultado e ROI de mídia) ou a margem dos produtos não cobriu o anúncio (sobra).` })), tabs),
    b.message ? el("p", { class: "card-pad muted", text: b.message })
      : el("div", { class: "table-scroll" }, el("table", { class: "table" },
        el("thead", {}, el("tr", {}, head.map((h, i) => el("th", { class: i ? "num" : "", text: h })))), el("tbody", {}, body))),
    b.note ? el("p", { class: "card-pad method-note", text: b.note }) : null);
}

async function loadGroup() {
  const host = document.getElementById("fin-group");
  const qs = filters.query();
  try {
    const b = await api(`/api/finance/breakdown?group_by=${group}${qs ? "&" + qs : ""}`);
    host.replaceWith(groupTable(b, b.meta.currency));
  } catch (err) {
    const box = errorBox("Não foi possível agrupar.", err, loadGroup);
    box.id = "fin-group";                           // a nova tentativa troca este aviso pela tabela
    host.replaceWith(box);
  }
}

async function load() {
  const my = ++seq;
  clear(root).append(...skeleton("sk-chart", "sk-chart"));
  const qs = filters.query();
  try {
    const [s, b] = await Promise.all([api(`/api/finance/summary${qs ? "?" + qs : ""}`),
      api(`/api/finance/breakdown?group_by=${group}${qs ? "&" + qs : ""}`)]);
    if (my !== seq) return;
    if (s.current.revenue == null && s.current.ad_spend == null) {
      clear(root).append(filters.hasData() ? noResults(() => filters.reset())
        : noData({ iconName: "wallet", text: "Importe seus dados para ver o resultado e o ROI de mídia, e a sobra depois do custo do produto." })); return;
    }
    const period = s.current.period ? `${s.current.period.label} (${fmtDate(s.current.period.start)} a ${fmtDate(s.current.period.end)})` : "período dos filtros";
    clear(root).append(...[
      s.meta.is_demo ? demoBanner() : null,
      el("section", { class: "card" },
        el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Indicadores financeiros" }),
          el("p", { class: "card-sub", text: `${period}${s.comparison?.period ? ` · comparado a ${fmtDate(s.comparison.period.start)} a ${fmtDate(s.comparison.period.end)}` : ""} · valores em ${s.meta.currency}` }))),
        el("div", { class: "card-pad" }, kpis(s))),
      groupTable(b, b.meta.currency),
      ...s.notes.map((n) => el("p", { class: "method-note", text: n })),
    ].filter(Boolean));
  } catch (err) {
    if (my === seq) clear(root).append(errorBox("Não foi possível carregar a rentabilidade.", err, load));
  }
}

filters.init().then(load, (err) => clear(root).append(errorBox("Não foi possível carregar os filtros.", err, () => location.reload())));
window.addEventListener("filters:changed", load);

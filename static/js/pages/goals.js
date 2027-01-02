// Metas e orçamento: situação no último mês completo e cadastro (proprietário/administrador).
import { api } from "../api.js";
import { clear, el } from "../dom.js";
import { money, num, pct, roas } from "../format.js";
import { alertBox, demoBanner, fieldError, icon, toast } from "../ui.js";

const root = document.getElementById("page");
const STATUS = { ok: ["badge-success", "circle-check", "Dentro da meta"], breach: ["badge-error", "triangle-alert", "Fora da meta"],
  no_data: ["badge-muted", "info", "Sem comparação"] };

function fmt(metric, v, cur) {
  if (v == null) return "—";
  if (metric === "roas_min") return roas(v);
  if (metric === "acos_max" || metric === "roi_min") return pct(v, 1);
  return money(v, cur, metric === "cpa_max" || metric === "cac_max" ? 2 : 0);
}

function statusTable(data) {
  if (!data.goals.length) return null;
  if (data.message) return alertBox("info", data.message);
  const cur = data.currency || data.base_currency;
  const rows = data.items.map((i) => {
    const [cls, ic, txt] = STATUS[i.status];
    return el("tr", {},
      el("td", {}, el("strong", { text: i.metric_label }), el("div", { class: "dim small", text: i.scope })),
      el("td", { class: "num", text: fmt(i.metric, i.value, data.base_currency) }),
      el("td", { class: "num", text: fmt(i.metric, i.actual, cur) }),
      el("td", {}, el("span", { class: `badge ${cls}` }, icon(ic), txt),
        i.used_pct != null ? el("div", { class: "dim small", text: `${num(i.used_pct, 0)}% do orçamento usado` }) : null,
        i.reason ? el("div", { class: "dim small", text: i.reason }) : null),
      el("td", { class: "num row-actions" }, data.can_edit ? el("button", { class: "btn btn-ghost btn-sm", type: "button",
        "aria-label": `Excluir meta ${i.metric_label} ${i.scope}`, onclick: async () => {
          try { render(await api(`/api/goals/${i.id}`, { method: "DELETE" }), data); toast("Meta excluída."); window.dispatchEvent(new Event("alerts:changed")); }
          catch (err) { toast(err.message, "error"); }
        } }, icon("trash-2", "icon-sm")) : null));
  });
  return el("section", { class: "card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: `Situação em ${data.period?.label || "—"}` }),
      el("p", { class: "card-sub", text: data.breaches ? `${data.breaches} ${data.breaches === 1 ? "meta fora" : "metas fora"} da faixa no último mês completo dos dados.` : "Todas as metas comparáveis estão dentro da faixa no último mês completo dos dados." }))),
    el("div", { class: "table-scroll" }, el("table", { class: "table" },
      el("thead", {}, el("tr", {}, ["Meta", "Alvo", "Realizado", "Situação", ""].map((h, k) => el("th", { class: k === 1 || k === 2 ? "num" : "", text: h })))),
      el("tbody", {}, rows))));
}

function form(data, extra) {
  if (!data.can_edit) return el("p", { class: "method-note", text: "Só proprietário ou administrador do workspace podem definir metas." });
  const metric = el("select", { id: "goal-metric" }, Object.entries(extra.labels).map(([v, l]) => el("option", { value: v }, l)));
  const platform = el("select", { id: "goal-platform" }, el("option", { value: "" }, "Todas as plataformas"),
    extra.platforms.map((p) => el("option", { value: p }, p)));
  const value = el("input", { id: "goal-value", inputmode: "decimal", required: true, placeholder: "Ex.: 3,5" });
  const hint = el("span");
  const sync = () => {
    hint.textContent = { roas_min: "Receita ÷ investimento. Ex.: 3,5 = R$ 3,50 por real investido.",
      cpa_max: `Custo por conversão, em ${data.base_currency}.`, acos_max: "Investimento ÷ vendas, em %. É o inverso do ROAS.",
      budget_monthly: `Investimento máximo no mês, em ${data.base_currency}.`,
      roi_min: "(Receita − investimento) ÷ investimento, em %. Ex.: 200 = a receita é 3x o investimento.",
      cac_max: `Investimento ÷ novos clientes, em ${data.base_currency}. Exige a coluna de novos clientes.` }[metric.value];
  };
  metric.addEventListener("change", sync); sync();
  return el("section", { class: "card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Nova meta" }),
      el("p", { class: "card-sub", text: "Uma meta por tipo e plataforma; salvar de novo substitui o valor." }))),
    el("form", { class: "ws-form card-pad", onsubmit: async (e) => {
      e.preventDefault();
      try {
        const r = await api("/api/goals", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ metric: metric.value, platform: platform.value || null, value: value.value }) });
        value.value = ""; render(r, extra); toast("Meta salva."); window.dispatchEvent(new Event("alerts:changed"));
      } catch (err) { if (err.status === 400) fieldError(value, err.message); else toast(err.message, "error"); }
    } }, el("div", { class: "field" }, el("label", { for: "goal-metric", text: "Tipo" }), metric),
      el("div", { class: "field" }, el("label", { for: "goal-platform", text: "Plataforma" }), platform),
      el("div", { class: "field" }, el("label", { for: "goal-value", text: "Valor" }), value),
      el("button", { class: "btn btn-primary", type: "submit" }, icon("target", "icon-sm"), "Salvar meta")),
    el("p", { class: "card-pad dim small goal-hint" }, hint));
}

function render(data, extra) {
  const info = { ...extra, ...data, can_edit: extra.can_edit, platforms: extra.platforms, labels: extra.labels };
  clear(root).append(...[
    document.body.dataset.demo === "true" ? demoBanner() : null,
    !data.goals.length ? alertBox("info", "Nenhuma meta definida.", "Defina ROAS mínimo, CPA ou ACoS máximo e orçamento mensal, no geral ou por plataforma. O sino do topo avisa quando uma meta sair da faixa.") : null,
    statusTable(info), form(info, extra),
    el("p", { class: "method-note", text: "As metas são avaliadas no último mês completo dos dados importados, na moeda principal do workspace." }),
  ].filter(Boolean));
}

async function load() {
  try {
    const data = await api("/api/goals");
    render(data, { can_edit: data.can_edit, platforms: data.platforms, labels: data.labels });
  } catch (err) {
    clear(root).append(alertBox("error", "Não foi possível carregar as metas.", err.message));
  }
}
load();

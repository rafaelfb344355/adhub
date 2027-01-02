// Alertas: problemas e riscos, oportunidades, histórico e regras do workspace.
import { api } from "../api.js";
import { clear, el } from "../dom.js";
import { count, dateTime, goalValue, money, num, pct } from "../format.js";
import { alertBox, demoBanner, errorBox, icon, noData, skeleton, toast } from "../ui.js";

const root = document.getElementById("page");
const TABS = { problems: "Problemas e riscos", opportunities: "Oportunidades", history: "Histórico", settings: "Regras" };
const PRIO = { critical: "badge-error", high: "badge-error", medium: "badge-warning", low: "badge-muted" };
const CONF = { alta: "badge-success", média: "badge-warning", baixa: "badge-muted" };
const PCT_METRICS = new Set(["roi", "media_roi_pct", "ad_spend_change"]);
let tab = location.hash.replace("#", "") in TABS ? location.hash.replace("#", "") : "problems";
let seq = 0;
let counts = { problem: 0, risk: 0, opportunity: 0 };

function value(a, v) {
  if (v == null) return "—";
  if (a.category === "goal_breach") return goalValue(a.metric, v, a.currency);
  if (a.metric === "roas") return `${num(v, 2)}x`;
  if (a.metric === "roi" || a.category === "spend_up_no_revenue") return pct(v, 1);
  if (["conversions", "new_customers"].includes(a.metric)) return num(v);
  if (["revenue", "ad_spend", "cpa", "cac", "cpc"].includes(a.metric)) return money(v, a.currency, ["cpa", "cac", "cpc"].includes(a.metric) ? 2 : 0);
  if (["ctr", "conv_rate"].includes(a.metric)) return pct(v, 2);
  return num(v, 2);
}

const br = (iso) => iso.split("-").reverse().join("/");
const capital = (s) => (s ? s[0].toUpperCase() + s.slice(1) : "");

// A mesma campanha pode ter vários alertas sobre o mesmo dinheiro: somar os impactos contaria duas vezes.
function overlapNote(alerts) {
  const byEntity = {};
  for (const a of alerts) if (a.entity_type === "campaign" && a.impact != null) byEntity[a.entity] = (byEntity[a.entity] || 0) + 1;
  const repeated = Object.entries(byEntity).filter(([, n]) => n > 1).map(([name, n]) => `${name} (${n})`);
  return repeated.length ? alertBox("info", "Os valores se sobrepõem, não some.", `Campanhas com mais de um alerta sobre o mesmo dinheiro: ${repeated.join(", ")}.`) : null;
}

function alertCard(a, reload) {
  const kindLabel = { problem: "Problema", risk: "Risco (projeção)", opportunity: "Oportunidade" }[a.kind];
  const impactTone = a.impact == null ? "" : a.impact < 0 ? "neg" : "pos";
  return el("article", { class: `card alert-card kind-${a.kind}` },
    el("header", { class: "alert-head" },
      el("div", { class: "alert-tags" },
        el("span", { class: `badge ${a.kind === "opportunity" ? "badge-success" : a.kind === "risk" ? "badge-warning" : "badge-error"}` }, kindLabel),
        el("span", { class: `badge ${PRIO[a.priority] || "badge-muted"}` }, `Prioridade ${a.priority_label.toLowerCase()}`),
        a.confidence ? el("span", { class: `badge ${CONF[a.confidence] || "badge-muted"}` }, `Confiança ${a.confidence}`) : null,
        el("span", { class: "dim small", text: a.category_label })),
      el("span", { class: "dim small", text: a.status === "open" ? `Detectado em ${dateTime(a.first_seen_at)}${a.occurrences > 1 ? ` · confirmado ${a.occurrences}x` : ""}`
        : `${a.resolution === "auto" ? "Resolvido sozinho (condição normalizada)" : "Resolvido"} em ${dateTime(a.resolved_at)}` })),
    el("h2", { class: "alert-title", text: a.title }),
    el("div", { class: "alert-metrics" },
      el("div", {}, el("span", { text: "Afetado" }), el("strong", { text: a.entity })),
      el("div", {}, el("span", { text: a.kind === "risk" ? "Previsto (próximos 30 dias)" : "Valor atual" }), el("strong", { text: value(a, a.current_value) })),
      el("div", {}, el("span", { text: capital(a.reference_label) || "Referência" }), el("strong", { text: value(a, a.reference_value) })),
      el("div", {}, el("span", { text: "Impacto estimado" }), el("strong", { class: impactTone, text: a.impact == null ? "—" : money(a.impact, a.currency) }),
        a.impact_text ? el("small", { text: a.impact_text }) : null)),
    a.evidence ? el("p", { class: "alert-evidence", text: a.evidence }) : null,
    el("p", { class: "alert-reco" }, icon("lightbulb", "icon-sm"), el("span", { text: a.recommendation })),
    el("footer", { class: "alert-foot" },
      el("span", { class: "dim small", text: a.period.start && a.category !== "goal_breach" ? (a.kind === "risk" ? `Previsão feita com os dados até ${br(a.period.end)}` : `Período avaliado: ${br(a.period.start)} a ${br(a.period.end)}`) : "" }),
      document.body.dataset.guest === "true" ? null : el("button", { class: "btn btn-ghost btn-sm", type: "button", "aria-label": `${a.status === "open" ? "Marcar como resolvido" : "Reabrir"}: ${a.title}`, onclick: async () => {
        try {
          await api(`/api/alerts/${a.id}/${a.status === "open" ? "resolve" : "reopen"}`, { method: "POST" });
          toast(a.status === "open" ? "Alerta marcado como resolvido." : "Alerta reaberto."); reload(); window.dispatchEvent(new Event("alerts:changed"));
        } catch (err) { toast(err.message, "error"); }
      } }, icon(a.status === "open" ? "check" : "rotate-ccw", "icon-sm"), a.status === "open" ? "Marcar como resolvido" : "Reabrir")));
}

function tabsBar() {
  const badge = { problems: counts.problem + counts.risk, opportunities: counts.opportunity };
  return el("div", { class: "page-tools" },
    el("div", { class: "tabs", role: "group", "aria-label": "Alertas a mostrar" }, Object.entries(TABS).map(([k, l]) => el("button", { type: "button", class: "tab",
      "aria-pressed": String(k === tab), onclick: () => { tab = k; history.replaceState(null, "", `#${k}`); load(); } },
      l, badge[k] ? el("span", { class: "count", text: String(badge[k]) }) : null))),
    document.body.dataset.guest === "true" ? null : el("button", { class: "btn btn-secondary btn-sm", type: "button", onclick: async (e) => {
      const btn = e.currentTarget;                  // depois do await, e.currentTarget já é nulo
      btn.disabled = true;
      try { const r = await api("/api/alerts/refresh", { method: "POST" }); toast(`Reavaliado: ${r.created ? count(r.created, "alerta novo", "alertas novos") : "nenhum alerta novo"}${r.auto_resolved ? `, ${count(r.auto_resolved, "resolvido sozinho", "resolvidos sozinhos")}` : ""}.`); load(); window.dispatchEvent(new Event("alerts:changed")); }
      catch (err) { toast(err.message, "error"); btn.disabled = false; }
    } }, icon("refresh-cw", "icon-sm"), "Reavaliar agora"));
}

async function settingsView() {
  const { config, can_edit } = await api("/api/alerts/settings");
  const cats = Object.values(config).filter((c) => c && c.category);
  const rows = cats.map((c) => {
    const en = el("input", { type: "checkbox", checked: c.enabled, disabled: !can_edit, "aria-label": `Ativar ${c.label}` });
    const th = c.default_threshold == null ? el("span", { class: "dim small", text: c.threshold_label })
      : el("input", { class: "input input-sm", inputmode: "decimal", value: String(c.threshold), disabled: !can_edit, "aria-label": c.threshold_label, title: c.threshold_label });
    const sev = el("select", { class: "select select-sm", disabled: !can_edit, "aria-label": "Prioridade" },
      [["low", "Baixa"], ["medium", "Média"], ["high", "Alta"], ["critical", "Crítica"]].map(([v, l]) => el("option", { value: v, selected: v === c.severity }, l)));
    const cool = el("input", { class: "input input-sm", inputmode: "numeric", value: String(c.cooldown_hours), disabled: !can_edit, "aria-label": "Cooldown em horas" });
    return { c, en, th, sev, cool, node: el("tr", {},
      el("td", {}, en), el("td", {}, el("strong", { text: c.label }), el("div", { class: "dim small", text: c.kind === "opportunity" ? "Oportunidade" : c.kind === "risk" ? "Risco" : "Problema" })),
      el("td", {}, th, c.default_threshold == null ? null : el("div", { class: "dim small", text: c.threshold_label })), el("td", {}, sev), el("td", {}, cool)) };
  });
  const win = el("select", { class: "select", disabled: !can_edit, id: "alert-window" }, [7, 14, 30].map((w) => el("option", { value: w, selected: w === config.window_days }, `${w} dias`)));
  const save = el("button", { class: "btn btn-primary", type: "button", hidden: !can_edit, onclick: async () => {
    const categories = {};
    rows.forEach((r) => {
      categories[r.c.category] = { enabled: r.en.checked, severity: r.sev.value, cooldown_hours: r.cool.value };
      if (r.th.tagName === "INPUT") categories[r.c.category].threshold = r.th.value;
    });
    try { await api("/api/alerts/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ window_days: win.value, categories }) });
      toast("Regras salvas. Os alertas serão reavaliados."); }
    catch (err) { toast(err.message, "error"); }
  } }, "Salvar regras");
  return el("section", { class: "card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Regras de alerta deste workspace" }),
      el("p", { class: "card-sub", text: can_edit ? "Ative ou desative categorias e ajuste limiares, prioridade e cooldown (horas até a mesma situação poder alertar de novo depois de resolvida)." : "Só proprietário ou administrador podem alterar as regras." }))),
    el("div", { class: "ws-form card-pad" }, el("div", { class: "field" }, el("label", { for: "alert-window", text: "Janela de comparação" }), win),
      el("p", { class: "dim small", text: "Últimos N dias dos dados comparados aos N dias anteriores." })),
    el("div", { class: "table-scroll" }, el("table", { class: "table rules-table" },
      el("thead", {}, el("tr", {}, ["Ativa", "Categoria", "Limiar", "Prioridade", "Cooldown (h)"].map((h) => el("th", { text: h })))),
      el("tbody", {}, rows.map((r) => r.node)))),
    el("div", { class: "card-pad" }, save),
    document.body.dataset.core === "true" ? null : el("p", { class: "card-pad method-note", text: "Metas (ROAS, CPA, ACoS, orçamento, ROI e CAC) são definidas na página Metas e viram alertas da categoria \"Meta fora da faixa\"." }));
}

async function load() {
  const my = ++seq;                                 // só a última aba pedida aparece
  clear(root).append(tabsBar(), ...skeleton("sk-chart"));
  try {
    if (tab === "settings") {
      const s = await settingsView();
      if (my !== seq) return;
      clear(root).append(tabsBar(), s);
      return;
    }
    const q = tab === "problems" ? "status=open&kind=problem,risk" : tab === "opportunities" ? "status=open&kind=opportunity" : "status=resolved";
    const r = await api(`/api/alerts?${q}&per_page=50`);
    if (my !== seq) return;
    counts = r.open_counts;
    if (!r.has_data && !r.alerts.length) {          // "nenhum problema" sem dados daria uma tranquilidade falsa
      clear(root).append(tabsBar(), noData({ iconName: "bell", text: "Importe dados para o AdHub começar a avaliar." }));
      return;
    }
    const empty = { problems: "Nenhum problema ou risco aberto nos dados atuais.", opportunities: "Nenhuma oportunidade identificada nos dados atuais.",
      history: "Nenhum alerta resolvido ainda." }[tab];
    const overlap = tab === "history" ? null : overlapNote(r.alerts);
    clear(root).append(tabsBar(), ...(document.body.dataset.demo === "true" ? [demoBanner()] : []), ...(overlap ? [overlap] : []),
      ...(r.alerts.length ? r.alerts.map((a) => alertCard(a, load)) : [alertBox("info", empty, tab === "history" ? "" : "O AdHub reavalia quando os dados mudam e a cada 15 minutos.")]),
      el("p", { class: "method-note", text: `Avaliado em ${dateTime(r.last_run.ran_at)}. Problemas são situações que já aconteceram nos dados; riscos são projeções da previsão diária e não representam prejuízo confirmado. Impactos são estimativas.` }));
  } catch (err) {
    if (my === seq) clear(root).append(tabsBar(), errorBox("Não foi possível carregar os alertas.", err, load));
  }
}
load();

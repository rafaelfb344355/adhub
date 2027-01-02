import { api } from "../api.js";
import { clear, el } from "../dom.js";
import { count, date as fmtDate, dateTime, money, num } from "../format.js";
import { alertBox, announce, confirmDialog, errorBox, icon, toast } from "../ui.js";

const root = document.getElementById("page");
const canImport = document.body.dataset.canImport === "true";
const ACCEPT = ".csv,.tsv,.txt,.xlsx,.json";
const MAX_MB = 25;
const FIELD_LABELS = { date: "Data", platform: "Plataforma", campaign_type: "Tipo de campanha", industry: "Setor", country: "País",
  campaign_name: "Campanha", impressions: "Impressões", clicks: "Cliques", ad_spend: "Investimento", conversions: "Conversões",
  revenue: "Receita", cogs: "Custo dos produtos", other_costs: "Outros custos", new_customers: "Novos clientes", product: "Produto", currency: "Moeda", ctr: "CTR", cpc: "CPC", cpa: "CPA", roas: "ROAS" };
const STATUS = { success: ["badge-success", "circle-check", "Concluída"], partial: ["badge-warning", "triangle-alert", "Parcial"],
  failed: ["badge-error", "circle-x", "Falhou"] };
const METHODS = { exato: "nome reconhecido", "sinônimo": "nome reconhecido", aproximado: "nome parecido, confira" };
const label = (k) => FIELD_LABELS[k] || k;
const size = (b) => (b == null ? "—" : b < 1024 ? `${b} B` : b < 1048576 ? `${num(b / 1024, 1)} KB` : `${num(b / 1048576, 1)} MB`);
const chip = (s) => { const [cls, ic, txt] = STATUS[s] || ["badge-muted", "info", s]; return el("span", { class: `badge ${cls}` }, icon(ic), txt); };

const reportHost = el("div", { id: "report" });
// O leitor de tela ouve só o título do que apareceu, não o relatório inteiro.
new MutationObserver(() => announce(reportHost.querySelector("h2, strong")?.textContent || "")).observe(reportHost, { childList: true });
const historyHost = el("div");

// --------------------------------------------------------------------------- //
// Envio
// --------------------------------------------------------------------------- //
function uploader() {
  const input = el("input", { type: "file", accept: ACCEPT, id: "file-input", class: "visually-hidden", tabindex: "-1", "aria-hidden": "true" });
  const currency = el("select", { id: "currency" }, el("option", { value: "" }, "Detectar no arquivo"),
    ["BRL", "USD", "EUR", "GBP", "ARS", "CLP", "COP", "MXN", "CAD", "AUD", "INR", "AED"].map((c) => el("option", { value: c }, c)));
  const pick = el("button", { class: "btn btn-primary", type: "button" }, icon("file-spreadsheet", "icon-sm"), "Selecionar arquivo");
  // O clique vale na área toda; no teclado, a parada é só o botão.
  const zone = el("div", { class: "dropzone", onclick: () => input.click() },
    el("div", { class: "drop-icon" }, icon("cloud-upload", "icon-lg")),
    el("p", { class: "drop-title", text: "Arraste o arquivo de campanhas para cá" }),
    el("p", { class: "drop-hint", text: `CSV, TSV, TXT, XLSX ou JSON · até ${MAX_MB} MB · colunas em português ou inglês` }), pick);
  const send = (file) => upload(file, { currency: currency.value }, zone);
  input.addEventListener("change", () => { if (input.files[0]) send(input.files[0]); input.value = ""; });
  ["dragenter", "dragover"].forEach((t) => zone.addEventListener(t, (e) => { e.preventDefault(); zone.classList.add("is-over"); }));
  ["dragleave", "drop"].forEach((t) => zone.addEventListener(t, (e) => { e.preventDefault(); zone.classList.remove("is-over"); }));
  zone.addEventListener("drop", (e) => {
    const files = e.dataTransfer?.files;
    if (!files?.length) return;
    if (files.length > 1) { toast("Envie um arquivo por vez.", "error"); return; }
    send(files[0]);
  });
  return el("section", { class: "card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Importar arquivo de campanhas" }),
      el("p", { class: "card-sub", text: "Obrigatórias: data e investimento. Se o arquivo não disser a plataforma, perguntamos qual é. CTR, CPC, CPA e ROAS são recalculados." }))),
    zone, input,
    el("div", { class: "upload-options" },
      el("div", { class: "field" }, el("label", { for: "currency", text: "Moeda dos valores" }), currency),
      el("p", { class: "muted" }, "Sem arquivo à mão? ", el("button", { class: "btn-link", type: "button", onclick: loadDemo }, "Carregar dados de demonstração"))));
}

// opts: { currency, replace, platform, platformMap, overlap, panel }, acumuladas a cada resposta que o usuário dá.
async function upload(file, opts, zone) {
  const ext = file.name.split(".").pop().toLowerCase();
  if (!ACCEPT.split(",").includes("." + ext)) { toast("Formato não suportado. Use CSV, TSV, TXT, XLSX ou JSON.", "error"); return; }
  if (file.size > MAX_MB * 1048576) { toast(`O arquivo tem mais de ${MAX_MB} MB.`, "error"); return; }
  const fd = new FormData();
  fd.append("file", file);
  if (opts.currency) fd.append("currency", opts.currency);
  if (opts.replace) fd.append("replace", "true");
  if (opts.platform) fd.append("platform", opts.platform);
  if (opts.platformMap) fd.append("platform_map", JSON.stringify(opts.platformMap));
  if (opts.overlap) fd.append("overlap", opts.overlap);
  const again = (more) => upload(file, { ...opts, ...more }, zone);
  zone.classList.add("is-busy");
  clear(reportHost).append(alertBox("info", "Processando", `${file.name} (${size(file.size)})…`, "loader-circle"));
  try {
    const batch = await api("/api/imports", { method: "POST", body: fd });
    renderReport(batch);
    const noticed = batch.report?.highlights?.length;
    toast(batch.status === "success" ? `${count(batch.rows_imported, "linha importada", "linhas importadas")}.${noticed ? " Veja o aviso no relatório." : ""}`
      : `Importação parcial: ${count(batch.rows_imported, "linha aproveitada", "linhas aproveitadas")}.`, batch.status === "success" && !noticed ? "success" : "warning");
  } catch (err) {
    if (err.status === 409 && err.body.code === "period_overlap") {
      clear(reportHost).append(overlapPanel(err.body, again));
    } else if (err.status === 409) {
      const prev = err.body.duplicate_of;
      clear(reportHost).append(el("div", { class: "alert alert-warning" }, icon("triangle-alert"),
        el("div", {}, el("strong", { text: "Este arquivo já foi importado." }),
          ` Em ${dateTime(prev.created_at)}, com ${count(prev.rows_imported, "linha", "linhas")}. `,
          el("button", { class: "btn-link", type: "button", onclick: () => again({ replace: true }) }, "Substituir a importação anterior"))));
    } else if (err.status === 422 && err.body.code === "platform_mapping_required") {
      const panel = mappingPanel(err.body, (platformMap) => again({ platformMap, panel }));
      clear(reportHost).append(panel);
    } else if (err.status === 422 && err.body.code === "file_platform_required") {
      clear(reportHost).append(filePlatformPanel(file, err.body, again));
      document.getElementById("file-platform").focus();
    } else if (err.status === 422) {
      renderReport(err.body);
      toast("Nada foi importado. Veja o motivo no relatório.", "error");
    } else {
      clear(reportHost).append(alertBox("error", "O envio não foi concluído.", err.message), opts.panel || "");       // as escolhas ficam
    }
  } finally { zone.classList.remove("is-busy"); historyPage = 1; loadHistory(); }
}

// Nome e categoria de uma plataforma que ainda não está no workspace.
function newPlatformFields(info, value = "") {
  const name = el("input", { class: "input", value, maxlength: 60, placeholder: "Nome da plataforma", "aria-label": "Nome da nova plataforma" });
  const category = el("select", { class: "select", "aria-label": "Categoria" },
    Object.entries(info.categories || {}).map(([v, l]) => el("option", { value: v, selected: v === "other" }, l)));
  return { box: el("div", { class: "map-detail" }, name, category), name, category,
    choice: () => ({ action: "new", name: name.value.trim(), category: category.value }) };
}

// Relatório de uma plataforma só, sem a coluna de plataforma: a resposta vale para todas as linhas.
function filePlatformPanel(file, info, again) {
  const OTHER = "__other__";
  const select = el("select", { id: "file-platform", class: "select" }, el("option", { value: "" }, "Escolha a plataforma"),
    info.platforms.map((p) => el("option", { value: p }, p)), el("option", { value: OTHER }, "Outra (cadastrar nova)"));
  const extra = newPlatformFields(info);
  extra.box.hidden = true;
  const go = el("button", { class: "btn btn-primary", type: "button", disabled: true, onclick: () => {
    if (select.value !== OTHER) { again({ platform: select.value }); return; }
    const choice = extra.choice();
    again({ platform: choice.name, platformMap: { [choice.name]: choice } });
  } }, icon("upload", "icon-sm"), "Importar");
  const refresh = () => {
    extra.box.hidden = select.value !== OTHER;
    go.disabled = !select.value || (select.value === OTHER && extra.name.value.trim().length < 2);
  };
  select.addEventListener("change", refresh);
  extra.name.addEventListener("input", refresh);
  return el("section", { class: "card mapping-card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", {}, el("label", { for: "file-platform", text: "De qual plataforma é este arquivo?" })),
      el("p", { class: "card-sub", text: "Nada foi gravado ainda. O arquivo não tem a coluna plataforma; a sua resposta vale para todas as linhas." }))),
    el("div", { class: "card-pad map-list" }, el("div", { class: "map-row" },
      el("div", { class: "map-value" }, el("strong", { text: file.name }), el("span", { class: "dim small", text: `${num(info.rows)} ${info.rows === 1 ? "linha" : "linhas"}` })),
      select, extra.box)),
    el("div", { class: "card-pad" }, go));
}

// Dias que a mesma campanha já tem gravados: somar de novo dobraria os valores.
function overlapPanel(info, again) {
  const names = info.files.map((f) => `"${f.filename}"`).join(", ");
  const button = (cls, text, onclick) => el("button", { class: `btn ${cls}`, type: "button", onclick }, text);
  return el("section", { class: "card mapping-card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Parte deste arquivo já foi importada" }),
      el("p", { class: "card-sub", text: "Nada foi gravado ainda." }))),
    el("div", { class: "card-pad" }, alertBox("warning", `${money(info.ad_spend, info.currency, 2)} de investimento seriam somados duas vezes.`,
      `${info.platforms.join(", ")} já tem ${num(info.rows)} ${info.rows === 1 ? "linha" : "linhas"} das mesmas campanhas e dias, de ${fmtDate(info.period_start)} a ${fmtDate(info.period_end)} (${names}).`
      + (info.can_replace ? " Substituir troca só essas linhas pelas do arquivo novo." : " Só quem importou ou um administrador do workspace pode substituir."))),
    el("div", { class: "card-pad map-detail" },
      info.can_replace ? button("btn-primary", "Substituir o trecho repetido", () => again({ overlap: "replace" })) : null,
      button("btn-secondary", "Somar mesmo assim", () => again({ overlap: "keep" })),
      button("btn-ghost", "Cancelar", () => clear(reportHost))));
}

// Plataformas que o workspace ainda não conhece: o usuário decide antes de gravar.
function mappingPanel(info, resubmit) {
  const rows = info.unknown.map((u, i) => {
    const action = el("select", { id: `map-act-${i}`, class: "select", "aria-label": `O que fazer com ${u.value}` },
      el("option", { value: "new" }, "Cadastrar como nova plataforma"),
      el("option", { value: "alias" }, "É a mesma plataforma que…"),
      el("option", { value: "ignore" }, "Não importar estas linhas"));
    const fresh = newPlatformFields(info, u.value);
    const target = el("select", { class: "select", "aria-label": "Plataforma existente" }, info.platforms.map((p) => el("option", { value: p }, p)));
    const newBox = fresh.box;
    const aliasBox = el("div", { class: "map-detail", hidden: true }, target);
    action.addEventListener("change", () => { newBox.hidden = action.value !== "new"; aliasBox.hidden = action.value !== "alias"; });
    const get = () => (action.value === "new" ? fresh.choice()
      : action.value === "alias" ? { action: "alias", target: target.value } : { action: "ignore" });
    return { u, get, node: el("div", { class: "map-row" },
      el("div", { class: "map-value" }, el("strong", { text: u.value }), el("span", { class: "dim small", text: `${num(u.rows)} ${u.rows === 1 ? "linha" : "linhas"}` })),
      action, newBox, aliasBox) };
  });
  const go = el("button", { class: "btn btn-primary", type: "button", onclick: () => {
    const map = {}; rows.forEach((r) => { map[r.u.value] = r.get(); });
    resubmit(map);
  } }, icon("upload", "icon-sm"), "Importar com estas escolhas");
  return el("section", { class: "card mapping-card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Plataformas não reconhecidas" }),
      el("p", { class: "card-sub", text: "Nada foi gravado ainda. Diga o que cada valor da coluna plataforma representa; as escolhas ficam salvas para as próximas importações deste workspace." }))),
    el("div", { class: "card-pad map-list" }, rows.map((r) => r.node)),
    el("div", { class: "card-pad" }, go));
}

async function loadDemo(e) {
  const btn = e.currentTarget;
  btn.disabled = true;
  try { renderReport(await api("/api/imports/demo", { method: "POST" })); toast("Dados de demonstração carregados."); }
  catch (err) { toast(err.status === 409 ? "Os dados de demonstração já estão carregados." : err.message, err.status === 409 ? "info" : "error"); }
  finally { btn.disabled = false; historyPage = 1; loadHistory(); }
}

// --------------------------------------------------------------------------- //
// Relatório
// --------------------------------------------------------------------------- //
const section = (title, ...children) => el("section", { class: "report-section" }, el("h3", { text: title }), ...children);
const statCard = (iconName, tone, value, text) => el("div", { class: "stat-card" },
  el("span", { class: `list-icon tone-${tone}` }, icon(iconName)), el("div", {}, el("p", { class: "v", text: num(value) }), el("p", { class: "k", text })));

function renderReport(batch) {
  const r = batch.report;
  clear(reportHost);
  if (!r) return;
  const parts = [el("header", { class: "card-head" },
    el("div", {}, el("h2", { text: "Relatório de importação" }),
      el("p", { class: "file-pill" }, icon("file-text", "icon-sm"), `${r.filename} · ${size(r.file_size)} · ${(r.file_format || "").toUpperCase()}`)),
    chip(r.status))];
  if (r.errors?.length) parts.push(el("div", { class: "card-pad" }, alertBox("error", r.errors.join(" "))));
  (r.highlights || []).forEach((h) => parts.push(el("div", { class: "card-pad" }, alertBox("warning", h.title, h.text))));
  parts.push(el("div", { class: "stat-cards" },
    statCard("database", "info", r.rows_total, r.rows_total === 1 ? "registro processado" : "registros processados"),
    statCard("circle-check", "success", r.rows_imported, r.rows_imported === 1 ? "aproveitado" : "aproveitados"),
    statCard("circle-x", r.rows_dropped ? "error" : "info", r.rows_dropped, r.rows_dropped === 1 ? "descartado" : "descartados")));
  if (batch.is_demo) parts.push(el("div", { class: "card-pad" }, alertBox("demo", "Dados de demonstração.", "Conjunto sintético; aparece identificado em todas as telas.")));

  if (r.preview?.length) {
    const cols = ["date", "platform", "campaign_type", "country", "industry", "ad_spend", "revenue", "conversions"];
    parts.push(section(`Prévia dos dados padronizados (${r.preview.length === 1 ? "primeira linha" : `primeiras ${r.preview.length} linhas`})`,
      el("div", { class: "table-scroll" }, el("table", { class: "table" },
        el("thead", {}, el("tr", {}, el("th", { text: "Linha" }), cols.map((c) => el("th", { class: ["ad_spend", "revenue", "conversions"].includes(c) ? "num" : null, text: label(c) })))),
        el("tbody", {}, r.preview.map((row) => el("tr", {}, el("td", { class: "dim", text: row.source_row }),
          cols.map((c) => el("td", { class: ["ad_spend", "revenue", "conversions"].includes(c) ? "num" : null,
            text: c === "date" ? fmtDate(row.date) : typeof row[c] === "number" ? num(row[c], c === "conversions" ? 0 : 2) : row[c] ?? "—" })))))))));
  }
  if (r.drop_reasons?.length) {
    parts.push(section("Motivos dos descartes", el("div", { class: "table-scroll" }, el("table", { class: "table" },
      el("thead", {}, el("tr", {}, el("th", { text: "Motivo" }), el("th", { class: "num", text: "Linhas" }), el("th", { text: "Linhas no arquivo" }))),
      el("tbody", {}, r.drop_reasons.map((d) => el("tr", {}, el("td", { text: d.reason }), el("td", { class: "num", text: num(d.count) }),
        el("td", { class: "dim", text: d.rows.join(", ") + (d.count > d.rows.length ? ` e mais ${num(d.count - d.rows.length)}` : "") }))))))));
  }
  if (r.warnings?.length) parts.push(section("Avisos", el("ul", { class: "warn-list" }, r.warnings.map((w) => el("li", { text: w })))));
  if (r.columns_identified?.length) {
    parts.push(section("Colunas identificadas", el("div", { class: "table-scroll" }, el("table", { class: "table" },
      el("thead", {}, el("tr", {}, el("th", { text: "No arquivo" }), el("th", { text: "Campo no AdHub" }), el("th", { text: "Como" }))),
      el("tbody", {}, r.columns_identified.map((c) => el("tr", {}, el("td", { class: "strong", text: c.source }), el("td", { text: label(c.target) }),
        el("td", { class: "dim", text: METHODS[c.method] || c.method }))))))));
  }
  const gaps = [];
  if (r.missing_required?.length) gaps.push(el("p", {}, el("strong", { text: "Obrigatórias ausentes: " }), r.missing_required.map(label).join(", ")));
  if (r.missing_optional?.length) gaps.push(el("p", { class: "muted" }, el("strong", { text: "Opcionais ausentes: " }), r.missing_optional.map(label).join(", ")));
  if (r.columns_ignored?.length) gaps.push(el("p", { class: "muted" }, el("strong", { text: "Ignoradas: " }), r.columns_ignored.join(", ")));
  if (gaps.length) parts.push(section("Colunas ausentes ou ignoradas", ...gaps));
  const facts = [["Separador", r.separator], ["Codificação", r.encoding],
    ["Decimal", r.decimal_mark === "," ? "vírgula (1.234,56)" : r.decimal_mark === "." ? "ponto (1,234.56)" : r.decimal_mark],
    ["Datas", r.date_order], ["Moeda", r.currency + (r.currency_assumed ? " (assumida)" : "")],
    ["Período", r.period_start ? `${fmtDate(r.period_start)} a ${fmtDate(r.period_end)}` : null],
    ["Plataformas", Object.entries(r.platforms || {}).map(([k, v]) => `${k} (${num(v)})`).join(", ") || null]].filter(([, v]) => v);
  parts.push(section("Detalhes do processamento", el("dl", { class: "facts" }, facts.map(([k, v]) => el("div", {}, el("dt", { text: k }), el("dd", { text: v }))))));
  if (batch.rows_imported) parts.push(el("div", { class: "card-foot" }, el("a", { class: "btn btn-primary btn-sm", href: "/dashboard" }, icon("layout-dashboard", "icon-sm"), "Ver na Visão geral")));
  reportHost.append(el("section", { class: "card" }, parts));
  reportHost.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
}

// --------------------------------------------------------------------------- //
// Histórico
// --------------------------------------------------------------------------- //
async function openReport(id) {
  try { renderReport(await api(`/api/imports/${id}`)); } catch (err) { toast(err.message, "error"); }
}

async function remove(it) {
  const ok = await confirmDialog({ title: "Excluir importação?", danger: true, confirmLabel: "Excluir",
    text: `${it.is_demo ? "Os dados de demonstração" : `"${it.filename}"`} e ${it.rows_imported === 1 ? "a linha importada" : `as ${num(it.rows_imported)} linhas importadas`} saem de todas as telas. Isso não pode ser desfeito.` });
  if (!ok) return;
  try { await api(`/api/imports/${it.id}`, { method: "DELETE" }); clear(reportHost); toast("Importação excluída."); loadHistory(); }
  catch (err) { toast(err.message, "error"); }
}

let historyPage = 1;

async function loadHistory() {
  let items, paging;
  try {
    ({ imports: items, pagination: paging } = await api(`/api/imports?page=${historyPage}`));
    if (!items.length && historyPage > 1) { historyPage = paging.pages; return loadHistory(); }   // a última da página foi excluída
  }
  catch (err) { clear(historyHost).append(errorBox("Não foi possível carregar o histórico.", err, loadHistory)); return; }
  const card = el("section", { class: "card" }, el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Histórico de importações" }),
    el("p", { class: "card-sub", text: paging.total ? `${num(paging.total)} ${paging.total === 1 ? "arquivo" : "arquivos"}` : "Nenhum arquivo ainda" }))));
  clear(historyHost).append(card);
  if (!items.length) { card.append(el("p", { class: "card-pad muted", text: canImport ? "O primeiro arquivo enviado aparece aqui." : "Nenhuma importação ainda." })); return; }
  card.append(el("div", { class: "table-scroll" }, el("table", { class: "table" },
    el("thead", {}, el("tr", {}, ["Arquivo", "Enviado em", "Status", "Aproveitadas", "Descartadas", "Período", "Moeda", ""].map((h, i) =>
      el("th", { class: i === 3 || i === 4 ? "num" : null, text: h, "aria-label": h ? null : "Ações" })))),
    el("tbody", {}, items.map((it) => el("tr", {},
      el("td", { class: "strong" }, it.filename, it.is_demo ? el("span", { class: "badge badge-purple", text: "demonstração" }) : null,
        it.uploaded_by_name ? el("span", { class: "dim uploader", text: ` por ${it.uploaded_by_name}` }) : null),
      el("td", { class: "dim", text: dateTime(it.created_at) }), el("td", {}, chip(it.status)),
      el("td", { class: "num", text: num(it.rows_imported) }), el("td", { class: "num", text: num(it.rows_dropped) }),
      el("td", { class: "dim", text: it.period_start ? `${fmtDate(it.period_start)} a ${fmtDate(it.period_end)}` : "—" }),
      el("td", { text: it.currency + (it.currency_assumed ? "*" : "") }),
      el("td", { class: "num row-actions" },
        el("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => openReport(it.id) }, icon("file-text", "icon-sm"), "Relatório"),
        it.can_delete ? el("button", { class: "btn btn-ghost btn-sm", type: "button", "aria-label": `Excluir ${it.filename}`, onclick: () => remove(it) }, icon("trash-2", "icon-sm")) : null)))))));
  if (paging.pages > 1) {
    const go = (text, page) => el("button", { class: "btn btn-secondary btn-sm", type: "button", disabled: page < 1 || page > paging.pages,
      onclick: () => { historyPage = page; loadHistory(); } }, text);
    card.append(el("div", { class: "card-foot row-actions" }, go("Mais recentes", paging.page - 1),
      el("span", { class: "muted", text: ` Página ${paging.page} de ${paging.pages} ` }), go("Mais antigas", paging.page + 1)));
  }
  if (items.some((i) => i.currency_assumed)) card.append(el("p", { class: "card-foot", text: "* Moeda não informada no arquivo; tratada provisoriamente como a moeda principal do workspace." }));
}

if (canImport) root.append(uploader());
else root.append(alertBox("info", document.body.dataset.guest === "true" ? "O visitante não importa arquivos." : "Seu papel não permite importar.", "Você pode consultar o histórico deste workspace."));
root.append(reportHost, historyHost);
loadHistory();

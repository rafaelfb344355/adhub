// Gestão de workspaces: convites recebidos, workspace atual (editar, membros, convites,
// sair, excluir) e lista de workspaces com criação. Toda permissão é conferida no servidor;
// a interface só esconde o que o papel não permite.
import { api } from "../api.js";
import { clear, el } from "../dom.js";
import { date as fmtDate, dateTime, num } from "../format.js";
import { alertBox, confirmDialog, errorBox, icon, toast } from "../ui.js";

const root = document.getElementById("page");
const ROLE_OPTS = [["member", "Membro"], ["admin", "Administrador"]];
const kindLabel = (k) => (k === "personal" ? "Pessoal" : "Compartilhado");

function card(title, sub, ...children) {
  return el("section", { class: "card" },
    el("header", { class: "card-head" }, el("div", {}, el("h2", { text: title }), sub ? el("p", { class: "card-sub", text: sub }) : null)),
    ...children);
}

async function act(fn, ok) {
  try { const r = await fn(); if (ok) toast(typeof ok === "function" ? ok(r) : ok); return r; }
  catch (err) { toast(err.message, "error"); return null; }
}

// ------------------------------------------------------------ convites recebidos
function invitationsBlock(invs) {
  if (!invs.length) return null;
  return card("Convites recebidos", "Aceite para ter acesso às bases e análises do workspace.",
    el("ul", { class: "list" }, invs.map((i) => el("li", { class: "list-item" },
      el("span", { class: "list-icon tone-purple" }, icon("mail")),
      el("div", { class: "list-main" }, el("p", { class: "list-title", text: i.workspace }),
        el("p", { class: "list-sub", text: `${i.invited_by || "Alguém"} convidou você como ${i.role_label.toLowerCase()} · ${dateTime(i.created_at)}` })),
      el("div", { class: "row-actions" },
        el("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: async () => {
          if (await act(() => api(`/api/invitations/${i.id}/decline`, { method: "POST" }), "Convite recusado.")) load();
        } }, "Recusar"),
        el("button", { class: "btn btn-primary btn-sm", type: "button", onclick: async () => {
          const r = await act(() => api(`/api/invitations/${i.id}/accept`, { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ switch: true }) }));
          if (r) { try { sessionStorage.removeItem("adhub:filters"); } catch { /* ignora */ } location.reload(); }
        } }, "Aceitar e abrir"))))));
}

// ------------------------------------------------------------ workspace atual
function currentBlock(ws) {
  const p = ws.permissions;
  const head = el("div", { class: "ws-hero" },
    el("span", { class: `ws-avatar ws-avatar-lg ws-${ws.kind}`, "aria-hidden": "true", text: ws.name[0].toUpperCase() }),
    el("div", {}, el("p", { class: "ai-label", text: "Workspace atual" }), el("h2", { class: "ws-title", text: ws.name }),
      el("p", { class: "muted", text: `${kindLabel(ws.kind)} · seu papel: ${ws.role_label}` }),
      ws.description ? el("p", { class: "ws-desc", text: ws.description }) : null));

  const parts = [head];
  if (ws.kind === "personal") {
    parts.push(alertBox("info", "Workspace pessoal e privado.",
      "Só você tem acesso às bases, análises, previsões e conversas daqui. Para trabalhar em equipe, crie um workspace compartilhado."));
  }
  if (p.edit) {
    const name = el("input", { id: "ws-name", value: ws.name, maxlength: "80", required: true });
    const desc = el("input", { id: "ws-desc", value: ws.description || "", maxlength: "280", placeholder: "Opcional" });
    parts.push(el("form", { class: "ws-form", onsubmit: async (e) => {
      e.preventDefault();
      if (await act(() => api("/api/workspaces/current", { method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.value, description: desc.value }) }), "Workspace atualizado.")) location.reload();
    } }, el("div", { class: "field" }, el("label", { for: "ws-name", text: "Nome" }), name),
      el("div", { class: "field field-grow" }, el("label", { for: "ws-desc", text: "Descrição" }), desc),
      el("button", { class: "btn btn-secondary", type: "submit" }, "Salvar")));
  }
  return el("section", { class: "card card-pad ws-current-card" }, parts);
}

function membersBlock(ws) {
  if (ws.kind !== "shared") return null;
  const p = ws.permissions;
  const me = Number(document.body.dataset.userId);
  const rows = ws.members.map((m) => {
    let roleCell = el("span", { class: `badge ${m.role === "owner" ? "badge-purple" : m.role === "admin" ? "badge-info" : "badge-muted"}`, text: m.role_label });
    const canChange = p.manage_members && m.role !== "owner" && m.user_id !== me && (ws.role === "owner" || m.role === "member");
    if (canChange) {
      roleCell = el("select", { class: "select select-sm", "aria-label": `Papel de ${m.name}`, onchange: async (e) => {
        if (await act(() => api(`/api/workspaces/current/members/${m.user_id}`, { method: "PATCH", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ role: e.target.value }) }), "Papel atualizado.")) load(); else load();
      } }, ROLE_OPTS.map(([v, l]) => el("option", { value: v, selected: v === m.role }, l)));
    }
    const canRemove = p.manage_members && m.role !== "owner" && m.user_id !== me && (ws.role === "owner" || m.role === "member");
    return el("tr", {},
      el("td", {}, el("strong", { text: m.name }), m.user_id === me ? el("span", { class: "dim", text: " (você)" }) : null,
        el("div", { class: "dim small", text: m.email })),
      el("td", {}, roleCell),
      el("td", { class: "dim", text: m.joined_at ? dateTime(m.joined_at) : "—" }),
      el("td", { class: "num row-actions" },
        p.transfer && m.role !== "owner" && m.user_id !== me ? el("button", { class: "btn btn-ghost btn-sm", type: "button",
          title: "Tornar proprietário", "aria-label": `Tornar ${m.name} proprietário`,
          onclick: async () => {
            if (!(await confirmDialog({ title: `Tornar ${m.name} proprietário?`, confirmLabel: "Transferir",
              text: "A pessoa passa a ser a proprietária do workspace e você vira administrador. Só ela poderá excluir o workspace ou transferir de novo." }))) return;
            if (await act(() => api("/api/workspaces/current/transfer", { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ user_id: m.user_id }) }), "Propriedade transferida.")) load();
          } }, icon("crown", "icon-sm")) : null,
        canRemove ? el("button", { class: "btn btn-ghost btn-sm", type: "button", "aria-label": `Remover ${m.name}`,
        onclick: async () => {
          if (!(await confirmDialog({ title: `Remover ${m.name}?`, danger: true, confirmLabel: "Remover",
            text: "A pessoa perde o acesso às bases e análises deste workspace. As importações feitas por ela continuam no workspace." }))) return;
          if (await act(() => api(`/api/workspaces/current/members/${m.user_id}`, { method: "DELETE" }), "Membro removido.")) load();
        } }, icon("trash-2", "icon-sm")) : null));
  });
  const parts = [el("div", { class: "table-scroll" }, el("table", { class: "table" },
    el("thead", {}, el("tr", {}, ["Pessoa", "Papel", "Entrou em", ""].map((h) => el("th", { text: h, "aria-label": h ? null : "Ações" })))), el("tbody", {}, rows)))];

  if (p.manage_members) {
    const email = el("input", { id: "inv-email", type: "email", placeholder: "pessoa@empresa.com", required: true });
    const role = el("select", { id: "inv-role" }, ROLE_OPTS.map(([v, l]) => el("option", { value: v }, l)));
    parts.push(el("form", { class: "ws-form card-pad", onsubmit: async (e) => {
      e.preventDefault();
      e.submitter.disabled = true;
      const r = await act(() => api("/api/workspaces/current/invitations", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.value, role: role.value }) }),
        (res) => res.email_sent ? "Convite criado e e-mail enviado." : "Convite criado. O e-mail não pôde ser enviado; avise a pessoa para entrar no AdHub.");
      if (r) load(); else e.submitter.disabled = false;
    } }, el("div", { class: "field field-grow" }, el("label", { for: "inv-email", text: "Convidar por e-mail" }), email),
      el("div", { class: "field" }, el("label", { for: "inv-role", text: "Papel" }), role),
      el("button", { class: "btn btn-primary", type: "submit" }, icon("mail", "icon-sm"), "Convidar")));
    parts.push(el("p", { class: "method-note", text: "A pessoa recebe um e-mail e vê o convite em Workspaces ao entrar no AdHub com esse endereço (já confirmado)." }));
    if (ws.invitations?.length) {
      parts.push(el("div", { class: "card-pad" }, el("h3", { text: "Convites pendentes" }),
        el("ul", { class: "list list-tight" }, ws.invitations.map((i) => el("li", { class: "list-item" },
          el("span", { class: "list-icon tone-warning" }, icon("mail")),
          el("div", { class: "list-main" }, el("p", { class: "list-title", text: i.email }),
            el("p", { class: "list-sub", text: `${i.role_label} · enviado em ${dateTime(i.created_at)}` })),
          el("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: async () => {
            if (await act(() => api(`/api/workspaces/current/invitations/${i.id}`, { method: "DELETE" }), "Convite cancelado.")) load();
          } }, "Cancelar"))))));
    }
  }
  const roles = el("ul", { class: "factor-list card-pad" },
    el("li", { text: "Proprietário: tudo, inclusive excluir o workspace e definir administradores." }),
    el("li", { text: "Administrador: edita o workspace, convida, remove membros e exclui qualquer base." }),
    el("li", { text: "Membro: vê todas as bases e análises, importa dados e exclui as bases que ele mesmo importou." }));
  return card("Membros", `${num(ws.members.length)} ${ws.members.length === 1 ? "pessoa" : "pessoas"} com acesso`, ...parts, roles);
}

function dangerBlock(ws) {
  const p = ws.permissions;
  if (!p.leave && !p.delete) return null;
  const items = [];
  if (p.leave) items.push(el("div", { class: "danger-row" },
    el("div", {}, el("strong", { text: "Sair do workspace" }), el("p", { class: "muted", text: "Você perde o acesso; as bases que importou continuam aqui." })),
    el("button", { class: "btn btn-secondary", type: "button", onclick: async () => {
      if (!(await confirmDialog({ title: "Sair do workspace?", text: `Você deixará de ver as bases e análises de "${ws.name}".`, confirmLabel: "Sair", danger: true }))) return;
      if (await act(() => api("/api/workspaces/current/leave", { method: "POST" }))) location.reload();
    } }, icon("log-out", "icon-sm"), "Sair")));
  if (p.delete) {
    const confirmInput = el("input", { id: "del-confirm", placeholder: ws.name, autocomplete: "off" });
    items.push(el("div", { class: "danger-row" },
      el("div", {}, el("strong", { text: "Excluir workspace" }),
        el("p", { class: "muted", text: "Apaga para todos os membros as bases, campanhas, análises, previsões e conversas. Não pode ser desfeito." }),
        el("div", { class: "field" }, el("label", { for: "del-confirm", text: `Digite "${ws.name}" para confirmar` }), confirmInput)),
      el("button", { class: "btn btn-danger", type: "button", onclick: async () => {
        if (confirmInput.value.trim() !== ws.name) { toast("Digite o nome do workspace exatamente como aparece.", "error"); return; }
        if (await act(() => api("/api/workspaces/current", { method: "DELETE", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ confirm_name: confirmInput.value }) }))) {
          try { sessionStorage.removeItem("adhub:filters"); sessionStorage.removeItem("adhub:agent"); } catch { /* ignora */ }
          location.reload();
        }
      } }, icon("trash-2", "icon-sm"), "Excluir")));
  }
  return el("section", { class: "card danger-card" }, el("header", { class: "card-head" }, el("div", {}, el("h2", { text: "Zona de risco" }))), ...items);
}

// ------------------------------------------------------------ todos os workspaces
function allBlock(list) {
  const guest = document.body.dataset.guest === "true";
  const name = el("input", { id: "new-name", placeholder: "Ex.: Agência — Clientes de varejo", maxlength: "80", required: true });
  const desc = el("input", { id: "new-desc", placeholder: "Opcional", maxlength: "280" });
  const grid = el("div", { class: "ws-grid" }, list.map((w) => el("article", { class: `ws-card ${w.current ? "is-current" : ""}` },
    el("span", { class: `ws-avatar ws-${w.kind}`, "aria-hidden": "true", text: w.name[0].toUpperCase() }),
    el("div", { class: "ws-meta" }, el("strong", { text: w.name }),
      el("span", { text: `${kindLabel(w.kind)} · ${w.role_label} · ${num(w.members)} ${w.members === 1 ? "membro" : "membros"}` })),
    w.current ? el("span", { class: "badge badge-purple" }, icon("circle-check"), "Atual")
      : el("button", { class: "btn btn-secondary btn-sm", type: "button", onclick: async () => {
        if (await act(() => api(`/api/workspaces/${w.id}/switch`, { method: "POST" }))) {
          try { sessionStorage.removeItem("adhub:filters"); sessionStorage.removeItem("adhub:agent"); } catch { /* ignora */ }
          location.reload();
        }
      } }, "Abrir"))));
  const form = el("form", { class: "ws-form card-pad", id: "novo", onsubmit: async (e) => {
    e.preventDefault();
    e.submitter.disabled = true;                     // clique duplo criaria dois workspaces
    if (await act(() => api("/api/workspaces", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: name.value, description: desc.value }) }), "Workspace criado.")) {
      try { sessionStorage.removeItem("adhub:filters"); sessionStorage.removeItem("adhub:agent"); } catch { /* ignora */ }
      location.reload();
    } else e.submitter.disabled = false;
  } }, el("div", { class: "field field-grow" }, el("label", { for: "new-name", text: "Novo workspace compartilhado" }), name),
    el("div", { class: "field field-grow" }, el("label", { for: "new-desc", text: "Descrição" }), desc),
    el("button", { class: "btn btn-primary", type: "submit" }, icon("square-pen", "icon-sm"), "Criar"));
  return card("Seus workspaces", "Cada workspace tem suas próprias bases, análises e conversas.", el("div", { class: "card-pad" }, grid), guest ? null : form);
}

// ------------------------------------------------------------ moeda e cotações
function currencyBlock(fx, canEdit) {
  const parts = [];
  const base = el("select", { id: "base-cur", disabled: !canEdit }, fx.supported.map((c) => el("option", { value: c, selected: c === fx.base_currency }, c)));
  parts.push(el("div", { class: "ws-form card-pad" },
    el("div", { class: "field" }, el("label", { for: "base-cur", text: "Moeda principal dos relatórios" }), base),
    canEdit ? el("button", { class: "btn btn-secondary", type: "button", onclick: async () => {
      const changed = base.value !== fx.base_currency && fx.rates.length > 0;
      if (changed && !(await confirmDialog({ title: `Trocar a moeda principal para ${base.value}?`, confirmLabel: "Trocar",
        text: `As cotações cadastradas valem em ${fx.base_currency} e serão apagadas. Cadastre de novo em ${base.value}.` }))) return;
      if (await act(() => api("/api/workspaces/current/currency", { method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ base_currency: base.value }) }), changed ? `Moeda principal salva. Cadastre as cotações em ${base.value}.` : "Moeda principal salva.")) load();
    } }, "Salvar") : null,
    el("p", { class: "dim small", text: fx.data_currencies.length ? `Moedas nos dados: ${fx.data_currencies.join(", ")}.` : "Ainda não há dados importados." })));
  const rows = fx.rates.map((r) => el("tr", {},
    el("td", { text: `1 ${r.currency}` }), el("td", { class: "num", text: `${num(r.rate, 4)} ${fx.base_currency}` }),
    el("td", { text: fmtDate(r.valid_from) }), el("td", { class: "dim", text: r.note || "" }),
    el("td", { class: "num row-actions" }, canEdit ? el("button", { class: "btn btn-ghost btn-sm", type: "button", "aria-label": `Excluir cotação ${r.currency}`,
      onclick: async () => { if (await act(() => api(`/api/workspaces/current/rates/${r.id}`, { method: "DELETE" }), "Cotação excluída.")) load(); } },
      icon("trash-2", "icon-sm")) : null)));
  parts.push(rows.length ? el("div", { class: "table-scroll" }, el("table", { class: "table" },
    el("thead", {}, el("tr", {}, ["Moeda", "Cotação", "Vale a partir de", "Observação", ""].map((h) => el("th", { text: h, "aria-label": h ? null : "Ações" })))), el("tbody", {}, rows)))
    : el("p", { class: "card-pad muted", text: "Nenhuma cotação cadastrada. Sem cotação, valores em outra moeda ficam fora dos totais." }));
  if (canEdit) {
    const cur = el("select", { id: "rate-cur" }, fx.supported.filter((c) => c !== fx.base_currency).map((c) => el("option", { value: c }, c)));
    const rate = el("input", { id: "rate-val", inputmode: "decimal", placeholder: "5,10", required: true });
    const from = el("input", { id: "rate-from", type: "date", required: true });
    const note = el("input", { id: "rate-note", maxlength: 120, placeholder: "Fonte, ex.: PTAX do mês" });
    parts.push(el("form", { class: "ws-form card-pad", onsubmit: async (e) => {
      e.preventDefault();
      if (await act(() => api("/api/workspaces/current/rates", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ currency: cur.value, rate: rate.value, valid_from: from.value, note: note.value }) }), "Cotação salva.")) load();
    } }, el("div", { class: "field" }, el("label", { for: "rate-cur", text: "Moeda" }), cur),
      el("div", { class: "field" }, el("label", { for: "rate-val", text: `Valor em ${fx.base_currency}` }), rate),
      el("div", { class: "field" }, el("label", { for: "rate-from", text: "Vale a partir de" }), from),
      el("div", { class: "field field-grow" }, el("label", { for: "rate-note", text: "Observação" }), note),
      el("button", { class: "btn btn-primary", type: "submit" }, "Adicionar cotação")));
  }
  parts.push(el("p", { class: "method-note", text: "Investimento e receita em outras moedas são convertidos pela cotação vigente em cada data. Cotações são informadas por você: o AdHub não busca câmbio na internet." }));
  return card("Moeda e cotações", "Todos os totais, gráficos e modelos usam a moeda principal.", ...parts);
}

// ------------------------------------------------------------ plataformas
function platformsBlock(cat, canEdit) {
  const custom = cat.platforms.filter((p) => !p.builtin);
  const builtin = cat.platforms.filter((p) => p.builtin);
  // Plataformas ainda sem dados no workspace aparecem em cinza: a cor é definida quando há dados.
  const swatch = (name) => { const s = el("span", { class: "swatch" }); s.style.backgroundColor = cat.colors[name] || "#646477"; return s; };
  const parts = [el("div", { class: "card-pad" }, el("h3", { text: "Nativas" }),
    el("div", { class: "chip-list" }, builtin.map((p) => el("span", { class: "chip", title: `${p.category_label} · reconhece: ${p.aliases.slice(0, 6).join(", ")}` }, swatch(p.name), p.name))))];
  parts.push(el("div", { class: "card-pad" }, el("h3", { text: "Cadastradas neste workspace" }),
    custom.length ? el("ul", { class: "list" }, custom.map((p) => el("li", { class: "list-item" }, swatch(p.name),
      el("div", { class: "grow" }, el("strong", { text: p.name }), el("div", { class: "dim small", text: `${p.category_label}${p.aliases.length ? " · também reconhece: " + p.aliases.join(", ") : ""}` })),
      canEdit ? el("button", { class: "btn btn-ghost btn-sm", type: "button", "aria-label": `Excluir ${p.name}`, onclick: async () => {
        if (!(await confirmDialog({ title: `Excluir ${p.name}?`, danger: true, confirmLabel: "Excluir",
          text: "Os dados já importados continuam com esse nome. Novas planilhas com essa plataforma vão pedir mapeamento de novo." }))) return;
        if (await act(() => api(`/api/platforms/${p.id}`, { method: "DELETE" }), "Plataforma excluída.")) load();
      } }, icon("trash-2", "icon-sm")) : null)))
      : el("p", { class: "muted", text: "Nenhuma. Ao importar uma planilha com plataforma desconhecida, o AdHub pergunta o que fazer." })));
  const aliases = cat.aliases.filter((a) => !custom.some((p) => p.name === a.platform && p.aliases.includes(a.alias)));
  if (aliases.length) parts.push(el("div", { class: "card-pad" }, el("h3", { text: "Apelidos aprendidos" }),
    el("ul", { class: "list" }, aliases.map((a) => el("li", { class: "list-item" },
      el("div", { class: "grow" }, el("strong", { text: a.alias }), el("span", { class: "dim", text: ` → ${a.platform}` })),
      canEdit ? el("button", { class: "btn btn-ghost btn-sm", type: "button", "aria-label": `Excluir apelido ${a.alias}`, onclick: async () => {
        if (await act(() => api(`/api/platforms/aliases/${a.id}`, { method: "DELETE" }), "Apelido excluído.")) load();
      } }, icon("trash-2", "icon-sm")) : null)))));
  if (canEdit) {
    const name = el("input", { id: "plat-name", maxlength: 60, placeholder: "Ex.: Taboola", required: true });
    const catSel = el("select", { id: "plat-cat" }, Object.entries(cat.categories).map(([v, l]) => el("option", { value: v }, l)));
    parts.push(el("form", { class: "ws-form card-pad", onsubmit: async (e) => {
      e.preventDefault();
      if (await act(() => api("/api/platforms", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.value, category: catSel.value }) }), "Plataforma cadastrada.")) load();
    } }, el("div", { class: "field field-grow" }, el("label", { for: "plat-name", text: "Nova plataforma" }), name),
      el("div", { class: "field" }, el("label", { for: "plat-cat", text: "Categoria" }), catSel),
      el("button", { class: "btn btn-primary", type: "submit" }, "Cadastrar")));
  }
  return card("Plataformas de anúncio", "Quais plataformas o AdHub reconhece nas planilhas deste workspace.", ...parts);
}

async function load() {
  try {
    const [all, ws, fx, cat] = await Promise.all([api("/api/workspaces"), api("/api/workspaces/current"),
      api("/api/workspaces/current/currency"), api("/api/platforms")]);
    clear(root).append(...[invitationsBlock(all.invitations), currentBlock(ws), membersBlock(ws), currencyBlock(fx, ws.permissions.edit),
      platformsBlock(cat, ws.permissions.edit), allBlock(all.workspaces), dangerBlock(ws)].filter(Boolean));
    if (location.hash === "#novo") document.getElementById("new-name")?.focus();
  } catch (err) {
    clear(root).append(errorBox("Não foi possível carregar os workspaces.", err, load));
  }
}
load();

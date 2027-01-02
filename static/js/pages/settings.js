// Configurações: notificações por e-mail do usuário no workspace atual.
import { api } from "../api.js";
import { clear, el } from "../dom.js";
import { dateTime } from "../format.js";
import { alertBox, errorBox, icon, toast } from "../ui.js";

const host = document.getElementById("notif-settings");
const FREQ = { immediate: "Imediatamente", daily: "Diariamente", weekly: "Semanalmente", monthly: "Mensalmente" };
const STATUS = { accepted: ["badge-success", "Aceito pelo provedor"], failed: ["badge-error", "Falhou"], logged: ["badge-muted", "Não enviado (modo console)"], stored: ["badge-muted", "Não enviado (modo teste)"] };

function providerBox(p) {
  if (p.configured) return alertBox("success", `Envio configurado: ${p.backend === "acs" ? "Azure Communication Services" : "SMTP"}.`, `Remetente: ${p.sender}.`);
  if (p.backend === "console") return alertBox("warning", "O envio de e-mails não está configurado neste servidor.",
    "Os e-mails são apenas escritos no log (modo console) e não chegam a ninguém. O administrador precisa configurar o Azure Communication Services ou um SMTP.");
  if (p.backend === "memory") return alertBox("info", "Modo de teste: os e-mails ficam apenas na memória do servidor.", "Nada é entregue a destinatários reais.");
  return alertBox("error", "Configuração de e-mail incompleta.", `Falta: ${p.missing.join(", ")}.`);
}

async function logsTable() {
  const r = await api("/api/notifications/logs?per_page=10");
  if (!r.logs.length) return el("p", { class: "muted", text: "Nenhum envio registrado para você ainda." });
  return el("div", { class: "table-scroll" }, el("table", { class: "table" },
    el("thead", {}, el("tr", {}, ["Quando", "Assunto", "Provedor", "Situação"].map((h) => el("th", { text: h })))),
    el("tbody", {}, r.logs.map((l) => {
      const [cls, txt] = STATUS[l.status] || ["badge-muted", l.status];
      return el("tr", {}, el("td", { text: dateTime(l.created_at) }), el("td", { class: "seg-cell", text: l.subject }),
        el("td", { text: l.provider }), el("td", {}, el("span", { class: `badge ${cls}` }, txt), l.error ? el("div", { class: "dim small", text: l.error }) : null));
    }))));
}

async function render() {
  try {
    const data = await api("/api/notifications/settings");
    const rows = data.settings.map((s) => {
      const en = el("input", { type: "checkbox", checked: s.enabled, "aria-label": `Receber ${s.label}` });
      const fr = el("select", { class: "select select-sm", "aria-label": `Frequência de ${s.label}` },
        Object.entries(FREQ).filter(([k]) => k !== "immediate" || s.allows_immediate).map(([k, l]) => el("option", { value: k, selected: k === s.frequency }, l)));
      return { s, en, fr, node: el("tr", {}, el("td", {}, en), el("td", {}, el("strong", { text: s.label }),
        s.last_sent_at ? el("div", { class: "dim small", text: `Último envio: ${dateTime(s.last_sent_at)}` }) : null), el("td", {}, fr)) };
    });
    const result = el("div", { class: "test-result" });
    const testBtn = el("button", { class: "btn btn-secondary", type: "button", onclick: async () => {
      testBtn.disabled = true; clear(result);
      try {
        const r = await api("/api/notifications/test", { method: "POST" });
        result.append(r.status === "accepted" ? alertBox("success", "E-mail aceito pelo provedor.", `Destino: ${r.to}. Identificador: ${r.message_id || "—"}. A entrega na caixa de entrada depende do servidor do destinatário.`)
          : alertBox("warning", "Nada foi enviado.", "O servidor está em modo console: o e-mail foi apenas escrito no log."));
      } catch (err) {
        result.append(alertBox("error", err.status === 429 ? "Nada foi enviado." : "O provedor recusou ou falhou ao enviar.", err.body?.error || err.message));
      } finally { testBtn.disabled = false; logs.replaceChildren(await logsTable()); }
    } }, icon("send", "icon-sm"), "Enviar e-mail de teste");
    const logs = el("div", {}, await logsTable());
    clear(host).append(
      el("header", { class: "card-head notif-head" }, el("div", {}, el("h2", { text: "Notificações por e-mail" }),
        el("p", { class: "card-sub", text: `Para ${data.email}, neste workspace. Alertas podem chegar na hora; relatórios, por frequência.` }))),
      providerBox(data.provider),
      ...(data.email_verified ? [] : [alertBox("warning", "Confirme seu e-mail para receber notificações.", "")]),
      el("div", { class: "table-scroll" }, el("table", { class: "table" },
        el("thead", {}, el("tr", {}, ["Receber", "Tipo", "Frequência"].map((h) => el("th", { text: h })))), el("tbody", {}, rows.map((r) => r.node)))),
      el("div", { class: "notif-actions" },
        el("button", { class: "btn btn-primary", type: "button", onclick: async () => {
          try {
            await api("/api/notifications/settings", { method: "PUT", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ settings: rows.map((r) => ({ category: r.s.category, enabled: r.en.checked, frequency: r.fr.value })) }) });
            toast("Preferências salvas.");
          } catch (err) { toast(err.message, "error"); }
        } }, "Salvar preferências"), testBtn),
      result,
      el("h3", { class: "notif-sub", text: "Seus envios recentes" }), logs);
    host.classList.remove("muted");
  } catch (err) {
    clear(host).append(errorBox("Não foi possível carregar as notificações.", err, render));
  }
}
if (host) render();       // o visitante não tem preferências próprias

// O servidor grava o último acesso em UTC; a tela mostra no fuso do navegador, como as outras datas.
const lastLogin = document.getElementById("last-login");
if (lastLogin?.dataset.utc) lastLogin.textContent = dateTime(lastLogin.dataset.utc);

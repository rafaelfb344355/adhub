"""Envio de e-mail com registro de cada tentativa (tabela email_logs).

Provedores (MAIL_BACKEND):
- acs: Azure Communication Services Email. Autenticação por ACS_CONNECTION_STRING (segredo:
  .env ou Key Vault "ACS-CONNECTION-STRING") ou por ACS_ENDPOINT + identidade gerenciada.
  O remetente (MAIL_FROM) precisa ser um endereço de um domínio verificado no recurso.
- smtp: qualquer servidor SMTP (SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, SMTP_STARTTLS).
- console (padrão sem configuração): NÃO envia; escreve o e-mail no terminal e registra
  status "logged". Nunca é apresentado como enviado.
- memory (testes): guarda em app.extensions["outbox"].

Status registrado:
- accepted: o provedor aceitou a mensagem (SMTP respondeu 250; ACS devolveu "Succeeded").
  Não significa que chegou à caixa de entrada: entrega final depende do destinatário.
- failed: erro do provedor ou de configuração (mensagem de erro guardada, sem segredos).
- logged: modo console, nada foi enviado.

Envios para vários destinatários saem um por um (ninguém vê o endereço do outro) e cada um
gera seu próprio registro. Falha de envio nunca derruba a ação principal.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid
from html import escape

from flask import current_app, has_request_context, request

from logging_config import mask_email
from security.secrets import get_secret

log = logging.getLogger("adhub.email")
ACS_TIMEOUT = 60


@dataclass
class SendResult:
    to: str
    status: str                  # accepted | failed | logged
    provider: str
    message_id: str | None = None
    provider_status: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in ("accepted", "logged")

    def to_dict(self) -> dict:
        return {"to": self.to, "status": self.status, "provider": self.provider, "message_id": self.message_id,
                "provider_status": self.provider_status, "error": self.error}


def base_url() -> str:
    """Endereço público do app para montar links (APP_BASE_URL ou o da própria requisição)."""
    configured = current_app.config.get("APP_BASE_URL")
    if configured:
        return configured.rstrip("/")
    # Comandos de terminal (ex.: seed-demo no deploy) não têm requisição: o link sai relativo.
    return request.url_root.rstrip("/") if has_request_context() else ""


def delivers() -> bool:
    """Falso no modo console: o e-mail só vai para o log e não chega a ninguém. A tela não pode dizer que enviou."""
    return current_app.config.get("MAIL_BACKEND", "console") != "console"


def provider_status() -> dict:
    """Situação da configuração, sem expor segredos (para a tela de notificações)."""
    backend = current_app.config.get("MAIL_BACKEND", "console")
    info = {"backend": backend, "sender": current_app.config.get("MAIL_FROM"), "configured": True, "missing": []}
    if backend == "acs":
        if not (get_secret("ACS_CONNECTION_STRING") or current_app.config.get("ACS_ENDPOINT")):
            info["missing"].append("ACS_CONNECTION_STRING ou ACS_ENDPOINT")
    elif backend == "smtp":
        if not current_app.config.get("SMTP_HOST"):
            info["missing"].append("SMTP_HOST")
    info["configured"] = backend in ("acs", "smtp") and not info["missing"]
    return info


def _html(paragraphs: list[str], button: tuple[str, str] | None, footer: str, extra_html: str = "") -> str:
    body = "".join(f"<p style='margin:0 0 14px'>{p}</p>" for p in paragraphs) + extra_html
    if button:
        label, url = button
        body += (f"<p style='margin:22px 0'><a href='{escape(url)}' style='background:#7C3AED;color:#fff;"
                 f"padding:11px 18px;border-radius:8px;text-decoration:none;font-weight:600'>{escape(label)}</a></p>"
                 f"<p style='margin:0 0 14px;color:#6B7280;font-size:13px'>Se o botão não funcionar, copie este endereço: "
                 f"<br>{escape(url)}</p>")
    return (f"<div style='font-family:Inter,Arial,sans-serif;font-size:15px;color:#111827;max-width:620px'>"
            f"<p style='font-weight:700;font-size:18px;margin:0 0 18px'>AdHub</p>{body}"
            f"<p style='color:#6B7280;font-size:13px;margin-top:24px'>{escape(footer)}</p></div>")


def _sanitize(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    for secret_name in ("SMTP_PASSWORD", "ACS_CONNECTION_STRING"):
        val = get_secret(secret_name)
        if val:
            text = text.replace(val, "***")
    return mask_email(text)[:500]


def _send_one(to: str, subject: str, text: str, html: str | None) -> SendResult:
    cfg = current_app.config
    backend = cfg.get("MAIL_BACKEND", "console")
    sender = cfg.get("MAIL_FROM", "AdHub <nao-responda@adhub.local>")
    try:
        if backend == "memory":
            current_app.extensions.setdefault("outbox", []).append({"to": to, "subject": subject, "text": text, "html": html})
            return SendResult(to, "accepted", "memory", message_id=f"memory-{len(current_app.extensions['outbox'])}")
        if backend == "smtp":
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = sender, to, subject
            msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1].strip("> ") or None)
            msg.set_content(text)
            if html:
                msg.add_alternative(html, subtype="html")
            with smtplib.SMTP(cfg["SMTP_HOST"], int(cfg.get("SMTP_PORT", 587)), timeout=20) as smtp:
                if cfg.get("SMTP_STARTTLS", True):
                    smtp.starttls(context=ssl.create_default_context())
                if cfg.get("SMTP_USERNAME"):
                    smtp.login(cfg["SMTP_USERNAME"], get_secret("SMTP_PASSWORD") or "")
                refused = smtp.send_message(msg)
            if refused:
                return SendResult(to, "failed", "smtp", msg["Message-ID"], error=f"Destinatário recusado pelo servidor: {refused}"[:500])
            return SendResult(to, "accepted", "smtp", msg["Message-ID"], provider_status="250")
        if backend == "acs":
            client = _acs_client()
            address = sender.split("<")[-1].strip("> ") if "<" in sender else sender
            message = {"senderAddress": address, "recipients": {"to": [{"address": to}]},
                       "content": {"subject": subject, "plainText": text, **({"html": html} if html else {})}}
            result = client.begin_send(message).result(timeout=ACS_TIMEOUT)
            status = (result or {}).get("status")
            if status == "Succeeded":
                return SendResult(to, "accepted", "acs", result.get("id"), provider_status=status)
            err = (result or {}).get("error") or {}
            return SendResult(to, "failed", "acs", (result or {}).get("id"), provider_status=status,
                              error=str(err.get("message") if isinstance(err, dict) else err)[:500] or "Falha sem detalhe do provedor.")
        # console: não envia. Em produção o corpo (com links de senha) nunca vai para o log.
        if current_app.config.get("ENV_NAME") == "production":
            log.warning("E-mail NÃO enviado (MAIL_BACKEND=console) para %s: %s", mask_email(to), subject,
                        extra={"event": "email_not_sent"})
            return SendResult(to, "logged", "console")
        print(f"\n===== E-MAIL NÃO ENVIADO (MAIL_BACKEND=console) =====\nPara: {to}\nAssunto: {subject}\n\n{text}\n"
              "======================================================\n", flush=True)
        return SendResult(to, "logged", "console")
    except Exception as exc:   # e-mail é acessório: nunca quebra o fluxo principal
        log.warning("Falha ao enviar e-mail (%s) para %s", backend, mask_email(to), extra={"event": "email_failed"})
        return SendResult(to, "failed", backend, error=_sanitize(exc))


def _acs_client():
    from azure.communication.email import EmailClient
    conn = get_secret("ACS_CONNECTION_STRING")
    if conn:
        return EmailClient.from_connection_string(conn)
    endpoint = current_app.config.get("ACS_ENDPOINT")
    if not endpoint:
        raise RuntimeError("Azure Communication Services não configurado: defina ACS_CONNECTION_STRING ou ACS_ENDPOINT.")
    from azure.identity import DefaultAzureCredential
    return EmailClient(endpoint, DefaultAzureCredential())


def _record(r: SendResult, subject: str, kind: str, workspace_id: int | None, user_id: int | None) -> None:
    try:
        from database.connection import get_session
        from database.models import EmailLog
        s = get_session()
        s.add(EmailLog(workspace_id=workspace_id, user_id=user_id, kind=kind, to_address=r.to[:254], subject=subject[:255],
                       provider=r.provider, status=r.status, provider_message_id=r.message_id,
                       provider_status=r.provider_status, error=r.error))
        s.commit()
    except Exception:
        log.exception("Não foi possível registrar o envio de e-mail")


def send_many(recipients: list[str], subject: str, text: str, html: str | None = None, *, kind: str = "generic",
              workspace_id: int | None = None, user_ids: dict | None = None) -> list[SendResult]:
    results = []
    for to in dict.fromkeys(r.strip() for r in recipients if r and "@" in r):     # sem repetidos
        r = _send_one(to, subject, text, html)
        _record(r, subject, kind, workspace_id, (user_ids or {}).get(to))
        log.info("E-mail %s: %s via %s", kind, r.status, r.provider, extra={"event": "email", "workspace_id": workspace_id})
        results.append(r)
    return results


def send(to: str, subject: str, text: str, html: str | None = None, *, kind: str = "generic",
         workspace_id: int | None = None, user_id: int | None = None) -> bool:
    """Compatível com o uso anterior: True se aceito pelo provedor (ou registrado em modo console)."""
    res = send_many([to], subject, text, html, kind=kind, workspace_id=workspace_id, user_ids={to: user_id})
    return bool(res) and res[0].ok


# --------------------------------------------------------------------------- mensagens

def send_verification(user, link: str) -> bool:
    text = (f"Olá, {user.name}.\n\nConfirme seu e-mail no AdHub abrindo o link abaixo (válido por 3 dias):\n{link}\n\n"
            "Convites para workspaces compartilhados só ficam disponíveis depois da confirmação.\n\n"
            "Se você não criou esta conta, ignore este e-mail.")
    html = _html([f"Olá, {escape(user.name)}.", "Confirme seu e-mail para usar o AdHub por completo. "
                  "Convites para workspaces compartilhados só ficam disponíveis depois da confirmação."],
                 ("Confirmar e-mail", link), "Se você não criou esta conta, ignore este e-mail. O link vale por 3 dias.")
    return send(user.email, "Confirme seu e-mail no AdHub", text, html, kind="verification", user_id=user.id)


def send_password_reset(user, link: str) -> bool:
    text = (f"Olá, {user.name}.\n\nRecebemos um pedido para redefinir sua senha no AdHub. "
            f"Abra o link abaixo em até 1 hora:\n{link}\n\n"
            "O link só funciona uma vez. Se você não pediu, ignore este e-mail: sua senha continua a mesma.")
    html = _html([f"Olá, {escape(user.name)}.", "Recebemos um pedido para redefinir sua senha no AdHub."],
                 ("Criar nova senha", link),
                 "O link vale por 1 hora e só funciona uma vez. Se você não pediu, ignore este e-mail.")
    return send(user.email, "Redefinição de senha do AdHub", text, html, kind="reset", user_id=user.id)


def send_invitation(email: str, inviter_name: str, workspace_name: str, role_label: str, link: str,
                    has_account: bool) -> bool:
    action = "Entre no AdHub" if has_account else "Crie sua conta no AdHub com este e-mail"
    text = (f"{inviter_name} convidou você para o workspace \"{workspace_name}\" no AdHub, como {role_label}.\n\n"
            f"{action} e aceite o convite na página Workspaces:\n{link}\n\n"
            "Se você não esperava este convite, ignore este e-mail.")
    html = _html([f"<strong>{escape(inviter_name)}</strong> convidou você para o workspace "
                  f"<strong>{escape(workspace_name)}</strong> no AdHub, como {escape(role_label)}.",
                  f"{escape(action)} e aceite o convite na página Workspaces."],
                 ("Ver convite" if has_account else "Criar conta", link),
                 "Se você não esperava este convite, ignore este e-mail.")
    return send(email, f"Convite para o workspace {workspace_name} no AdHub", text, html, kind="invitation")

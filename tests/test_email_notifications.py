"""E-mail: SMTP real (servidor local aiosmtpd), Azure Communication Services (SDK simulado), console,
registro de envios, preferências, alertas imediatos e resumos periódicos."""
import socket
import time

import pandas as pd
import pytest

from tests.conftest import json_req, login, logout
from tests.test_imports_api import upload


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def smtp_server():
    from aiosmtpd.controller import Controller

    class Handler:
        def __init__(self):
            self.messages = []

        async def handle_DATA(self, server, session, envelope):
            self.messages.append({"from": envelope.mail_from, "to": envelope.rcpt_tos, "data": envelope.content.decode("utf8", "replace")})
            return "250 OK"
    h = Handler()
    port = _free_port()
    c = Controller(h, hostname="127.0.0.1", port=port)
    c.start()
    yield port, h
    c.stop()


def _logs(app):
    with app.app_context():
        from database.connection import get_session
        from database.models import EmailLog
        return [(r.kind, r.provider, r.status, r.error) for r in get_session().query(EmailLog).order_by(EmailLog.id)]


def test_smtp_real_protocol_accepted_and_logged(app, client, smtp_server):
    port, handler = smtp_server
    app.config.update(MAIL_BACKEND="smtp", SMTP_HOST="127.0.0.1", SMTP_PORT=port, SMTP_STARTTLS=False, SMTP_USERNAME=None,
                      MAIL_FROM="AdHub <alertas@adhub.test>")
    login(client)
    r = json_req(client, "POST", "/api/notifications/test")
    body = r.get_json()
    assert r.status_code == 200 and body["status"] == "accepted" and body["provider"] == "smtp" and body["message_id"]
    assert len(handler.messages) == 1 and handler.messages[0]["to"] == ["ana@orga.com"]
    assert "E-mail de teste" in handler.messages[0]["data"] and "text/html" in handler.messages[0]["data"]
    assert ("test", "smtp", "accepted", None) in _logs(app)


def test_smtp_failure_is_reported_not_hidden(app, client):
    app.config.update(MAIL_BACKEND="smtp", SMTP_HOST="127.0.0.1", SMTP_PORT=_free_port(), SMTP_STARTTLS=False)
    login(client)
    r = json_req(client, "POST", "/api/notifications/test")
    assert r.status_code == 502 and r.get_json()["status"] == "failed" and r.get_json()["error"]
    assert _logs(app)[-1][2] == "failed"


def test_console_never_claims_sent(app, client):
    app.config.update(MAIL_BACKEND="console")
    login(client)
    body = json_req(client, "POST", "/api/notifications/test").get_json()
    assert body["status"] == "logged" and body["provider"] == "console"
    st = client.get("/api/notifications/settings").get_json()["provider"]
    assert st["backend"] == "console" and st["configured"] is False


class _FakePoller:
    def __init__(self, result):
        self._r = result

    def result(self, timeout=None):
        return self._r


def test_acs_sdk_message_shape_and_status(app, client, monkeypatch):
    sent = []

    class FakeClient:
        def begin_send(self, message):
            sent.append(message)
            return _FakePoller({"id": "op-123", "status": "Succeeded", "error": None})

    from azure.communication.email import EmailClient
    monkeypatch.setattr(EmailClient, "from_connection_string", staticmethod(lambda conn: FakeClient()))
    monkeypatch.setenv("ACS_CONNECTION_STRING", "endpoint=https://x.communication.azure.com/;accesskey=segredo")
    app.config.update(MAIL_BACKEND="acs", MAIL_FROM="AdHub <DoNotReply@exemplo.azurecomm.net>")
    login(client)
    body = json_req(client, "POST", "/api/notifications/test").get_json()
    assert body["status"] == "accepted" and body["message_id"] == "op-123" and body["provider_status"] == "Succeeded"
    m = sent[0]
    assert m["senderAddress"] == "DoNotReply@exemplo.azurecomm.net"
    assert m["recipients"]["to"] == [{"address": "ana@orga.com"}]
    assert m["content"]["plainText"] and m["content"]["html"]


def test_acs_failure_and_secret_not_leaked(app, client, monkeypatch):
    class FakeClient:
        def begin_send(self, message):
            raise RuntimeError("auth failed for endpoint=https://x;accesskey=segredo-super")

    from azure.communication.email import EmailClient
    monkeypatch.setattr(EmailClient, "from_connection_string", staticmethod(lambda conn: FakeClient()))
    monkeypatch.setenv("ACS_CONNECTION_STRING", "endpoint=https://x;accesskey=segredo-super")
    app.config.update(MAIL_BACKEND="acs")
    login(client)
    r = json_req(client, "POST", "/api/notifications/test")
    assert r.status_code == 502 and "segredo-super" not in r.get_data(as_text=True)
    assert "segredo-super" not in str(_logs(app))


def test_send_many_individual_and_deduplicated(app):
    with app.test_request_context("/"):
        from services import email_service
        res = email_service.send_many(["a@x.com", "b@x.com", "a@x.com", "sem-arroba"], "Assunto", "Texto", kind="test")
    assert [r.to for r in res] == ["a@x.com", "b@x.com"]
    assert [m["to"] for m in app.extensions["outbox"]] == ["a@x.com", "b@x.com"]


def test_preferences_validation(client):
    login(client)
    st = client.get("/api/notifications/settings").get_json()["settings"]
    crit = next(s for s in st if s["category"] == "critical_alerts")
    assert crit["enabled"] and crit["frequency"] == "immediate"                  # padrão: só alertas críticos
    bad = json_req(client, "PUT", "/api/notifications/settings", {"settings": [{"category": "financial_summary", "enabled": True, "frequency": "immediate"}]})
    assert bad.status_code == 400
    ok = json_req(client, "PUT", "/api/notifications/settings", {"settings": [{"category": "financial_summary", "enabled": True, "frequency": "weekly"}]})
    assert next(s for s in ok.get_json()["settings"] if s["category"] == "financial_summary")["enabled"]


def _loss_data(client):
    days = pd.date_range("2024-01-01", periods=60)
    lines = ["date,platform,campaign_name,ad_spend,revenue,conversions"]
    for i, d in enumerate(days):
        lines.append(f"{d.date()},Google,Ruim,{200 if i >= 30 else 100},{150 if i >= 30 else 300},{3 if i >= 30 else 5}")
        lines.append(f"{d.date()},Google,Boa,100,500,10")
    upload(client, "\n".join(lines).encode())


def test_immediate_alert_email_and_digest(app, client):
    login(client)
    _loss_data(client)
    client.get("/api/alerts")                                                   # avalia e cria alertas
    mails = [m for m in app.extensions.get("outbox", []) if m["subject"].startswith("[AdHub]") and "alerta" in m["subject"]]
    assert "(s)" not in mails[0]["subject"] + mails[0]["text"] + mails[0]["html"]   # "1 alerta", "2 alertas"
    assert mails and mails[0]["to"] == "ana@orga.com" and "Recomendação" in mails[0]["html"]
    assert "não prejuízos confirmados" in mails[0]["text"]
    json_req(client, "PUT", "/api/notifications/settings", {"settings": [
        {"category": "financial_summary", "enabled": True, "frequency": "daily"},
        {"category": "periodic_report", "enabled": True, "frequency": "daily"}]})
    with app.test_request_context("/"):
        from services import notification_service
        st1 = notification_service.run_digests()
        st2 = notification_service.run_digests()                               # já enviado hoje: nada novo
    assert st1["emails"] == 1 and st2["emails"] == 0
    digest = [m for m in app.extensions["outbox"] if "Resumo de" in m["subject"]][-1]
    assert "Resultado sobre a mídia (não é lucro)" in digest["text"] and "Investimento" in digest["text"]


def test_logs_only_own(app, client):
    login(client)
    json_req(client, "POST", "/api/notifications/test")
    assert client.get("/api/notifications/logs").get_json()["pagination"]["total"] >= 1
    logout(client)
    login(client, email="bruno@orgb.com")
    assert client.get("/api/notifications/logs").get_json()["logs"] == []

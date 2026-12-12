"""Fase 7: verificações de segurança de ponta a ponta (cabeçalhos, CORS, trava do backend,
dados sensíveis fora dos logs, validação de entrada, isolamento entre workspaces)."""
import logging

import pytest

from app import create_app
from tests.conftest import PASSWORD, csrf_token, json_req, login, personal_ws


def test_health_route_public_without_data(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.get_json() == {"status": "ok", "database": "ok"}


def test_security_headers_present(client):
    r = client.get("/login")
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["X-Content-Type-Options"] == "nosniff"
    assert "Strict-Transport-Security" not in r.headers          # só em produção (HTTPS)


def test_cors_only_for_listed_origins():
    app = create_app("testing", {"CORS_ORIGINS": ["https://front.exemplo.com"]})
    c = app.test_client()
    ok = c.open("/api/workspaces", method="OPTIONS", headers={"Origin": "https://front.exemplo.com",
                                                               "Access-Control-Request-Method": "GET"})
    assert ok.headers["Access-Control-Allow-Origin"] == "https://front.exemplo.com"
    assert ok.headers["Access-Control-Allow-Credentials"] == "true"
    bad = c.open("/api/workspaces", method="OPTIONS", headers={"Origin": "https://malicioso.com",
                                                                "Access-Control-Request-Method": "GET"})
    assert "Access-Control-Allow-Origin" not in bad.headers
    # CORS não substitui login: a origem autorizada sem sessão continua recebendo 401
    assert c.get("/api/workspaces", headers={"Origin": "https://front.exemplo.com"}).status_code == 401


def test_backend_gate_requires_frontend_key():
    app = create_app("testing", {"FRONTEND_SHARED_SECRET": "s3gr3do-compartilhado"})
    c = app.test_client()
    assert c.get("/health").status_code == 200                       # sonda do App Service continua livre
    assert c.get("/login").status_code == 403
    assert c.get("/login", headers={"X-Frontend-Key": "errado"}).status_code == 403
    assert c.get("/login", headers={"X-Frontend-Key": "s3gr3do-compartilhado"}).status_code == 200


def test_passwords_and_tokens_never_logged(app, client, caplog):
    with caplog.at_level(logging.DEBUG):
        login(client)                                                  # login com senha
        client.post("/logout", data={"csrf_token": csrf_token(client, "/dashboard")})
        client.post("/esqueci-senha", data={"email": "ana@orga.com", "csrf_token": csrf_token(client, "/esqueci-senha")})
    text = "\n".join(r.getMessage() + str(getattr(r, "__dict__", "")) for r in caplog.records)
    assert PASSWORD not in text
    sent = [m for m in app.extensions.get("outbox", []) if "redefinir" in m["subject"].lower() or "senha" in m["subject"].lower()]
    assert sent, "e-mail de redefinição deveria ter sido gerado"
    import re
    token = re.search(r"/redefinir-senha/([A-Za-z0-9._-]+)", sent[-1]["text"]).group(1)
    assert token not in text and "ana@orga.com" not in text           # e-mail mascarado nos logs


def test_csrf_required_on_api_writes(client):
    login(client)
    r = client.put("/api/me/theme", json={"theme": "light"})          # sem X-CSRFToken
    assert r.status_code == 400


@pytest.mark.parametrize("url,body", [
    ("/api/alerts/settings", {"categories": {"spend_up_no_revenue": {"threshold": "abc"}}}),
    ("/api/alerts/settings", {"categories": {"spend_up_no_revenue": {"threshold": 5000}}}),
    ("/api/alerts/settings", {"window_days": 9}),
    ("/api/notifications/settings", {"settings": [{"category": "inexistente", "enabled": True, "frequency": "daily"}]}),
    ("/api/notifications/settings", {"settings": [{"category": "weekly_report", "enabled": True, "frequency": "immediate"}]}),
])
def test_invalid_input_rejected(client, url, body):
    login(client)
    r = json_req(client, "PUT", url, body)
    assert r.status_code == 400 and "error" in r.get_json()


def test_cannot_touch_other_workspace_by_id(app, client):
    """Um workspace_id de outra pessoa enviado pelo cliente é ignorado/recusado pelo backend."""
    with app.app_context():
        other = personal_ws("bruno@orgb.com")
    login(client)
    assert json_req(client, "POST", f"/api/workspaces/{other}/switch").status_code in (403, 404)
    r = client.get(f"/api/finance/summary?workspace_id={other}")
    assert r.status_code in (200, 400, 404)                            # parâmetro ignorado: usa o workspace da sessão
    if r.status_code == 200:
        with app.app_context():
            mine = personal_ws("ana@orga.com")
        assert r.get_json().get("workspace_id", mine) in (mine, None)


def test_email_link_tokens_masked_in_access_log(client, caplog):
    with caplog.at_level(logging.INFO, logger="adhub.request"):
        client.get("/redefinir-senha/TOKENSECRETO123abc")
        client.get("/verificar-email/OUTROTOKEN456def")
    text = "\n".join(f"{r.getMessage()} {getattr(r, 'path', '')}" for r in caplog.records)
    assert "TOKENSECRETO" not in text and "OUTROTOKEN" not in text
    assert "/redefinir-senha/***" in text

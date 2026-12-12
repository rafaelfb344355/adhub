"""Itens exigidos pelo deploy no Azure App Service."""
from flask import request

from app import create_app


def test_healthz_is_public_and_checks_db(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.get_json() == {"status": "ok", "database": "ok"}


def test_proxyfix_uses_forwarded_client_ip():
    app = create_app("testing", {"PROXY_HOPS": 1})

    @app.get("/_ip")
    def _ip():
        return {"ip": request.remote_addr, "scheme": request.scheme}

    r = app.test_client().get("/_ip", headers={"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"})
    assert r.get_json() == {"ip": "203.0.113.7", "scheme": "https"}


def test_without_proxyfix_forwarded_headers_are_ignored(app):
    @app.get("/_ip2")
    def _ip2():
        return {"ip": request.remote_addr}

    r = app.test_client().get("/_ip2", headers={"X-Forwarded-For": "203.0.113.7"})
    assert r.get_json()["ip"] != "203.0.113.7"   # sem proxy declarado, o cabeçalho não é confiável


def test_azure_sdks_import():
    import azure.identity  # noqa: F401
    import azure.keyvault.secrets  # noqa: F401
    import azure.storage.blob  # noqa: F401

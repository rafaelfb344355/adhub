"""Correções estruturais: identificador de requisição, erros JSON, paginação, moeda por linha, finanças no banco."""
import logging

from tests.conftest import json_req, login
from tests.test_imports_api import upload


def test_request_id_echoed_and_generated(client):
    r = client.get("/healthz", headers={"X-Request-ID": "abc12345-proxy"})
    assert r.headers["X-Request-ID"] == "abc12345-proxy"
    r = client.get("/healthz", headers={"X-Request-ID": "inválido com espaço"})
    assert len(r.headers["X-Request-ID"]) == 32                       # gerado: cabeçalho inválido é ignorado


def test_unhandled_api_error_is_json_without_internals(app, client, caplog):
    @app.get("/api/_explode")
    def _explode():
        raise RuntimeError("segredo interno: senha=123")
    login(client)
    with caplog.at_level(logging.ERROR, logger="adhub.error"):
        r = client.get("/api/_explode")
    body = r.get_json()
    assert r.status_code == 500 and "segredo" not in r.get_data(as_text=True)
    assert body["request_id"] == r.headers["X-Request-ID"]


def test_email_masked_in_logs():
    from logging_config import mask_email
    assert mask_email("falha para ana.souza@empresa.com") == "falha para a***@empresa.com"


def test_imports_pagination(client):
    login(client)
    for i in range(3):
        upload(client, f"date,platform,ad_spend\n2024-01-0{i + 1},Google,{10 + i}\n".encode(), f"f{i}.csv")
    r = client.get("/api/imports?page=2&per_page=2").get_json()
    assert len(r["imports"]) == 1 and r["pagination"] == {"page": 2, "per_page": 2, "total": 3, "pages": 2}
    assert client.get("/api/imports?per_page=9999").get_json()["pagination"]["per_page"] == 100


def test_mixed_currency_file_is_kept_and_converted(client):
    login(client)
    raw = b"date,platform,ad_spend,revenue,moeda\n2024-01-01,Google,100,300,BRL\n2024-01-02,Google,10,30,USD\n"
    assert upload(client, raw).get_json()["rows_imported"] == 2
    ov = client.get("/api/dashboard/overview").get_json()
    assert ov["kpis"]["ad_spend"] == 100                               # USD fora até ter cotação
    json_req(client, "POST", "/api/workspaces/current/rates", {"currency": "USD", "rate": 5, "valid_from": "2024-01-01"})
    ov = client.get("/api/dashboard/overview").get_json()
    assert ov["kpis"]["ad_spend"] == 150 and ov["kpis"]["revenue"] == 450


def test_finance_columns_persisted(client, app):
    login(client)
    raw = "data;plataforma;produto;investimento;receita;custo_produtos;novos_clientes\n01/01/2024;Google;Kit A;100;500;200;4\n".encode()
    assert upload(client, raw).status_code == 201
    with app.app_context():
        from database.repositories import CampaignRepository
        from database.connection import get_session
        from database.models import User
        from database.repositories import WorkspaceRepository
        uid = get_session().query(User).filter_by(email="ana@orga.com").one().id
        df = CampaignRepository.load_frame(WorkspaceRepository.personal_of(uid).id)
    assert df["product"].iloc[0] == "Kit A" and df["cogs"].iloc[0] == 200 and df["new_customers"].iloc[0] == 4


def test_theme_preference_saved_in_account(client):
    login(client)
    assert 'data-theme-server' not in client.get("/dashboard").get_data(as_text=True)
    assert json_req(client, "PUT", "/api/me/theme", {"theme": "light"}).status_code == 200
    html = client.get("/dashboard").get_data(as_text=True)
    assert 'data-theme-server="light"' in html and "theme-init.js" in html and 'id="theme-btn"' in html
    assert json_req(client, "PUT", "/api/me/theme", {"theme": "azul"}).status_code == 400
    json_req(client, "PUT", "/api/me/theme", {"theme": "system"})
    assert 'data-theme-server' not in client.get("/dashboard").get_data(as_text=True)

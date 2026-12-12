import os
import re

import pytest

from app import create_app
from services.auth_service import create_user

PASSWORD = "senha-segura-123"


# Para rodar a suíte inteira contra PostgreSQL: ADHUB_TEST_DATABASE_URL=postgresql+psycopg2://...
# (o RLS fica desligado nessa execução porque vários testes leem o banco fora de uma requisição;
# o RLS tem testes próprios em test_rls_postgres.py).
PG_URL = os.getenv("ADHUB_TEST_DATABASE_URL")


def reset_pg(url):
    from sqlalchemy import create_engine

    from database.rls import drop_all_tables
    eng = create_engine(url)
    drop_all_tables(eng)
    eng.dispose()


@pytest.fixture()
def app(tmp_path):
    overrides = {"UPLOAD_FOLDER": str(tmp_path / "uploads")}
    if PG_URL:
        reset_pg(PG_URL)
        overrides.update(SQLALCHEMY_DATABASE_URI=PG_URL, RLS_ENABLED=False)
    app = create_app("testing", overrides)

    with app.app_context():
        create_user("ana@orga.com", "Ana", PASSWORD, "Empresa A", verified=True)
        create_user("vera@orga.com", "Vera", PASSWORD, "Empresa A", verified=True)
        create_user("bruno@orgb.com", "Bruno", PASSWORD, "Empresa B", verified=True)
    yield app
    from database.connection import get_engine
    get_engine().dispose()


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf_token(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login(client, email="ana@orga.com", password=PASSWORD, follow=False, next_url=""):
    token = csrf_token(client)
    return client.post(f"/login{next_url}", data={"email": email, "password": password, "csrf_token": token},
                       follow_redirects=follow)


def api_token(client):
    html = client.get("/dashboard").get_data(as_text=True)
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def personal_ws(email):
    """Id do workspace pessoal de um usuário (usar dentro de app.app_context())."""
    from database.repositories import UserRepository, WorkspaceRepository
    return WorkspaceRepository.personal_of(UserRepository.by_email(email).id).id


def logout(client):
    client.post("/logout", data={"csrf_token": csrf_token(client, "/dashboard")})


def json_req(client, method, url, body=None):
    return client.open(url, method=method, json=body or {}, headers={"X-CSRFToken": api_token(client)})


def share_with(client, owner_email, invitee_email, role="member", name="Equipe"):
    """Cria um workspace compartilhado (como owner), convida e aceita. Termina logado como o owner, no compartilhado."""
    login(client, email=owner_email)
    ws_id = json_req(client, "POST", "/api/workspaces", {"name": name}).get_json()["id"]
    inv = json_req(client, "POST", "/api/workspaces/current/invitations", {"email": invitee_email, "role": role}).get_json()
    logout(client)
    login(client, email=invitee_email)
    json_req(client, "POST", f"/api/invitations/{inv['id']}/accept", {})
    logout(client)
    login(client, email=owner_email)
    json_req(client, "POST", f"/api/workspaces/{ws_id}/switch")
    return ws_id

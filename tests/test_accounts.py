"""Contas: confirmação de e-mail, recuperação de senha, sessões, convites por e-mail,
transferência de propriedade e exclusão de conta."""
import re
from pathlib import Path

from tests.conftest import PASSWORD, csrf_token, json_req, login, logout, share_with

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "global_ads_performance_dataset.csv"


def outbox(app, to=None, subject=None):
    msgs = app.extensions.get("outbox", [])
    return [m for m in msgs if (to is None or m["to"] == to) and (subject is None or subject in m["subject"])]


def link_path(text, prefix):
    return prefix + text.split(prefix)[1].split()[0]


def signup(client, email, password="senha-nova-forte-1"):
    token = csrf_token(client, "/cadastro")
    return client.post("/cadastro", data={"csrf_token": token, "name": "Pessoa Nova", "company": "", "email": email,
                                          "password": password, "confirm": password})


# --------------------------------------------------------------------------- confirmação de e-mail

def test_signup_sends_verification_and_blocks_invites_until_confirmed(client, app):
    share_with(client, "ana@orga.com", "vera@orga.com")       # garante um workspace compartilhado
    inv = json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "nova@x.com", "role": "member"}).get_json()
    logout(client)
    assert signup(client, "nova@x.com").status_code == 302
    mail = outbox(app, "nova@x.com", "Confirme")
    assert len(mail) == 1 and "/verificar-email/" in mail[0]["text"]
    assert "Confirme seu e-mail" in client.get("/dashboard").get_data(as_text=True)      # aviso na tela
    r = json_req(client, "POST", f"/api/invitations/{inv['id']}/accept", {})
    assert r.status_code == 403                                                          # não aceita antes
    assert client.get(link_path(mail[0]["text"], "/verificar-email/")).status_code == 302
    assert "Confirme seu e-mail" not in client.get("/dashboard").get_data(as_text=True)
    assert json_req(client, "POST", f"/api/invitations/{inv['id']}/accept", {}).status_code == 200


def test_invalid_verification_link(client):
    r = client.get("/verificar-email/token-forjado", follow_redirects=True)
    assert "inválido ou expirado" in r.get_data(as_text=True)


def test_resend_verification(client, app):
    signup(client, "outra@x.com")
    client.post("/verificar-email/reenviar", data={"csrf_token": csrf_token(client, "/dashboard"), "next": "/dashboard"})
    assert len(outbox(app, "outra@x.com", "Confirme")) == 2


def test_cli_created_users_are_verified(client):
    login(client)
    assert "Confirme seu e-mail" not in client.get("/dashboard").get_data(as_text=True)


# --------------------------------------------------------------------------- recuperação de senha

def _request_reset(client, email):
    token = csrf_token(client, "/esqueci-senha")
    return client.post("/esqueci-senha", data={"csrf_token": token, "email": email}, follow_redirects=True)


def test_forgot_password_same_answer_for_unknown_email(client, app):
    a = _request_reset(client, "ninguem@x.com").get_data(as_text=True)
    b = _request_reset(client, "ana@orga.com").get_data(as_text=True)
    msg = "Se este e-mail estiver cadastrado"
    assert msg in a and msg in b
    assert outbox(app, "ninguem@x.com") == []
    assert len(outbox(app, "ana@orga.com", "Redefinição")) == 1


def test_reset_password_link_works_once_and_ends_sessions(app):
    other = app.test_client()
    login(other)                                                     # sessão aberta em outro aparelho
    assert other.get("/api/me").status_code == 200
    client = app.test_client()
    _request_reset(client, "ana@orga.com")
    path = link_path(outbox(app, "ana@orga.com", "Redefinição")[-1]["text"], "/redefinir-senha/")
    page = client.get(path)
    assert page.status_code == 200 and "Criar nova senha" in page.get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.get_data(as_text=True)).group(1)
    r = client.post(path, data={"csrf_token": token, "password": "outra-senha-forte-9", "confirm": "outra-senha-forte-9"})
    assert r.status_code == 302
    assert other.get("/api/me").status_code == 401                  # sessão antiga encerrada
    assert login(client, password="outra-senha-forte-9").status_code == 302
    assert login(app.test_client(), password=PASSWORD).status_code == 401
    assert app.test_client().get(path).status_code == 400            # o mesmo link não vale de novo


def test_reset_password_rejects_forged_token(client):
    r = client.get("/redefinir-senha/forjado")
    assert r.status_code == 400 and "expirou ou já foi usado" in r.get_data(as_text=True)


def test_change_password_ends_other_sessions_only(app):
    mine, other = app.test_client(), app.test_client()
    login(mine)
    login(other)
    token = csrf_token(mine, "/configuracoes")
    r = mine.post("/configuracoes/senha", data={"csrf_token": token, "current": PASSWORD,
                                                 "new": "senha-trocada-123", "confirm": "senha-trocada-123"})
    assert r.status_code == 302
    assert mine.get("/api/me").status_code == 200
    assert other.get("/api/me").status_code == 401


# --------------------------------------------------------------------------- convites por e-mail

def test_invite_sends_email_with_link(client, app):
    login(client)
    json_req(client, "POST", "/api/workspaces", {"name": "Time"})
    r = json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "vera@orga.com", "role": "admin"})
    assert r.status_code == 201 and r.get_json()["email_sent"] is True
    mail = outbox(app, "vera@orga.com", "Convite")[-1]
    assert "Time" in mail["subject"] and "Administrador" in mail["text"] and "/workspaces" in mail["text"]
    r = json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "semconta@x.com", "role": "member"})
    assert "/cadastro?email=semconta@x.com" in outbox(app, "semconta@x.com")[-1]["text"]


# --------------------------------------------------------------------------- transferência

def test_transfer_ownership(client, app):
    share_with(client, "ana@orga.com", "vera@orga.com")
    with app.app_context():
        from database.repositories import UserRepository
        vera = UserRepository.by_email("vera@orga.com").id
    r = json_req(client, "POST", "/api/workspaces/current/transfer", {"user_id": vera})
    assert r.status_code == 200
    roles = {m["email"]: m["role"] for m in r.get_json()["members"]}
    assert roles == {"ana@orga.com": "admin", "vera@orga.com": "owner"}
    assert json_req(client, "POST", "/api/workspaces/current/transfer", {"user_id": vera}).status_code == 403
    personal = client.get("/api/workspaces").get_json()["workspaces"][0]["id"]
    json_req(client, "POST", f"/api/workspaces/{personal}/switch")
    assert json_req(client, "POST", "/api/workspaces/current/transfer", {"user_id": vera}).status_code == 403


# --------------------------------------------------------------------------- exclusão de conta

def _delete_account(client, password=PASSWORD, confirm="EXCLUIR"):
    token = csrf_token(client, "/configuracoes")
    return client.post("/configuracoes/excluir-conta", data={"csrf_token": token, "password": password, "confirm": confirm},
                       follow_redirects=True)


def test_delete_account_blocked_while_owning_shared_with_members(client):
    share_with(client, "ana@orga.com", "vera@orga.com")
    html = _delete_account(client).get_data(as_text=True)
    assert "transfira a propriedade" in html
    assert client.get("/api/me").status_code == 200


def test_delete_account_wrong_password_keeps_account(client):
    login(client)
    assert "Senha incorreta" in _delete_account(client, password="errada-123456").get_data(as_text=True)
    assert client.get("/api/me").status_code == 200


def test_delete_account_removes_personal_data_keeps_shared_imports(client, app):
    share_with(client, "ana@orga.com", "vera@orga.com")          # Ana dona, Vera membro
    logout(client)
    login(client, email="vera@orga.com")
    ws = [w for w in client.get("/api/workspaces").get_json()["workspaces"] if w["kind"] == "shared"][0]["id"]
    json_req(client, "POST", f"/api/workspaces/{ws}/switch")
    up = client.post("/api/imports", data={"file": (SAMPLE.open("rb"), SAMPLE.name)}, content_type="multipart/form-data",
                     headers={"X-CSRFToken": csrf_token(client, "/dashboard")})
    assert up.status_code == 201
    shared_ds = up.get_json()["id"]
    personal = client.get("/api/workspaces").get_json()["workspaces"][0]["id"]
    json_req(client, "POST", f"/api/workspaces/{personal}/switch")
    json_req(client, "POST", "/api/imports/demo")
    html = _delete_account(client).get_data(as_text=True)
    assert "foram excluídos" in html
    assert login(client, email="vera@orga.com").status_code == 401
    with app.app_context():
        from database.connection import get_session
        from database.models import Dataset, User, Workspace
        s = get_session()
        assert s.query(User).filter_by(email="vera@orga.com").first() is None
        assert s.get(Workspace, personal) is None
        ds = s.get(Dataset, shared_ds)
        assert ds is not None and ds.uploaded_by is None              # a base do workspace compartilhado fica
    login(client)                                                     # Ana continua vendo a base
    json_req(client, "POST", f"/api/workspaces/{ws}/switch")
    assert any(i["id"] == shared_ds for i in client.get("/api/imports").get_json()["imports"])


def test_session_of_deleted_account_does_not_open_the_next_one(app):
    """A-10: o SQLite reaproveita o id; a sessão esquecida da conta excluída não pode valer para a nova."""
    forgotten, other = app.test_client(), app.test_client()
    signup(forgotten, "antiga@x.com")
    login(other, email="antiga@x.com", password="senha-nova-forte-1")
    _delete_account(other, password="senha-nova-forte-1")
    signup(other, "proxima@x.com")
    assert other.get("/api/me").status_code == 200
    assert forgotten.get("/api/me").status_code == 401


def test_old_account_keeps_session_version_zero(app, client):
    with app.app_context():
        from database.connection import get_session
        from database.repositories import UserRepository
        UserRepository.by_email("ana@orga.com").session_version = 0
        get_session().commit()
    login(client)
    assert client.get("/api/me").status_code == 200


def test_expired_session_asks_for_login_instead_of_csrf_error(client):
    """A-02: sem sessão, a proteção CSRF responde antes da checagem de login."""
    r = client.post("/api/goals", json={}, headers={"X-CSRFToken": "velho"})
    assert r.status_code == 401 and "sessão terminou" in r.get_json()["error"]
    r = client.post("/configuracoes/perfil", data={"name": "Ana"}, headers={"Referer": "http://localhost/configuracoes?x=1"})
    assert r.status_code == 302 and r.headers["Location"] == "/login?next=/configuracoes?x%3D1"
    assert "não foi salva" in client.get(r.headers["Location"]).get_data(as_text=True)
    r = client.post("/logout")
    assert r.status_code == 302 and r.headers["Location"] == "/login"
    r = client.post("/login?next=/metas", data={"email": "ana@orga.com"})
    assert r.status_code == 302 and r.headers["Location"] == "/login?next=/metas"


def test_login_explains_that_the_session_ended(client):
    """V-78: a tela aberta recebe 401 da API e vai ao login com o motivo."""
    notice = "Sua sessão terminou. Entre de novo para continuar."
    assert notice in client.get("/login?motivo=sessao&next=/dashboard").get_data(as_text=True)
    assert notice not in client.get("/login?next=/dashboard").get_data(as_text=True)


def test_csrf_mismatch_with_valid_session_is_in_portuguese(client):
    login(client)
    r = client.post("/api/goals", json={}, headers={"X-CSRFToken": "velho"})
    assert r.status_code == 400 and "Recarregue" in r.get_json()["error"]
    r = client.post("/configuracoes/perfil", data={"name": "Ana"})
    assert r.status_code == 400 and "desatualizada" in r.get_data(as_text=True)
    r = client.post("/login", data={"email": "ana@orga.com"})      # segundo clique em Entrar
    assert r.status_code == 302 and r.headers["Location"] == "/dashboard"


def test_deleted_account_leaves_no_email_behind(client, app):
    """A-12: o e-mail ficava no registro de envios, no convite aceito e na auditoria."""
    login(client, email="vera@orga.com", password="errada-errada")       # falha de login também guarda o e-mail
    share_with(client, "ana@orga.com", "vera@orga.com")                   # convite enviado e aceito
    logout(client)
    login(client, email="vera@orga.com")
    _delete_account(client)
    with app.app_context():
        from sqlalchemy import text
        from database.connection import Base, get_session
        for table in Base.metadata.sorted_tables:
            rows = get_session().execute(text(f'SELECT * FROM "{table.name}"')).fetchall()
            assert not [r for r in rows if "vera@orga.com" in str(r)], table.name


def test_simultaneous_signup_is_not_a_server_error(client, app, monkeypatch):
    """A-01: no clique duplo os dois pedidos passam pela checagem de e-mail e o segundo bate no banco."""
    from database.repositories import UserRepository
    monkeypatch.setattr(UserRepository, "by_email", staticmethod(lambda email: None))
    r = signup(client, "ana@orga.com")
    assert r.status_code == 400 and "Já existe um usuário com este e-mail." in r.get_data(as_text=True)


def test_login_after_expired_form_returns_to_the_page_not_to_the_post(client, app):
    """A-13: com a senha trocada em outro navegador, o login levava a um endereço que só aceita envio de formulário."""
    login(client)
    token = csrf_token(client, "/configuracoes")
    with client.session_transaction() as s:
        s["sv"] = -1                                                   # senha trocada em outro lugar
    r = client.post("/configuracoes/perfil", data={"name": "Ana", "csrf_token": token},
                    headers={"Referer": "http://localhost/configuracoes"})
    assert r.status_code == 302 and r.headers["Location"] == "/login?next=/configuracoes"
    assert "não foi salva" in client.get("/login").get_data(as_text=True)

"""Workspaces: isolamento, compartilhamento, papéis, convites e autorização no backend."""
from pathlib import Path

import pytest
from sqlalchemy import func, select

from database.connection import get_session
from database.models import Campaign, CampaignMetric, ChatSession, Dataset, ModelResult
from tests.conftest import api_token, json_req, login, logout, personal_ws, share_with
from tests.test_imports_api import upload

SAMPLE = Path("sample_data/global_ads_performance_dataset.csv")
SMALL = b"date,platform,ad_spend,revenue,conversions,clicks,impressions\n2024-01-01,Meta,100,500,5,40,1000\n"


def switch_to(client, ws_id):
    return json_req(client, "POST", f"/api/workspaces/{ws_id}/switch")


def count(model, ws_id):
    return get_session().scalar(select(func.count()).select_from(model).where(model.workspace_id == ws_id))


# --------------------------------------------------------------------------- #
# Inventário: toda rota de dados passa pela autorização de workspace
# --------------------------------------------------------------------------- #

def test_every_data_route_is_workspace_scoped(app):
    exempt = {"auth.login", "auth.guest", "auth.logout", "auth.signup", "static", "favicon", "healthz", "auth.verify_email", "auth.resend_verification",
              "auth.forgot_password", "auth.reset_password",
              "workspaces.list_all", "workspaces.create", "workspaces.do_switch",          # operam na lista do próprio usuário
              "workspaces.my_invitations", "workspaces.respond", "dashboard.index",
              "settings.set_theme"}                                                         # preferência da própria conta
    missing = []
    for rule in app.url_map.iter_rules():
        if rule.endpoint in exempt:
            continue
        view = app.view_functions[rule.endpoint]
        if not getattr(view, "workspace_scoped", False):
            missing.append(f"{rule.rule} ({rule.endpoint})")
    assert missing == [], "Rotas sem autorização de workspace: " + ", ".join(missing)


def test_exempt_routes_still_require_login(client):
    for method, url in [("GET", "/api/workspaces"), ("POST", "/api/workspaces"), ("POST", "/api/workspaces/1/switch"),
                        ("GET", "/api/invitations"), ("POST", "/api/invitations/1/accept"), ("PUT", "/api/me/theme")]:
        r = client.open(url, method=method, json={}, headers={"X-CSRFToken": "x"})
        assert r.status_code in (400, 401), url   # 400 = CSRF antes do login; nunca 200


# --------------------------------------------------------------------------- #
# Workspace pessoal: privado
# --------------------------------------------------------------------------- #

def test_personal_workspaces_are_private(client, app):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name)
    logout(client)
    login(client, email="vera@orga.com")
    with app.app_context():
        ana_ws = personal_ws("ana@orga.com")
    assert switch_to(client, ana_ws).status_code == 404                    # não é membro
    assert client.get("/api/dashboard/overview").get_json()["meta"]["has_any_data"] is False
    assert client.get("/api/imports").get_json()["imports"] == []
    r = client.get("/api/me").get_json()
    assert r["workspace"]["id"] != ana_ws and r["workspace"]["kind"] == "personal"


def test_forged_workspace_header_is_rejected(client, app):
    login(client)
    with app.app_context():
        vera_ws = personal_ws("vera@orga.com")
    r = client.get("/api/dashboard/overview", headers={"X-Workspace-Id": str(vera_ws)})
    assert r.status_code == 409 and r.get_json()["code"] == "workspace_changed"   # nunca troca de tenant pelo cabeçalho
    me = client.get("/api/me").get_json()["workspace"]["id"]
    assert client.get("/api/dashboard/overview", headers={"X-Workspace-Id": str(me)}).status_code == 200


def test_personal_workspace_cannot_be_shared_left_or_deleted(client):
    login(client)
    assert json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "vera@orga.com"}).status_code == 403
    assert json_req(client, "POST", "/api/workspaces/current/leave").status_code == 403
    assert json_req(client, "DELETE", "/api/workspaces/current", {"confirm_name": "Meu workspace"}).status_code == 403
    assert client.get("/api/workspaces/current").get_json()["permissions"]["manage_members"] is False


# --------------------------------------------------------------------------- #
# Compartilhado: dados visíveis a todos os membros, sem misturar com os pessoais
# --------------------------------------------------------------------------- #

def test_shared_workspace_flow_and_isolation(client, app):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name)                     # base no pessoal da Ana
    logout(client)
    shared = share_with(client, "ana@orga.com", "vera@orga.com")
    assert client.get("/api/dashboard/overview").get_json()["meta"]["has_any_data"] is False   # compartilhado começa vazio
    ana_ds = upload(client, SMALL, "ana-shared.csv").get_json()["id"]
    logout(client)

    login(client, email="vera@orga.com")
    switch_to(client, shared)
    vera_ds = upload(client, SMALL.replace(b"Meta", b"Google"), "vera-shared.csv").get_json()["id"]
    ids = {d["id"] for d in client.get("/api/imports").get_json()["imports"]}
    assert ids == {ana_ds, vera_ds}                                      # vê a base da Ana e a sua
    ov = client.get("/api/dashboard/overview").get_json()
    assert ov["kpis"]["rows"] == 2                                       # nada do pessoal da Ana (1.800 linhas)
    logout(client)

    login(client)                                                        # Ana volta ao pessoal
    with app.app_context():
        switch_to(client, personal_ws("ana@orga.com"))
        assert client.get("/api/dashboard/overview").get_json()["kpis"]["rows"] == 1800
        assert count(Dataset, shared) == 2 and count(CampaignMetric, shared) == 2 and count(Campaign, shared) == 2


def test_duplicate_detection_is_per_workspace(client):
    shared = share_with(client, "ana@orga.com", "vera@orga.com")
    assert upload(client, SMALL, "a.csv").status_code == 201
    personal = [w["id"] for w in client.get("/api/workspaces").get_json()["workspaces"] if w["kind"] == "personal"][0]
    switch_to(client, personal)
    assert upload(client, SMALL, "a.csv").status_code == 201             # mesmo arquivo, outro workspace: permitido
    switch_to(client, shared)
    assert upload(client, SMALL, "a.csv").status_code == 409


def test_ml_and_agent_are_scoped_to_workspace(client, app):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name)
    assert client.get("/api/ml/classification").get_json()["status"] == "ok"
    ask = json_req(client, "POST", "/api/agent/chat", {"message": "Qual plataforma apresenta o melhor retorno?"}).get_json()
    assert "TikTok Ads" in ask["message"]["content"]
    ana_session = ask["session_id"]
    logout(client)

    shared = share_with(client, "ana@orga.com", "vera@orga.com")
    # No compartilhado (vazio), modelos e agente não enxergam o pessoal da Ana
    assert client.get("/api/ml/classification").get_json()["status"] == "empty"
    r = json_req(client, "POST", "/api/agent/chat", {"message": "Qual plataforma apresenta o melhor retorno?"}).get_json()
    assert "TikTok Ads" not in r["message"]["content"]
    assert json_req(client, "GET", f"/api/agent/sessions/{ana_session}").status_code == 404   # conversa é do outro workspace
    assert all(s["id"] != ana_session for s in client.get("/api/agent/sessions").get_json()["sessions"])
    shared_session = r["session_id"]
    logout(client)

    login(client, email="vera@orga.com")
    switch_to(client, shared)
    assert json_req(client, "GET", f"/api/agent/sessions/{shared_session}").status_code == 404  # conversas são pessoais
    with app.app_context():
        ana_ws = personal_ws("ana@orga.com")
        assert count(ChatSession, ana_ws) == 1 and count(ChatSession, shared) == 1
        assert count(ModelResult, ana_ws) >= 1 and count(ModelResult, shared) == 0   # cache da Ana não vaza


# --------------------------------------------------------------------------- #
# Papéis
# --------------------------------------------------------------------------- #

def test_member_permissions(client):
    share_with(client, "ana@orga.com", "vera@orga.com", role="member")
    logout(client)
    login(client, email="vera@orga.com")
    shared = [w for w in client.get("/api/workspaces").get_json()["workspaces"] if w["kind"] == "shared"][0]
    assert shared["role"] == "member"
    switch_to(client, shared["id"])
    assert json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "bruno@orgb.com"}).status_code == 403
    assert json_req(client, "PATCH", "/api/workspaces/current", {"name": "Hack"}).status_code == 403
    me = client.get("/api/workspaces/current").get_json()
    ana_id = [m["user_id"] for m in me["members"] if m["role"] == "owner"][0]
    assert json_req(client, "DELETE", f"/api/workspaces/current/members/{ana_id}").status_code == 403
    assert json_req(client, "PATCH", f"/api/workspaces/current/members/{ana_id}", {"role": "member"}).status_code == 403
    assert json_req(client, "DELETE", "/api/workspaces/current", {"confirm_name": "Equipe"}).status_code == 403
    assert "invitations" not in me                                         # não vê convites pendentes


def test_admin_permissions(client, app):
    shared = share_with(client, "ana@orga.com", "vera@orga.com", role="admin")
    inv = json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "bruno@orgb.com"}).get_json()
    logout(client)
    login(client, email="bruno@orgb.com")
    json_req(client, "POST", f"/api/invitations/{inv['id']}/accept")
    logout(client)
    login(client, email="vera@orga.com")
    switch_to(client, shared)
    members = {m["email"]: m for m in client.get("/api/workspaces/current").get_json()["members"]}
    ana, bruno = members["ana@orga.com"]["user_id"], members["bruno@orgb.com"]["user_id"]
    assert json_req(client, "PATCH", "/api/workspaces/current", {"name": "Equipe 2"}).status_code == 200
    assert json_req(client, "DELETE", f"/api/workspaces/current/members/{ana}").status_code == 403       # não remove o owner
    assert json_req(client, "PATCH", f"/api/workspaces/current/members/{bruno}", {"role": "owner"}).status_code == 403
    assert json_req(client, "PATCH", f"/api/workspaces/current/members/{bruno}", {"role": "admin"}).status_code == 200
    assert json_req(client, "PATCH", f"/api/workspaces/current/members/{bruno}", {"role": "member"}).status_code == 403  # admin não rebaixa admin
    assert json_req(client, "DELETE", "/api/workspaces/current", {"confirm_name": "Equipe 2"}).status_code == 403     # só owner exclui
    me = client.get("/api/me").get_json()["id"]
    assert json_req(client, "PATCH", f"/api/workspaces/current/members/{me}", {"role": "member"}).status_code == 403  # nem o próprio


def test_owner_manages_roles_and_removal_revokes_access_immediately(client, app):
    shared = share_with(client, "ana@orga.com", "vera@orga.com", role="admin")
    upload(client, SMALL, "s.csv")
    vera = [m for m in client.get("/api/workspaces/current").get_json()["members"] if m["email"] == "vera@orga.com"][0]
    assert json_req(client, "PATCH", f"/api/workspaces/current/members/{vera['user_id']}", {"role": "member"}).status_code == 200
    vera_client = app.test_client()
    login(vera_client, email="vera@orga.com")
    switch_to(vera_client, shared)
    assert vera_client.get("/api/imports").get_json()["imports"]            # tem acesso
    assert json_req(client, "DELETE", f"/api/workspaces/current/members/{vera['user_id']}").status_code == 200
    # Mesma sessão da Vera, apontando para o compartilhado: acesso cai na hora, volta ao pessoal
    assert vera_client.get("/api/imports").get_json()["imports"] == []
    assert vera_client.get("/api/me").get_json()["workspace"]["kind"] == "personal"
    assert switch_to(vera_client, shared).status_code == 404


def test_leave_and_owner_cannot_leave(client):
    shared = share_with(client, "ana@orga.com", "vera@orga.com")
    assert json_req(client, "POST", "/api/workspaces/current/leave").status_code == 403      # owner
    logout(client)
    login(client, email="vera@orga.com")
    switch_to(client, shared)
    assert json_req(client, "POST", "/api/workspaces/current/leave").status_code == 200
    assert switch_to(client, shared).status_code == 404


def test_delete_workspace_removes_everything(client, app, tmp_path):
    shared = share_with(client, "ana@orga.com", "vera@orga.com")
    upload(client, SAMPLE.read_bytes(), SAMPLE.name)
    client.get("/api/ml/classification")
    json_req(client, "POST", "/api/agent/chat", {"message": "oi"})
    assert json_req(client, "DELETE", "/api/workspaces/current", {"confirm_name": "errado"}).status_code == 400
    assert json_req(client, "DELETE", "/api/workspaces/current", {"confirm_name": "Equipe"}).status_code == 200
    with app.app_context():
        for model in (Dataset, Campaign, CampaignMetric, ModelResult, ChatSession):
            assert count(model, shared) == 0, model.__name__
    assert not list((tmp_path / "uploads").rglob(f"ws-{shared}/*"))
    assert client.get("/api/me").get_json()["workspace"]["kind"] == "personal"


# --------------------------------------------------------------------------- #
# Convites
# --------------------------------------------------------------------------- #

def test_invitation_rules(client):
    login(client)
    json_req(client, "POST", "/api/workspaces", {"name": "Equipe"})
    inv = lambda email, role="member": json_req(client, "POST", "/api/workspaces/current/invitations", {"email": email, "role": role})
    assert inv("ana@orga.com").status_code == 400                         # a si mesmo
    assert inv("nao-e-email").status_code == 400
    assert inv("vera@orga.com", "owner").status_code == 400                # papel inválido
    first = inv("vera@orga.com").get_json()
    assert inv("vera@orga.com").status_code == 400                         # duplicado
    logout(client)
    login(client, email="bruno@orgb.com")                                  # outra pessoa tenta aceitar
    assert json_req(client, "POST", f"/api/invitations/{first['id']}/accept").status_code == 404
    logout(client)
    login(client)                                                          # login volta ao workspace pessoal
    shared = [w["id"] for w in client.get("/api/workspaces").get_json()["workspaces"] if w["kind"] == "shared"][0]
    assert json_req(client, "DELETE", f"/api/workspaces/current/invitations/{first['id']}").status_code == 403  # no pessoal
    switch_to(client, shared)
    assert json_req(client, "DELETE", f"/api/workspaces/current/invitations/{first['id']}").status_code == 200
    logout(client)
    login(client, email="vera@orga.com")
    assert client.get("/api/invitations").get_json()["invitations"] == []    # revogado some
    assert json_req(client, "POST", f"/api/invitations/{first['id']}/accept").status_code == 404
    assert switch_to(client, shared).status_code == 404


def test_decline_and_invite_before_signup(client, app):
    login(client)
    json_req(client, "POST", "/api/workspaces", {"name": "Equipe"})
    json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "novato@x.com"})
    json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "vera@orga.com"})
    logout(client)
    login(client, email="vera@orga.com")
    inv = client.get("/api/invitations").get_json()["invitations"][0]
    assert json_req(client, "POST", f"/api/invitations/{inv['id']}/decline").get_json()["accepted"] is False
    assert len(client.get("/api/workspaces").get_json()["workspaces"]) == 1
    logout(client)
    # Cadastro de quem foi convidado antes de ter conta: o convite aparece
    token = client.get("/cadastro").get_data(as_text=True).split('name="csrf_token" value="')[1].split('"')[0]
    r = client.post("/cadastro", data={"csrf_token": token, "name": "Novato", "company": "", "email": "novato@x.com",
                                       "password": "senha-segura-123", "confirm": "senha-segura-123"})
    assert r.status_code == 302
    # Antes de confirmar o e-mail, o convite não aparece nem pode ser aceito
    assert client.get("/api/invitations").get_json()["invitations"] == []
    mail = [m for m in app.extensions["outbox"] if m["to"] == "novato@x.com" and "Confirme" in m["subject"]][-1]
    path = "/verificar-email/" + mail["text"].split("/verificar-email/")[1].split()[0]
    assert client.get(path).status_code == 302
    assert len(client.get("/api/invitations").get_json()["invitations"]) == 1
    assert client.get("/api/me").get_json()["workspace"]["kind"] == "personal"


# --------------------------------------------------------------------------- #
# Cadastro
# --------------------------------------------------------------------------- #

def test_signup_validations_and_disable(client, tmp_path):
    token = client.get("/cadastro").get_data(as_text=True).split('name="csrf_token" value="')[1].split('"')[0]
    base = {"csrf_token": token, "name": "X", "company": "", "email": "x@x.com", "password": "senha-segura-123"}
    assert "confirmação" in client.post("/cadastro", data={**base, "confirm": "outra"}).get_data(as_text=True)
    assert "Já existe" in client.post("/cadastro", data={**base, "email": "ana@orga.com", "confirm": base["password"]}).get_data(as_text=True)
    from app import create_app
    closed = create_app("testing", {"UPLOAD_FOLDER": str(tmp_path), "ALLOW_SIGNUP": False}).test_client()
    assert closed.get("/cadastro").status_code == 404
    assert "Criar conta" not in closed.get("/login").get_data(as_text=True)


def test_workspace_pages_render(client):
    login(client)
    html = client.get("/workspaces").get_data(as_text=True)
    assert "ws-switcher" in html and "Meu workspace" in html and 'name="workspace-id"' in html

"""Entrada de visitante na demonstração: sem senha, só consulta, conversas separadas por navegador."""
import pytest

from tests.conftest import api_token, csrf_token, login


@pytest.fixture()
def demo(app):
    app.config.update(GUEST_LOGIN=True, DEMO_EMAIL="ana@orga.com")
    owner = app.test_client()
    login(owner)
    assert owner.post("/api/imports/demo", headers={"X-CSRFToken": api_token(owner)}).status_code == 201
    return app


def enter(app):
    c = app.test_client()
    r = c.post("/visitante", data={"csrf_token": csrf_token(c)})
    assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard")
    return c, {"X-CSRFToken": api_token(c)}


def test_guest_login_is_off_by_default(client):
    assert "Entrar como visitante" not in client.get("/login").get_data(as_text=True)
    assert client.post("/visitante", data={"csrf_token": csrf_token(client)}).status_code == 404


def test_guest_sees_the_demo(demo):
    assert "Entrar como visitante" in demo.test_client().get("/login").get_data(as_text=True)
    c, _ = enter(demo)
    assert c.get("/api/dashboard/overview").get_json()["meta"]["is_demo"] is True


def test_guest_cannot_change_anything(demo):
    c, h = enter(demo)
    allowed = {"auth.logout", "ai_agent.chat", "ai_agent.delete_session", "settings.set_theme"}
    checked = 0
    for rule in demo.url_map.iter_rules():
        for method in rule.methods - {"GET", "HEAD", "OPTIONS"}:
            if rule.endpoint in allowed:
                continue
            url = rule.build({a: 1 if a.endswith("_id") else "x" for a in rule.arguments}, append_unknown=False)[1]
            assert c.open(url, method=method, headers=h).status_code == 403, (method, url)
            checked += 1
    assert checked > 25
    login_again = demo.test_client()
    assert login(login_again).status_code == 302          # a senha continua a mesma


def test_guest_theme_is_not_saved_in_the_shared_account(demo):
    from database.repositories import UserRepository
    c, h = enter(demo)
    assert c.put("/api/me/theme", json={"theme": "light"}, headers=h).status_code == 200
    with demo.app_context():
        assert UserRepository.by_email("ana@orga.com").theme is None


def test_guests_do_not_see_each_others_conversations(demo):
    a, ha = enter(demo)
    b, hb = enter(demo)
    sid = a.post("/api/agent/chat", json={"message": "Qual foi o ROAS?"}, headers=ha).get_json()["session_id"]
    assert [s["id"] for s in a.get("/api/agent/sessions").get_json()["sessions"]] == [sid]
    assert a.get(f"/api/agent/sessions/{sid}").status_code == 200
    assert b.get("/api/agent/sessions").get_json()["sessions"] == []
    assert b.get(f"/api/agent/sessions/{sid}").status_code == 404
    assert b.delete(f"/api/agent/sessions/{sid}", headers=hb).status_code == 404
    assert b.post("/api/agent/chat", json={"message": "oi", "session_id": sid}, headers=hb).status_code == 404


def test_password_login_is_not_read_only(demo):
    c = demo.test_client()
    login(c)
    assert c.post("/api/alerts/refresh", headers={"X-CSRFToken": api_token(c)}).status_code == 200

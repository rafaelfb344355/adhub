import re

from sqlalchemy import select

from app import create_app
from database.connection import get_session
from database.models import AuditLog, User
from services.auth_service import create_user
from tests.conftest import PASSWORD, csrf_token, login


def test_login_page_renders(client):
    r = client.get("/login")
    assert r.status_code == 200 and "Entrar" in r.get_data(as_text=True)


def test_protected_page_redirects_to_login(client):
    r = client.get("/dashboard")
    assert r.status_code == 302 and "/login?next=" in r.headers["Location"]


def test_protected_api_returns_401_json(client):
    r = client.get("/api/me")
    assert r.status_code == 401 and r.get_json()["error"]


def test_login_success_opens_session(client):
    r = login(client)
    assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard")
    assert client.get("/dashboard").status_code == 200
    me = client.get("/api/me").get_json()
    assert me["name"] == "Ana" and me["workspace"]["role"] == "owner" and me["workspace"]["kind"] == "personal"


def test_wrong_password_and_unknown_email_give_same_generic_message(client):
    a = login(client, password="errada-errada")
    b = login(client, email="naoexiste@x.com")
    assert a.status_code == b.status_code == 401
    for r in (a, b):
        assert "E-mail ou senha incorretos." in r.get_data(as_text=True)
    assert client.get("/dashboard").status_code == 302  # continua deslogado


def test_inactive_user_cannot_login(client, app):
    with app.app_context():
        u = get_session().scalar(select(User).where(User.email == "vera@orga.com"))
        u.is_active = False
        get_session().commit()
    assert login(client, email="vera@orga.com").status_code == 401


def test_password_is_hashed(app):
    with app.app_context():
        u = get_session().scalar(select(User).where(User.email == "ana@orga.com"))
        assert u.password_hash != PASSWORD and u.password_hash.startswith(("scrypt:", "pbkdf2:"))


def test_open_redirect_is_blocked(client):
    for bad in ("https://evil.com", "//evil.com", "javascript:alert(1)"):
        r = login(client, next_url=f"?next={bad}")
        assert r.headers["Location"].endswith("/dashboard"), bad
        client.post("/logout", data={"csrf_token": csrf_token(client, "/dashboard")})


def test_safe_next_is_honored(client):
    r = login(client, next_url="?next=/comparativo")
    assert r.headers["Location"].endswith("/comparativo")


def test_post_without_csrf_is_rejected(client):
    r = client.post("/login", data={"email": "ana@orga.com", "password": PASSWORD})
    assert r.status_code == 302 and r.headers["Location"] == "/login"     # volta ao formulário, sem entrar
    assert client.get("/api/me").status_code == 401


def test_logout_clears_session(client):
    login(client)
    client.post("/logout", data={"csrf_token": csrf_token(client, "/dashboard")})
    assert client.get("/dashboard").status_code == 302


def test_reading_data_does_not_rewrite_the_session_cookie(client):
    # Se regravasse, um pedido em andamento na hora do "Sair" devolveria a sessão.
    login(client)
    client.get("/dashboard")
    assert "Set-Cookie" not in client.get("/api/filters/options").headers
    assert "Set-Cookie" not in client.get("/api/dashboard/overview").headers


def test_logout_requires_post(client):
    assert client.get("/logout").status_code == 405


def test_user_sees_only_own_workspaces(client):
    login(client, email="bruno@orgb.com")
    page = client.get("/dashboard").get_data(as_text=True)
    assert "Empresa B" in page and "Empresa A" not in page and "Meu workspace" in page
    assert client.get("/api/workspaces").get_json()["workspaces"][0]["kind"] == "personal"


def test_session_is_dropped_when_user_is_deactivated(client, app):
    login(client)
    with app.app_context():
        u = get_session().scalar(select(User).where(User.email == "ana@orga.com"))
        u.is_active = False
        get_session().commit()
    assert client.get("/dashboard").status_code == 302


def test_audit_log_records_login_events(client, app):
    login(client, password="errada-errada")
    login(client)
    with app.app_context():
        actions = [a.action for a in get_session().scalars(select(AuditLog)).all()]
    assert "login_failed" in actions and "login" in actions


def test_security_headers_and_cookie_flags(client):
    r = client.get("/login")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    token = csrf_token(client)
    r = client.post("/login", data={"email": "ana@orga.com", "password": PASSWORD, "csrf_token": token})
    cookies = r.headers.getlist("Set-Cookie")
    assert cookies and all("HttpOnly" in c and "SameSite=Lax" in c for c in cookies)


def test_create_user_validations(app):
    with app.app_context():
        for kwargs, msg in [
            (dict(password="curta"), "senha"),
            (dict(email="sem-arroba"), "E-mail"),
            (dict(email="ana@orga.com"), "Já existe"),
            (dict(name=" "), "nome"),
        ]:
            args = dict(email="novo@orga.com", name="N", password=PASSWORD, company=None)
            args.update(kwargs)
            try:
                create_user(**args)
                raise AssertionError("deveria falhar")
            except ValueError as e:
                assert msg in str(e)


def test_new_user_gets_private_personal_workspace(app):
    from database.repositories import WorkspaceRepository
    with app.app_context():
        u = create_user("nova@x.com", "Nova", PASSWORD)
        ws = WorkspaceRepository.for_user(u.id)
        assert len(ws) == 1 and ws[0][0].kind == "personal" and ws[0][1] == "owner"


def test_login_is_rate_limited():
    app = create_app("testing", {"RATELIMIT_ENABLED": True, "LOGIN_RATE_LIMIT": "3 per minute"})
    c = app.test_client()
    codes = [login(c, password="x" * 12).status_code for _ in range(5)]
    assert codes[:3] == [401, 401, 401] and 429 in codes[3:]


def test_hourly_limit_says_how_long_to_wait():
    """A-05: o limite de cadastro é por hora, e a tela mandava aguardar "um minuto"."""
    app = create_app("testing", {"RATELIMIT_ENABLED": True, "LOGIN_RATE_LIMIT": "1 per minute"})
    c = app.test_client()
    for _ in range(6):
        r = c.post("/cadastro", data={"csrf_token": csrf_token(c)})
    wait = int(re.search(r"Aguarde (\d+) minutos", r.get_data(as_text=True)).group(1))
    assert r.status_code == 429 and 50 <= wait <= 60
    login(c, password="x" * 12)
    assert "Aguarde um minuto" in login(c, password="x" * 12).get_data(as_text=True)

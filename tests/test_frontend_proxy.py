"""Fase 8: frontend (App Service próprio) repassando para o backend protegido por segredo compartilhado.
Sobe o backend de verdade numa porta local e usa o frontend como o navegador usaria."""
import importlib
import re
import sys
import threading
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from app import create_app
from services.auth_service import create_user
from tests.conftest import PASSWORD

SECRET = "segredo-de-teste-compartilhado"
FRONT = Path(__file__).resolve().parent.parent / "frontend"


@pytest.fixture()
def stack(tmp_path, monkeypatch):
    backend = create_app("testing", {"FRONTEND_SHARED_SECRET": SECRET, "UPLOAD_FOLDER": str(tmp_path),
                                     "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'b.db'}", "AUTO_MIGRATE": False})
    with backend.app_context():
        create_user("ana@orga.com", "Ana", PASSWORD, "Empresa A", verified=True)
    srv = make_server("127.0.0.1", 0, backend, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("BACKEND_URL", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("FRONTEND_SHARED_SECRET", SECRET)
    monkeypatch.setenv("APP_ENV", "development")
    saved = {m: sys.modules.pop(m) for m in ("config", "app") if m in sys.modules}   # módulos do backend
    sys.path.insert(0, str(FRONT))
    try:
        front_app = importlib.import_module("app").app
    finally:
        sys.path.remove(str(FRONT))
    yield front_app.test_client(), srv.server_port
    srv.shutdown()
    for m in ("config", "app"):
        sys.modules.pop(m, None)
    sys.modules.update(saved)                 # devolve os módulos do backend para os outros testes


def test_full_flow_through_frontend(stack):
    front, port = stack
    import requests
    assert requests.get(f"http://127.0.0.1:{port}/login").status_code == 403            # direto no backend: barrado
    assert requests.get(f"http://127.0.0.1:{port}/health").status_code == 200           # sonda liberada
    assert front.get("/frontend-health").get_json() == {"status": "ok", "backend": "ok"}
    assert front.get("/static/js/api.js").status_code == 200                             # estático servido pelo frontend
    html = front.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    r = front.post("/login", data={"email": "ana@orga.com", "password": PASSWORD, "csrf_token": token},
                   headers={"Referer": "http://localhost/login"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard")      # redirecionamento relativo
    assert "session=" in r.headers.get("Set-Cookie", "")
    page = front.get("/dashboard").get_data(as_text=True)
    api_token = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)
    ok = front.put("/api/me/theme", json={"theme": "light"}, headers={"X-CSRFToken": api_token})
    assert ok.status_code == 200 and ok.get_json() == {"theme": "light"}               # escrita com CSRF pelo proxy
    assert front.get("/api/workspaces").status_code == 200


def test_client_cannot_forge_trusted_headers(stack):
    front, _ = stack
    # mesmo que o navegador envie a chave ou o IP "confiável", o frontend descarta e usa os seus
    r = front.get("/health", headers={"X-Frontend-Key": "chute", "X-AdHub-Client-IP": "1.2.3.4"})
    assert r.status_code == 200


def test_backend_down_returns_clean_502(stack, monkeypatch):
    front, _ = stack
    import config as front_config
    monkeypatch.setattr(front_config, "BACKEND_URL", "http://127.0.0.1:9")
    r = front.get("/api/workspaces")
    assert r.status_code == 502 and "indisponível" in r.get_json()["error"]


def test_scheduler_tick_runs_alerts_and_digests(app, tmp_path, monkeypatch):
    from services import scheduler
    calls = []
    monkeypatch.setattr(scheduler, "run_alerts", lambda: calls.append("alerts") or 0)
    monkeypatch.setattr(scheduler, "run_digests", lambda: calls.append("digests") or {"emails": 0})
    app.config["SCHEDULER_LOCK_DIR"] = str(tmp_path)
    scheduler._tick(app)
    assert calls == ["alerts", "digests"]
    import fcntl                                                     # com a trava ocupada, não roda de novo
    with open(tmp_path / "adhub-scheduler.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        scheduler._tick(app)
    assert calls == ["alerts", "digests"]


def test_cli_alerts_run_uses_shared_routine(app):
    r = app.test_cli_runner().invoke(args=["alerts-run"])
    assert r.exit_code == 0 and "Alertas reavaliados" in r.output

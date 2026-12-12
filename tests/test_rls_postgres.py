"""Row-Level Security no PostgreSQL real (segunda barreira de isolamento).

Roda só com ADHUB_TEST_DATABASE_URL apontando para um PostgreSQL, com um papel
SEM superusuário e SEM BYPASSRLS (superusuários ignoram RLS). Ex.:
  CREATE ROLE adhub_app LOGIN PASSWORD '...' NOSUPERUSER NOBYPASSRLS;
  CREATE DATABASE adhub_test OWNER adhub_app;
"""
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app import create_app
from services.auth_service import create_user
from tests.conftest import PASSWORD, json_req, login, logout, reset_pg
from tests.test_imports_api import upload

URL = os.getenv("ADHUB_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="defina ADHUB_TEST_DATABASE_URL para testar o RLS no PostgreSQL")
SAMPLE = Path("sample_data/global_ads_performance_dataset.csv")
TABLES = ("datasets", "campaigns", "campaign_metrics", "model_results", "chat_sessions", "chat_messages")


@pytest.fixture()
def pg(tmp_path):
    reset_pg(URL)
    app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": URL, "UPLOAD_FOLDER": str(tmp_path), "RLS_ENABLED": True})
    with app.app_context():
        ids = {u: create_user(f"{u}@x.com", u, PASSWORD, verified=True).id for u in ("ana", "vera", "bruno")}
    client = app.test_client()
    login(client, email="ana@x.com")
    assert upload(client, SAMPLE.read_bytes(), SAMPLE.name).status_code == 201
    client.get("/api/ml/classification")
    json_req(client, "POST", "/api/agent/chat", {"message": "Qual plataforma apresenta o melhor retorno?"})
    eng = create_engine(URL)
    yield app, client, ids, eng
    eng.dispose()
    from database.connection import get_engine
    get_engine().dispose()


def as_user(eng, uid, sql, params=None):
    with eng.begin() as conn:
        conn.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": "" if uid is None else str(uid)})
        return conn.execute(text(sql), params or {})


def test_app_role_is_not_privileged(pg):
    _, _, _, eng = pg
    with eng.connect() as conn:
        sup, bypass = conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
    assert not sup and not bypass, "O app não pode usar superusuário nem papel com BYPASSRLS"


def test_policies_enabled_and_forced(pg):
    _, _, _, eng = pg
    with eng.connect() as conn:
        rows = dict(conn.execute(text("SELECT relname, relrowsecurity AND relforcerowsecurity FROM pg_class "
                                      "WHERE relname = ANY(:t)"), {"t": list(TABLES)}).all())
    assert rows == {t: True for t in TABLES}


def test_unfiltered_sql_only_sees_member_workspaces(pg):
    _, _, ids, eng = pg
    for t in TABLES:
        assert as_user(eng, ids["ana"], f"SELECT count(*) FROM {t}").scalar() > 0, t
        assert as_user(eng, ids["vera"], f"SELECT count(*) FROM {t}").scalar() == 0, t
        assert as_user(eng, None, f"SELECT count(*) FROM {t}").scalar() == 0, t


def test_writes_into_foreign_workspace_are_blocked(pg):
    _, _, ids, eng = pg
    ws = as_user(eng, ids["ana"], "SELECT workspace_id FROM datasets LIMIT 1").scalar()
    with pytest.raises(Exception, match="row-level security"):
        as_user(eng, ids["vera"], "INSERT INTO model_results (workspace_id, model_type, params_hash, data_fingerprint, payload_json, "
                                  "duration_ms, created_at) VALUES (:w, 'x', 'x', 'x', '{}', 0, now())", {"w": ws})
    assert as_user(eng, ids["vera"], "DELETE FROM campaign_metrics").rowcount == 0
    assert as_user(eng, ids["vera"], "UPDATE datasets SET filename = 'hack'").rowcount == 0
    assert as_user(eng, ids["ana"], "SELECT count(*) FROM campaign_metrics").scalar() == 1800


def test_shared_membership_grants_and_revokes_at_database_level(pg):
    app, client, ids, eng = pg
    shared = json_req(client, "POST", "/api/workspaces", {"name": "Equipe"}).get_json()["id"]
    upload(client, b"date,platform,ad_spend,revenue\n2024-01-01,Meta,10,50\n", "s.csv")
    count_shared = f"SELECT count(*) FROM campaign_metrics WHERE workspace_id = {shared}"
    assert as_user(eng, ids["vera"], count_shared).scalar() == 0
    inv = json_req(client, "POST", "/api/workspaces/current/invitations", {"email": "vera@x.com"}).get_json()
    logout(client)
    login(client, email="vera@x.com")
    json_req(client, "POST", f"/api/invitations/{inv['id']}/accept")
    assert as_user(eng, ids["vera"], count_shared).scalar() == 1             # virou membro: o banco libera
    assert as_user(eng, ids["vera"], "SELECT count(*) FROM campaign_metrics").scalar() == 1   # e só o compartilhado
    logout(client)
    login(client, email="ana@x.com")
    json_req(client, "POST", f"/api/workspaces/{shared}/switch")
    json_req(client, "DELETE", f"/api/workspaces/current/members/{ids['vera']}")
    assert as_user(eng, ids["vera"], count_shared).scalar() == 0             # removida: o banco bloqueia


def test_app_requests_work_with_rls(pg):
    _, client, _, _ = pg
    assert client.get("/api/dashboard/overview").get_json()["kpis"]["rows"] == 1800
    assert client.get("/api/ml/forecast").get_json()["status"] == "ok"
    logout(client)
    login(client, email="bruno@x.com")
    assert client.get("/api/dashboard/overview").get_json()["meta"]["has_any_data"] is False

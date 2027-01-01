"""Moeda principal, cotações e plataformas do workspace (API e permissões)."""
from pathlib import Path

from tests.conftest import json_req, login, logout, share_with
from tests.test_imports_api import upload

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "global_ads_performance_dataset.csv"


def _usd_total(client):
    return client.get("/api/dashboard/overview").get_json()["kpis"]["ad_spend"]


def test_without_rates_shows_data_currency_and_suggests_rate(client):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name, currency="USD")                    # só USD, principal BRL
    ov = client.get("/api/dashboard/overview").get_json()
    assert ov["meta"]["currency"] == "USD" and ov["kpis"]["rows"] == 1800
    assert any("Cadastre uma cotação USD → BRL" in n for n in ov["meta"]["notes"])


def test_rate_converts_money_but_not_counts(client):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name, currency="USD")
    usd = client.get("/api/dashboard/overview").get_json()["kpis"]
    r = json_req(client, "POST", "/api/workspaces/current/rates", {"currency": "USD", "rate": "5,0", "valid_from": "2024-01-01"})
    assert r.status_code == 201
    brl = client.get("/api/dashboard/overview").get_json()
    assert brl["meta"]["currency"] == "BRL"
    assert abs(brl["kpis"]["ad_spend"] - usd["ad_spend"] * 5) < 0.01 * usd["ad_spend"]
    assert brl["kpis"]["clicks"] == usd["clicks"]
    assert abs(brl["kpis"]["roas"] - usd["roas"]) < 1e-6                 # ROAS não muda com a moeda
    assert any("convertidos para BRL" in n for n in brl["meta"]["notes"])


def test_rate_changes_invalidate_ml_cache(client):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name, currency="USD")
    a = client.get("/api/ml/forecast").get_json()
    json_req(client, "POST", "/api/workspaces/current/rates", {"currency": "USD", "rate": 5, "valid_from": "2024-01-01"})
    b = client.get("/api/ml/forecast").get_json()
    assert b["meta"]["currency"] == "BRL" and a["meta"]["currency"] == "USD"


def test_base_currency_and_rate_validation(client):
    login(client)
    assert json_req(client, "PATCH", "/api/workspaces/current/currency", {"base_currency": "XYZ"}).status_code == 400
    assert json_req(client, "PATCH", "/api/workspaces/current/currency", {"base_currency": "USD"}).get_json()["base_currency"] == "USD"
    for bad in ({"currency": "USD", "rate": 5, "valid_from": "2024-01-01"},     # igual à principal
                {"currency": "BRL", "rate": 0, "valid_from": "2024-01-01"},
                {"currency": "BRL", "rate": 5, "valid_from": "ontem"}):
        assert json_req(client, "POST", "/api/workspaces/current/rates", bad).status_code == 400


def test_member_cannot_change_currency_or_platforms(client):
    share_with(client, "ana@orga.com", "vera@orga.com")
    logout(client)
    login(client, email="vera@orga.com")
    ws = [w for w in client.get("/api/workspaces").get_json()["workspaces"] if w["kind"] == "shared"][0]["id"]
    json_req(client, "POST", f"/api/workspaces/{ws}/switch")
    assert json_req(client, "PATCH", "/api/workspaces/current/currency", {"base_currency": "USD"}).status_code == 403
    assert json_req(client, "POST", "/api/workspaces/current/rates", {"currency": "USD", "rate": 5, "valid_from": "2024-01-01"}).status_code == 403
    assert json_req(client, "POST", "/api/platforms", {"name": "Rede X", "category": "other"}).status_code == 403
    assert client.get("/api/platforms").status_code == 200


def test_custom_platform_crud_and_isolation(client):
    login(client)
    r = json_req(client, "POST", "/api/platforms", {"name": "Rede X", "category": "search_social"})
    assert r.status_code == 201
    custom = [p for p in r.get_json()["platforms"] if p["name"] == "Rede X"][0]
    assert json_req(client, "POST", "/api/platforms", {"name": "facebook", "category": "other"}).status_code == 400   # já é Meta
    logout(client)
    login(client, email="bruno@orgb.com")
    assert not any(p["name"] == "Rede X" for p in client.get("/api/platforms").get_json()["platforms"])
    assert json_req(client, "DELETE", f"/api/platforms/{custom['id']}").status_code == 404     # de outro workspace
    logout(client)
    login(client)
    assert json_req(client, "DELETE", f"/api/platforms/{custom['id']}").status_code == 200


def test_catalog_has_the_fourteen_builtins(client):
    login(client)
    names = [p["name"] for p in client.get("/api/platforms").get_json()["platforms"] if p["builtin"]]
    assert len(names) == 14 and {"Mercado Ads", "Spotify Ads", "YouTube Ads", "iFood Ads"} <= set(names)

"""Metas e orçamento, cards de plataforma com 'Outras', aviso de atribuição e páginas novas."""
from pathlib import Path

import pytest

from tests.conftest import json_req, login, logout, share_with
from tests.test_imports_api import upload

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "global_ads_performance_dataset.csv"


def test_goals_status_on_last_full_month(client):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name, currency="USD")
    json_req(client, "PATCH", "/api/workspaces/current/currency", {"base_currency": "USD"})
    assert json_req(client, "POST", "/api/goals", {"metric": "roas_min", "value": 1000}).status_code == 201   # inalcançável
    assert json_req(client, "POST", "/api/goals", {"metric": "budget_monthly", "value": "1e12", "platform": "Google Ads"}).status_code == 201
    st = client.get("/api/goals").get_json()
    assert st["period"]["month"] == "2024-12"
    by = {i["metric"]: i for i in st["items"]}
    assert by["roas_min"]["status"] == "breach" and by["budget_monthly"]["status"] == "ok"
    assert st["breaches"] == 1
    # salvar de novo substitui (uma meta por tipo e plataforma)
    json_req(client, "POST", "/api/goals", {"metric": "roas_min", "value": 0.1})
    st = client.get("/api/goals").get_json()
    assert len(st["goals"]) == 2 and st["breaches"] == 0


def test_money_goal_not_compared_across_currencies(client):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name, currency="USD")                # dados USD, principal BRL, sem cotação
    json_req(client, "POST", "/api/goals", {"metric": "cpa_max", "value": 10})
    item = client.get("/api/goals").get_json()["items"][0]
    assert item["status"] == "no_data" and "cotação" in item["reason"]


def test_goal_validation_and_permissions(client):
    login(client)
    for bad in ({"metric": "xpto", "value": 1}, {"metric": "roas_min", "value": 0},
                {"metric": "roas_min", "value": 2, "platform": "Plataforma Inventada"}):
        assert json_req(client, "POST", "/api/goals", bad).status_code == 400
    logout(client)
    share_with(client, "ana@orga.com", "vera@orga.com")
    logout(client)
    login(client, email="vera@orga.com")
    ws = [w for w in client.get("/api/workspaces").get_json()["workspaces"] if w["kind"] == "shared"][0]["id"]
    json_req(client, "POST", f"/api/workspaces/{ws}/switch")
    assert json_req(client, "POST", "/api/goals", {"metric": "roas_min", "value": 2}).status_code == 403
    assert client.get("/api/goals").status_code == 200


def test_platform_cards_group_others_and_retail_category(client):
    login(client)
    rows = ["date,platform,ad_spend,revenue,conversions"]
    for i, p in enumerate(["Google", "Meta", "TikTok", "LinkedIn", "Bing", "Amazon", "Shopee", "Pinterest"]):
        rows.append(f"2024-01-0{i + 1},{p},{100 - i * 10},{300},{5}")
    assert upload(client, "\n".join(rows).encode()).status_code == 201
    ov = client.get("/api/dashboard/overview").get_json()
    names = [r["platform"] for r in ov["by_platform"]]
    assert len(names) == 6 and names[-1] == "Outras"
    other = ov["by_platform"][-1]
    assert set(other["members"]) == {"Amazon Ads", "Shopee Ads", "Pinterest Ads"}
    assert abs(sum(r["ad_spend"] for r in ov["by_platform"]) - ov["kpis"]["ad_spend"]) < 1e-6
    assert ov["kpis"]["acos"] is not None
    assert "mesma venda" in ov["meta"]["attribution_note"]
    colors = client.get("/api/filters/options").get_json()["platform_colors"]
    assert len(set(colors.values())) == len(colors) == 8                # cor única por plataforma presente


def test_unavailable_metrics_marked(client):
    login(client)
    upload(client, b"date,platform,ad_spend,impressions\n2024-01-01,Spotify,10,1000\n2024-01-02,Google,10,500\n")
    rows = client.get("/api/analytics/breakdown?group_by=platform").get_json()["rows"]
    spotify = next(r for r in rows if r["platform"] == "Spotify Ads")
    assert "clicks" in spotify["unavailable"] and spotify["ctr"] is None


def test_new_pages_render(client):
    login(client)
    for url in ("/metas", "/relatorio"):
        r = client.get(url)
        assert r.status_code == 200 and "id=\"page\"" in r.get_data(as_text=True)


@pytest.mark.parametrize("typed,saved", [("120.000", 120000), ("30.000,00", 30000), ("1.234,56", 1234.56), ("25,90", 25.9),
                                         ("3.5", 3.5), ("0.125", 0.125), (50.125, 50.125), ("1.234.567", 1234567)])
def test_goal_value_in_brazilian_format(client, typed, saved):
    login(client)
    r = json_req(client, "POST", "/api/goals", {"metric": "budget_monthly", "value": typed})
    assert r.status_code == 201 and r.get_json()["goals"][0]["value"] == saved


@pytest.mark.parametrize("metric,typed,saved", [
    ("roas_min", "3.125", 3.125), ("acos_max", "12.500", 12.5), ("roi_min", "1.234,5", 1234.5),      # ponto só: decimal
    ("budget_monthly", "50.000", 50000), ("cpa_max", "1.250", 1250), ("cac_max", "1.250", 1250)])    # dinheiro: milhar
def test_single_dot_is_thousands_only_in_money(client, metric, typed, saved):
    login(client)
    r = json_req(client, "POST", "/api/goals", {"metric": metric, "value": typed})
    assert r.status_code == 201 and r.get_json()["goals"][0]["value"] == saved


@pytest.mark.parametrize("typed", ["1e999", "inf", "nan", "1,234.56", "abc", None, True])
def test_goal_rejects_non_finite_and_unreadable(client, typed):
    login(client)
    r = json_req(client, "POST", "/api/goals", {"metric": "roas_min", "value": typed})
    assert r.status_code == 400 and client.get("/api/goals").get_json()["goals"] == []

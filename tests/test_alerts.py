"""Motor de alertas: regras com dados controlados, deduplicação, cooldown, resolução, configuração e isolamento."""
import numpy as np
import pandas as pd

from services import alert_engine as eng
from tests.conftest import json_req, login, logout
from tests.test_imports_api import upload


def _df(days=60, campaigns=None):
    """Duas janelas de 30 dias. campaigns: {nome: (spend_prev, rev_prev, conv_prev, spend_now, rev_now, conv_now)} por dia."""
    rows = []
    idx = pd.date_range("2024-01-01", periods=days)
    for name, (sp0, rv0, cv0, sp1, rv1, cv1) in campaigns.items():
        for i, d in enumerate(idx):
            now = i >= days - 30
            rows.append({"date": d, "platform": "Google Ads", "campaign_type": "Search", "industry": "X", "country": "BR",
                         "campaign_name": name, "currency": "BRL", "impressions": 1000.0, "clicks": 100.0,
                         "ad_spend": float(sp1 if now else sp0), "revenue": float(rv1 if now else rv0),
                         "conversions": float(cv1 if now else cv0), "new_customers": np.nan})
    return pd.DataFrame(rows)


def _cfg(**over):
    cfg = {"window_days": 30}
    for k in eng.CATEGORIES:
        cfg[k] = {"enabled": True, "threshold": None}
    cfg.update(over)
    return cfg


def _cats(findings, entity=None):
    return {f.category for f in findings if entity is None or entity in f.entity}


def test_realized_loss_and_spend_without_revenue():
    df = _df(campaigns={"Boa": (100, 500, 10, 100, 500, 10), "Ruim": (100, 300, 5, 200, 150, 3)})
    findings, period = eng.evaluate(df, _cfg(), "BRL")
    ruim = [f for f in findings if "Ruim" in f.entity]
    loss = next(f for f in ruim if f.category == "media_loss")
    assert loss.kind == "problem" and loss.impact == (150 - 200) * 30          # prejuízo sobre a mídia realizado
    assert "spend_up_no_revenue" in _cats(ruim) and "revenue_drop" in _cats(ruim)
    assert not {"media_loss", "spend_up_no_revenue"} & _cats(findings, "Boa")
    assert period["window_days"] == 30


def test_scale_opportunity_has_confidence_and_gain():
    df = _df(campaigns={"Estrela": (50, 400, 30, 50, 400, 30), "Grande": (1000, 2000, 40, 1000, 2000, 40)})
    f = next(f for f in eng.evaluate(df, _cfg(), "BRL")[0] if f.category == "scale_potential")
    assert f.kind == "opportunity" and "Estrela" in f.entity and f.confidence == "alta"
    assert f.impact > 0 and "70%" in f.impact_text


def test_spend_without_conversions_and_disabled_category():
    df = _df(campaigns={"Fantasma": (100, 0, 0, 100, 0, 0), "Ok": (100, 400, 10, 100, 400, 10)})
    assert "spend_no_results" in _cats(eng.evaluate(df, _cfg(), "BRL")[0], "Fantasma")
    off = _cfg(spend_no_results={"enabled": False, "threshold": None})
    assert "spend_no_results" not in _cats(eng.evaluate(df, off, "BRL")[0])


def test_thresholds_are_configurable():
    df = _df(campaigns={"A": (100, 400, 30, 100, 300, 30)})                 # receita −25%
    assert "revenue_drop" in _cats(eng.evaluate(df, _cfg(), "BRL")[0], "A")
    strict = _cfg(revenue_drop={"enabled": True, "threshold": 40})
    assert "revenue_drop" not in _cats(eng.evaluate(df, strict, "BRL")[0], "A")


def test_future_risk_is_labeled_as_risk_not_loss():
    df = _df(campaigns={"A": (100, 400, 30, 100, 400, 30)})
    fc = {"status": "ok", "targets": {"revenue": {"status": "ok", "change_pct": -30, "total": 7000, "previous_period": 10000,
                                                   "low": 6000, "high": 8000, "model_label": "ETS", "reliability": "média"}},
          "derived": {"roas": 2}}
    f = next(f for f in eng.evaluate(df, _cfg(), "BRL", {"forecast": fc})[0] if f.category == "future_risk")
    assert f.kind == "risk" and "não prejuízo confirmado" in f.recommendation


# ------------------------------------------------------------------ persistência (API)

def _upload_loss(client):
    days = pd.date_range("2024-01-01", periods=60)
    lines = ["date,platform,campaign_name,ad_spend,revenue,conversions"]
    for i, d in enumerate(days):
        now = i >= 30
        lines.append(f"{d.date()},Google,Ruim,{200 if now else 100},{150 if now else 300},{3 if now else 5}")
        lines.append(f"{d.date()},Google,Boa,100,500,10")
    return upload(client, "\n".join(lines).encode())


def test_alerts_api_dedupe_resolve_cooldown_autoresolve(client):
    login(client)
    _upload_loss(client)
    r = client.get("/api/alerts").get_json()
    loss = [a for a in r["alerts"] if a["category"] == "media_loss" and "Ruim" in a["entity"]]
    assert len(loss) == 1 and loss[0]["impact"] < 0 and loss[0]["recommendation"] and loss[0]["first_seen_at"]
    total_open = r["total"]
    again = client.post("/api/alerts/refresh", headers={"X-CSRFToken": _csrf(client)}).get_json()
    assert again["created"] == 0 and again["updated"] >= 1                 # sem duplicar
    assert client.get("/api/alerts").get_json()["total"] == total_open
    aid = loss[0]["id"]
    assert json_req(client, "POST", f"/api/alerts/{aid}/resolve").get_json()["status"] == "resolved"
    json_req(client, "POST", "/api/alerts/refresh")
    assert not any(a["id"] == aid or (a["category"] == "media_loss" and "Ruim" in a["entity"])
                   for a in client.get("/api/alerts").get_json()["alerts"])       # cooldown: não volta logo
    hist = client.get("/api/alerts?status=resolved").get_json()["alerts"]
    assert any(a["id"] == aid and a["resolution"] == "manual" for a in hist)
    # condição some (dados novos sem prejuízo) → resolução automática
    for d in client.get("/api/imports").get_json()["imports"]:
        json_req(client, "DELETE", f"/api/imports/{d['id']}")
    upload(client, b"date,platform,ad_spend,revenue,conversions\n2024-01-01,Google,10,50,1\n", "ok.csv")
    client.get("/api/alerts")
    assert any(a["resolution"] == "auto" for a in client.get("/api/alerts?status=resolved").get_json()["alerts"])


def _csrf(client):
    import re
    return re.search(r'name="csrf-token" content="([^"]+)"', client.get("/dashboard").get_data(as_text=True)).group(1)


def test_settings_validation_permissions_and_isolation(client):
    login(client)
    _upload_loss(client)
    assert json_req(client, "PUT", "/api/alerts/settings", {"window_days": 9}).status_code == 400
    assert json_req(client, "PUT", "/api/alerts/settings", {"categories": {"xpto": {}}}).status_code == 400
    r = json_req(client, "PUT", "/api/alerts/settings", {"window_days": 14, "categories": {"media_loss": {"enabled": False, "severity": "critical"}}})
    cfg = r.get_json()["config"]
    assert cfg["window_days"] == 14 and cfg["media_loss"]["enabled"] is False
    assert not any(a["category"] == "media_loss" for a in client.get("/api/alerts").get_json()["alerts"])
    some = client.get("/api/alerts?status=all").get_json()["alerts"][0]["id"]
    logout(client)
    login(client, email="bruno@orgb.com")
    assert client.get("/api/alerts?status=all").get_json()["total"] == 0
    assert json_req(client, "POST", f"/api/alerts/{some}/resolve").status_code == 404      # alerta de outro workspace


def test_listing_tells_when_there_is_nothing_to_evaluate(client):
    """V-77: sem dados importados, a tela não pode dizer que não há problemas."""
    login(client)
    assert client.get("/api/alerts").get_json()["has_data"] is False
    upload(client, b"date,platform,campaign_name,ad_spend,revenue\n2024-01-01,Google,A,10,50\n")
    assert client.get("/api/alerts").get_json()["has_data"] is True

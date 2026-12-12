"""Testes dos modelos com dados sintéticos de padrão conhecido, mais as rotas /api/ml."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from machine_learning import anomaly_detection, classification, clustering, forecasting
from tests.conftest import csrf_token, login
from tests.test_imports_api import upload

SAMPLE = Path("sample_data/global_ads_performance_dataset.csv")
rng = np.random.default_rng(7)


def frame(dates, spend, revenue, platform="Google Ads", **extra):
    n = len(dates)
    df = pd.DataFrame({
        "date": pd.to_datetime(dates), "platform": platform, "campaign_type": "Search", "industry": "SaaS",
        "country": "Brasil", "campaign_name": None, "ad_spend": np.asarray(spend, float),
        "revenue": np.asarray(revenue, float), "impressions": extra.get("impressions", np.full(n, 10000.0)),
        "clicks": extra.get("clicks", np.full(n, 400.0)), "conversions": extra.get("conversions", np.full(n, 20.0)),
    })
    return df


# --------------------------------------------------------------------------- #
# Previsão
# --------------------------------------------------------------------------- #

def test_forecast_follows_clear_trend():
    days = pd.date_range("2023-01-01", "2024-12-31", freq="D")
    month_idx = (days.year - 2023) * 12 + days.month
    revenue = 1000 + 40 * month_idx + rng.normal(0, 20, len(days))       # sobe todo mês
    fc = forecasting.forecast(frame(days, np.full(len(days), 300.0), revenue))
    s = fc["series"]["revenue"]
    assert fc["status"] == "ok" and fc["history_months"] == 24
    assert s["trend"] == "alta"
    last = fc["history"][-1]["revenue"]
    assert s["points"][0]["value"] > last * 0.98
    p = s["points"][0]
    assert p["lo95"] <= p["lo80"] <= p["value"] <= p["hi80"] <= p["hi95"]
    assert s["backtest"]["mape"] < s["backtest"]["naive_mape"]         # supera a média ingênua


def test_forecast_requires_history_and_drops_partial_months():
    days = pd.date_range("2024-01-10", "2024-04-15", freq="D")           # jan e abr parciais
    fc = forecasting.forecast(frame(days, np.full(len(days), 10.0), np.full(len(days), 30.0)))
    assert fc["status"] == "insufficient" and fc["history_months"] == 2
    assert len(fc["notes"]) == 2 and "6 meses" in fc["message"]


def test_forecast_flat_series_reports_no_trend():
    days = pd.date_range("2024-01-01", "2024-12-31", freq="D")
    fc = forecasting.forecast(frame(days, np.full(len(days), 100.0), 400 + rng.normal(0, 30, len(days))))
    assert fc["series"]["revenue"]["trend"] in ("sem tendência", "estável")
    assert any("sazonalidade" in n for n in fc["notes"])


# --------------------------------------------------------------------------- #
# Clustering
# --------------------------------------------------------------------------- #

def test_clustering_recovers_planted_groups():
    rows = []
    profiles = [(5000, 12.0, 0.08), (50000, 2.0, 0.02), (20000, 5.0, 0.04)]  # gasto, ROAS, CTR
    for g, (spend, roas, ctr) in enumerate(profiles):
        for i in range(20):
            s = spend * rng.uniform(0.9, 1.1)
            rows.append({"date": pd.Timestamp("2024-01-01"), "campaign": f"g{g}-{i}", "ad_spend": s,
                         "revenue": s * roas * rng.uniform(0.95, 1.05), "impressions": 100000.0,
                         "clicks": 100000 * ctr, "conversions": s / (10 + g * 20)})
    r = clustering.cluster(pd.DataFrame(rows), "campaign")
    assert r["status"] == "ok" and r["k"] == 3 and r["silhouette_best"] > 0.6 and r["quality"] == "boa"
    assert r["groups"][0]["name"].startswith("Alto retorno") and r["groups"][-1]["name"].startswith("Baixo retorno")
    planted = {p["name"][:2] for p in r["points"] if p["cluster"] == 1}
    assert planted == {"g0"}                                             # grupo 1 = todos do perfil de alto ROAS


def test_clustering_insufficient():
    df = pd.DataFrame({"campaign": list("abc"), "ad_spend": [1, 2, 3.0], "revenue": [2, 4, 6.0],
                       "impressions": [100.0] * 3, "clicks": [10.0] * 3, "conversions": [1.0] * 3,
                       "date": pd.Timestamp("2024-01-01")})
    assert clustering.cluster(df, "campaign")["status"] == "insufficient"


# --------------------------------------------------------------------------- #
# Classificação
# --------------------------------------------------------------------------- #

def test_rules_are_explainable():
    t = {"roas_p20": 2, "roas_p40": 3, "roas_p75": 6, "cpa_p50": 30, "cpa_p80": 50, "ctr_p25": 2, "conv_p25": 10}
    row = lambda **k: pd.Series({"roas": 4, "cpa": 35, "ctr": 3, "conversions": 50, **k})
    assert classification.rule_label(row(roas=0.8), t)[0] == "Pausar"
    assert classification.rule_label(row(roas=1.5, cpa=60), t)[0] == "Pausar"
    assert classification.rule_label(row(roas=7, cpa=20), t)[0] == "Escalar"
    assert classification.rule_label(row(roas=7, cpa=20, conversions=5), t)[0] != "Escalar"   # pouca evidência
    assert classification.rule_label(row(roas=2.5), t)[0] == "Otimizar"
    label, factors = classification.rule_label(row(ctr=1.5), t)
    assert label == "Otimizar" and "CTR" in factors[0]
    assert classification.rule_label(row(), t)[0] == "Manter"


def test_classification_on_sample_with_ml_layer():
    from services.data_processing import process_file
    from services.segments import add_campaign_key
    df, _ = process_file(SAMPLE.read_bytes(), SAMPLE.name)
    df, _ = add_campaign_key(df)
    r = classification.classify(df)
    assert r["status"] == "ok" and r["classified"] + r["not_classified"] == 407
    assert {s["class"] for s in r["summary"]} == set(classification.CLASSES)
    roas = {s["class"]: s["roas"] for s in r["summary"]}
    assert roas["Escalar"] > roas["Manter"] > roas["Otimizar"] > roas["Pausar"]
    ml = r["ml"]
    assert ml["status"] == "ok" and ml["trained_on"] == "rótulos gerados pelas regras"
    assert ml["f1_macro"] > 0.8 and ml["importance"][0]["feature"] == "ROAS"
    assert all("ml_class" in row and row["factors"] for row in r["rows"])


# --------------------------------------------------------------------------- #
# Anomalias
# --------------------------------------------------------------------------- #

def _weekly_base(weeks=40):
    days = pd.date_range("2024-01-01", periods=weeks * 7, freq="D")
    spend = 1000 * rng.uniform(0.95, 1.05, len(days))
    return days, spend, spend * 4 * rng.uniform(0.95, 1.05, len(days))


def test_injected_anomaly_is_detected_with_explanation():
    days, spend, revenue = _weekly_base()
    revenue[(days >= "2024-07-01") & (days < "2024-07-08")] *= 0.3     # queda de 70% numa semana
    r = anomaly_detection.detect(frame(days, spend, revenue), by=None)
    hits = [a for a in r["alerts"] if a["metric"] in ("revenue", "roas") and a["period"]["start"] == "2024-07-01"]
    assert r["granularity"] == "semanal" and {a["metric"] for a in hits} == {"revenue", "roas"}
    a = next(h for h in hits if h["metric"] == "revenue")
    assert a["is_negative"] and a["kind"] == "queda" and a["change_pct"] < -60 and a["impact"] < 0
    assert a["action"] and a["period"]["label"].startswith("semana de")


def test_clean_series_has_no_alerts():
    days, spend, revenue = _weekly_base()
    assert anomaly_detection.detect(frame(days, spend, revenue), by=None)["alerts"] == []


def test_expected_value_never_uses_the_future():
    s = pd.Series([10.0] * 10 + [100.0] + [10.0] * 5)
    sc = anomaly_detection.robust_scores(s)
    assert sc["expected"].iloc[10] == 10 and sc["z"].iloc[10] > 3.5     # o próprio pico não entra no esperado


def test_anomalies_need_history():
    days, spend, revenue = _weekly_base(weeks=6)
    assert anomaly_detection.detect(frame(days, spend, revenue))["status"] == "insufficient"


# --------------------------------------------------------------------------- #
# API, cache e isolamento
# --------------------------------------------------------------------------- #

@pytest.fixture()
def loaded(client):
    login(client)
    assert upload(client, SAMPLE.read_bytes(), SAMPLE.name).status_code == 201
    return client


def test_ml_endpoints_and_cache(loaded):
    for path in ("forecast", "anomalies", "classification", "clusters", "clusters?entity=country_industry"):
        first = loaded.get(f"/api/ml/{path}").get_json()
        assert first["status"] == "ok" and first["cached"] is False and first["meta"]["currency"] == "USD"
        assert loaded.get(f"/api/ml/{path}").get_json()["cached"] is True


def test_cache_invalidated_by_new_import(loaded):
    before = loaded.get("/api/ml/classification").get_json()
    upload(loaded, b"date,platform,ad_spend,revenue,conversions,clicks,impressions\n2024-06-01,Google,100,900,10,50,1000\n", "extra.csv")
    after = loaded.get("/api/ml/classification").get_json()
    assert after["cached"] is False and after["classified"] + after["not_classified"] == before["classified"] + before["not_classified"] + 1


def test_ml_respects_filters(loaded):
    r = loaded.get("/api/ml/classification?platform=TikTok Ads").get_json()
    assert r["status"] == "ok" and all(row["campaign"].startswith("TikTok Ads") for row in r["rows"])


def test_insights_are_grounded(loaded):
    r = loaded.get("/api/ml/insights").get_json()
    top = r["top"]
    assert r["status"] == "ok" and top["id"] == "pause_to_scale"
    cls = loaded.get("/api/ml/classification").get_json()
    s = {x["class"]: x for x in cls["summary"]}
    expected = s["Pausar"]["ad_spend"] * 0.2 * (s["Escalar"]["roas"] - s["Pausar"]["roas"])
    assert top["impact"]["value"] == pytest.approx(expected)              # impacto reproduzível
    assert top["caveat"] and top["action"] and top["indicator"]["value"]
    values = [x["impact"]["value"] for x in r["recommendations"] if x["impact"]["value"] is not None]
    assert values == sorted(values, reverse=True)
    assert len(r["best_campaigns"]) == 3 and all(a["is_negative"] for a in r["anomalies"])


@pytest.mark.parametrize("q", ["/api/ml/clusters?entity=foo", "/api/ml/anomalies?by=foo", "/api/ml/forecast?start=x"])
def test_ml_bad_params(loaded, q):
    assert loaded.get(q).status_code == 400


def test_ml_isolation_and_empty(loaded):
    loaded.post("/logout", data={"csrf_token": csrf_token(loaded, "/dashboard")})
    login(loaded, email="bruno@orgb.com")
    for path in ("forecast", "classification", "clusters", "anomalies", "insights"):
        assert loaded.get(f"/api/ml/{path}").get_json()["status"] == "empty"


def test_ml_requires_login(client):
    assert client.get("/api/ml/insights").status_code == 401

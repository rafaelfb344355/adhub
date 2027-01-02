"""Cálculos financeiros e previsão diária com dados controlados (resultado conhecido de antemão)."""
import numpy as np
import pandas as pd
import pytest

from machine_learning import daily_forecast as dfc
from services.finance_service import compute
from tests.conftest import json_req, login
from tests.test_imports_api import upload


def _frame(**cols):
    n = len(next(iter(cols.values())))
    base = {"date": pd.date_range("2024-01-01", periods=n), "platform": ["Google Ads"] * n, "currency": ["BRL"] * n}
    for c in ("revenue", "ad_spend", "conversions", "cogs", "other_costs", "new_customers"):
        base[c] = cols.get(c, [np.nan] * n)
    return pd.DataFrame(base)


# ------------------------------------------------------------------ finanças

def test_finance_formulas_exact():
    df = _frame(revenue=[1000, 500], ad_spend=[200, 100], conversions=[10, 5], cogs=[400, 200],
                other_costs=[50, 50], new_customers=[4, 2])
    r = compute(df)
    assert r["media_result"] == 1200                      # 1500 − 300
    assert r["media_roi_pct"] == 400                      # 1200 / 300
    assert r["roas"] == 5 and r["cpa"] == 20 and r["avg_ticket"] == 100 and r["cac"] == 50
    assert r["gross_profit"] == 900 and r["gross_margin_pct"] == 60
    assert r["after_media"] == 600                        # 900 − 300
    assert abs(r["breakeven_roas"] - 1.6667) < 0.001      # 1500 / 900: com ROAS menor, a margem não paga o anúncio
    assert r["net_profit"] == 500 and abs(r["net_margin_pct"] - 33.333) < 0.01   # 1500 − 600 − 100 − 300


def test_finance_never_invents_profit():
    r = compute(_frame(revenue=[1000], ad_spend=[200], conversions=[10]))
    assert r["media_result"] == 800
    assert r["gross_profit"] is None and r["net_profit"] is None and r["cac"] is None
    assert r["after_media"] is None and r["breakeven_roas"] is None


def test_finance_partial_cost_coverage():
    r = compute(_frame(revenue=[1000, 1000], ad_spend=[100, 100], conversions=[1, 1], cogs=[300, np.nan]))
    assert r["gross_profit"] == 700 and r["coverage"]["gross_revenue_pct"] == 50
    assert r["after_media"] is None and r["breakeven_roas"] is None      # metade da receita sem custo: não dá veredito
    r = compute(_frame(revenue=[900, 100], ad_spend=[100, 100], conversions=[1, 1], cogs=[300, np.nan]))
    assert r["coverage"]["gross_revenue_pct"] == 90
    assert r["after_media"] == 500 and r["breakeven_roas"] == 1.5        # só a receita e a mídia das linhas com custo
    assert r["roas"] == 5 and r["coverage"]["gross_roas"] == 9           # o equilíbrio se compara com o ROAS das mesmas linhas


def test_share_below_the_minimum_is_never_rounded_up_to_it():
    from services.metrics import share_text
    assert [share_text(x) for x in (4.96, 79.4, 79.6, 80.0, 99.4)] == ["5%", "79%", "79%", "80%", "99%"]


def test_breakeven_needs_a_positive_margin():
    r = compute(_frame(revenue=[100], ad_spend=[50], conversions=[1], cogs=[120]))
    assert r["breakeven_roas"] is None and r["after_media"] == -70


def test_finance_api_and_breakdown(client):
    login(client)
    raw = ("data;plataforma;produto;investimento;receita;conversoes;custo_produtos\n"
           "01/01/2024;Google;A;100;400;4;100\n02/01/2024;Amazon;B;50;300;3;150\n").encode()
    upload(client, raw)
    s = client.get("/api/finance/summary?start=2024-01-01&end=2024-01-02").get_json()
    assert s["current"]["media_result"] == 550 and s["current"]["gross_profit"] == 450
    assert any("não é lucro" in n.lower() or "Não é lucro" in n for n in s["notes"])
    b = client.get("/api/finance/breakdown?group_by=product").get_json()
    assert {r["key"]: r["gross_margin_pct"] for r in b["rows"]} == {"A": 75.0, "B": 50.0}
    assert client.get("/api/finance/breakdown?group_by=xpto").status_code == 400


# ------------------------------------------------------------------ previsão

def _series(n=140, trend=0.0, weekly=True, start="2024-01-01"):
    idx = pd.date_range(start, periods=n)
    pattern = np.array([1.0, 1.1, 1.2, 1.1, 1.0, 0.7, 0.6]) if weekly else np.ones(7)
    spend = 1000 * pattern[idx.day_of_week] + trend * np.arange(n)
    return pd.DataFrame({"date": idx, "platform": "Google Ads", "currency": "BRL", "ad_spend": spend,
                         "revenue": spend * 3, "conversions": np.round(spend / 50), "new_customers": np.nan,
                         "cogs": np.nan, "other_costs": np.nan})


def test_pure_weekly_pattern_is_reproduced():
    df = _series()
    r = dfc.forecast(df, 14 if 14 in dfc.HORIZONS else 15, "BRL")
    sp = r["targets"]["ad_spend"]
    idx = pd.date_range(df["date"].max() + pd.Timedelta(days=1), periods=15)
    truth = (1000 * np.array([1.0, 1.1, 1.2, 1.1, 1.0, 0.7, 0.6])[idx.day_of_week]).sum()
    assert abs(sp["total"] - truth) / truth < 0.01
    assert r["derived"]["roas"] == pytest.approx(3, rel=0.02)


def test_trend_beats_baseline_and_metrics_present():
    df = _series(n=200, trend=8.0)
    r = dfc.forecast(df, 30, "BRL")
    sp = r["targets"]["ad_spend"]
    v = sp["validation"]
    assert v["beats_baseline"] and v["folds"] >= 2
    chosen = v["models"][sp["model"]]
    assert {"mae", "rmse", "mape", "total_error_pct"} <= set(chosen)
    assert chosen["mae"] < v["models"]["seasonal_naive"]["mae"]
    idx = np.arange(200, 230)
    pattern = np.array([1.0, 1.1, 1.2, 1.1, 1.0, 0.7, 0.6])
    days = pd.date_range(df["date"].max() + pd.Timedelta(days=1), periods=30)
    truth = (1000 * pattern[days.day_of_week] + 8.0 * idx).sum()
    assert abs(sp["total"] - truth) / truth < 0.05
    assert sp["low"] <= sp["total"] <= sp["high"]
    assert sp["trend"] == "alta"


def test_insufficient_history_is_reported_not_invented():
    r = dfc.forecast(_series(n=40), 30, "BRL")
    assert r["status"] == "insufficient" and "60 dias" in r["message"]
    r = dfc.forecast(_series(n=150), 90, "BRL")
    assert r["status"] == "insufficient" and "180 dias" in r["message"]


def test_missing_columns_are_unavailable_and_profit_note():
    r = dfc.forecast(_series(), 7, "BRL")
    assert r["targets"]["new_customers"]["status"] == "unavailable"
    assert "não é lucro" in r["derived"]["profit_note"]


def test_forecast_profit_uses_only_rows_with_cost():
    """Custo em uma parte da receita: antes ele era dividido pela receita toda, e o lucro previsto saía inflado."""
    df = _series()
    df["cogs"] = (df["revenue"] * .6).where(df.index % 10 != 0)             # 90% da receita com custo, de 60%
    full = dfc.forecast(df, 7, "BRL")["derived"]
    assert full["cogs_ratio_pct"] == pytest.approx(60) and full["gross_profit"] == pytest.approx(full["revenue"] * .4)
    df["cogs"] = df["cogs"].where(df.index % 10 == 1)                       # só 10%: não dá para projetar lucro
    part = dfc.forecast(df, 7, "BRL")["derived"]
    assert "gross_profit" not in part and "10%" in part["profit_note"]


def test_forecast_api_records_runs(client):
    login(client)
    df = _series(n=120)
    rows = "\n".join(f"{d.date()},Google,{s:.2f},{s * 3:.2f},{int(c)}" for d, s, c in zip(df["date"], df["ad_spend"], df["conversions"]))
    upload(client, ("date,platform,ad_spend,revenue,conversions\n" + rows).encode())
    r = client.get("/api/ml/forecast/daily?horizon=30").get_json()
    assert r["status"] == "ok" and r["targets"]["revenue"]["status"] == "ok" and r["generated_at"]
    assert client.get("/api/ml/forecast/daily?horizon=45").status_code == 400
    runs = client.get("/api/ml/forecast/runs").get_json()
    assert {x["target"] for x in runs["runs"]} == {"ad_spend", "revenue", "conversions"}
    again = client.get("/api/ml/forecast/daily?horizon=30").get_json()
    assert again["cached"] and client.get("/api/ml/forecast/runs").get_json()["pagination"]["total"] == 3


def test_finance_with_only_the_start_date_keeps_the_filter(client, app):
    """B-27: só com "De" preenchido, a conta voltava aos últimos 30 dias sem avisar."""
    from database.repositories import UserRepository, WorkspaceRepository
    from services import finance_service
    from services.filters import FilterSpec
    login(client)
    raw = "data;plataforma;campanha;investimento;receita\n" + "".join(
        f"{d:%Y-%m-%d};Google;A;100;300\n" for d in pd.date_range("2025-01-01", "2025-06-30"))
    upload(client, raw.encode())
    screen = client.get("/api/finance/summary?start=2025-03-01").get_json()["current"]
    assert screen["ad_spend"] == 12200 and screen["period"]["label"] == "período dos filtros"
    with app.app_context():
        ws = WorkspaceRepository.personal_of(UserRepository.by_email("ana@orga.com").id).id
        agent = finance_service.summary(ws, FilterSpec.from_args({"start": "2025-03-01"}))["current"]
        assert agent["ad_spend"] == 12200

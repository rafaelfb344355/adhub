"""Alertas vistos pelo dono da loja: rastreamento quebrado, prejuízo com custo dos produtos, sazonalidade e previsão."""
import io

import numpy as np
import pandas as pd
import pytest

from machine_learning import anomaly_detection
from services import alert_engine as eng
from services.data_processing import process_file
from services.segments import add_campaign_key
from tests.conftest import api_token, json_req, login
from tests.test_alerts import _cfg, _df
from tests.test_melhorias_tcc import DEMO

PIXEL = "Prospecção - Cozinha (Meta Ads)"


def _demo_until(client, last_day: str | None = None) -> list[dict]:
    """Importa a base de demonstração cortada em `last_day` e devolve os alertas abertos."""
    header, *lines = DEMO.read_text(encoding="utf-8-sig").splitlines()
    if last_day:
        lines = [x for x in lines if pd.to_datetime(x.split(";")[0], dayfirst=True) <= pd.Timestamp(last_day)]
    login(client)
    r = client.post("/api/imports", data={"file": (io.BytesIO("\n".join([header, *lines]).encode()), "d.csv")},
                    headers={"X-CSRFToken": api_token(client)}, content_type="multipart/form-data")
    assert r.status_code == 201
    return client.get("/api/alerts?per_page=100").get_json()["alerts"]


@pytest.fixture(scope="module")
def demo_anomalies():
    df, _ = process_file(DEMO.read_bytes(), DEMO.name)
    return anomaly_detection.detect(add_campaign_key(df)[0], by="campaign")["alerts"]


# ------------------------------------------------------------------ rastreamento quebrado

@pytest.mark.parametrize("last_day", ["2025-08-17", "2025-08-18", "2025-08-24", "2025-08-31"])
def test_recent_pixel_break_reaches_the_alerts_page(client, last_day):
    alerts = _demo_until(client, last_day)
    broken = [a for a in alerts if a["category"] == "anomaly" and a["entity"] == PIXEL]
    assert len(broken) == 1, "CPA e ROAS da mesma falha viram um alerta só"
    assert broken[0]["priority"] == "high" and "rastreamento" in broken[0]["recommendation"]
    # nenhum outro alerta da mesma campanha manda cortar a verba sem antes conferir a medição
    for a in alerts:
        if a["entity"] == PIXEL or PIXEL in a["recommendation"]:
            assert "confira o rastreamento" in a["recommendation"].lower(), a["title"]


def test_worn_creative_is_not_taken_for_a_broken_pixel(demo_anomalies):
    """No TikTok a conversão também despenca com cliques normais; o CTR caído mostra que a causa é o anúncio."""
    tracked = {a["scope"] for a in demo_anomalies if a["tracking"]}
    assert tracked == {PIXEL}


# ------------------------------------------------------------------ prejuízo com custo dos produtos

def _with_costs(rate):
    df = _df(campaigns={"Boa": (100, 500, 10, 100, 500, 10), "Magra": (100, 120, 10, 100, 120, 10)})
    df["cogs"] = df["revenue"] * rate if rate is not None else np.nan
    return df


def test_campaign_above_one_x_that_loses_after_product_cost_is_alerted():
    loss = [f for f in eng.evaluate(_with_costs(0.45), _cfg(), "BRL")[0] if f.category == "media_loss"]
    assert [f.entity for f in loss] == ["Magra (Google Ads)"]
    f = loss[0]
    assert f.impact == pytest.approx((120 * 0.55 - 100) * 30) and f.reference == pytest.approx(1 / 0.55)   # ROAS 1,20x, empate em 1,82x
    assert "perdeu R$ 1.020,00" in f.evidence and "1,82x" in f.evidence and "não é conhecido" not in f.evidence


def test_without_product_cost_the_alert_says_profit_is_unknown():
    assert not [f for f in eng.evaluate(_with_costs(None), _cfg(), "BRL")[0] if f.category == "media_loss"]
    df = _df(campaigns={"Boa": (100, 500, 10, 100, 500, 10), "Ruim": (100, 80, 10, 100, 80, 10)})
    f = next(f for f in eng.evaluate(df, _cfg(), "BRL")[0] if f.category == "media_loss")
    assert "sem custos dos produtos, o lucro real não é conhecido" in f.evidence


def _two_products(losing_share):
    """Campanha com ROAS de 9,60x em que só o produto que perde (`losing_share` da receita) tem custo informado."""
    df = _df(campaigns={"Kit": (50, 960 * (1 - losing_share), 10, 50, 960 * (1 - losing_share), 10)})
    bad = _df(campaigns={"Kit": (50, 960 * losing_share, 2, 50, 960 * losing_share, 2)})
    return pd.concat([df.assign(cogs=np.nan), bad.assign(cogs=bad["revenue"] * 2 / 3)], ignore_index=True)


def _media_losses(df):
    return [f for f in eng.evaluate(df, _cfg(), "BRL")[0] if f.category == "media_loss"]


def test_cost_on_a_small_part_of_the_revenue_does_not_make_a_loss():
    assert _media_losses(_two_products(0.06)) == []                     # 6% da receita com custo, ROAS de 9,60x
    one_day = _df(campaigns={"Kit": (100, 960, 10, 100, 960, 10)}).assign(cogs=np.nan)
    one_day.loc[one_day.index[-1], "cogs"] = 950                        # custo em um único dia
    assert _media_losses(one_day) == []


def test_loss_compares_roas_and_breakeven_of_the_same_rows():
    # 90% da receita tem custo (margem de 20%); a outra parte vende sem custo informado e com pouca mídia
    df = pd.concat([_df(campaigns={"Kit": (100, 90, 5, 300, 900, 5)}).assign(cogs=lambda d: d["revenue"] * 0.8),
                    _df(campaigns={"Kit": (10, 10, 5, 10, 100, 5)}).assign(cogs=np.nan)], ignore_index=True)
    f = _media_losses(df)[0]
    assert f.current == pytest.approx(3) and f.reference == pytest.approx(5)          # a campanha toda tem ROAS de 3,23x
    assert "ROAS de 5,00x e está em 3,00x" in f.evidence and "90% da receita" in f.evidence


def test_loss_by_roi_says_when_the_cost_covers_too_little():
    df = _df(campaigns={"Ruim": (100, 80, 10, 100, 80, 10)}).assign(cogs=np.nan)
    df.loc[df.index[-3:], "cogs"] = 10
    f = _media_losses(df)[0]
    assert f.metric == "roi" and "custo dos produtos em só 10% da receita" in f.evidence


def test_demo_alerts_use_the_product_cost_and_do_not_fear_january(client):
    alerts = _demo_until(client)
    loss = {a["entity"]: a for a in alerts if a["category"] == "media_loss"}
    assert set(loss) == {"Vídeo - Organizadores (TikTok Ads)", "YouTube - Institucional (Google Ads)"}
    assert round(loss["YouTube - Institucional (Google Ads)"]["impact"]) == -1729
    assert not any("não é conhecido" in a["evidence"] for a in loss.values())
    # a previsão de janeiro cai contra dezembro, mas supera janeiro do ano anterior: não é risco
    assert not [a for a in alerts if a["category"] == "future_risk"]


# ------------------------------------------------------------------ anomalias por campanha: teto e dona da campanha

def _broken_campaign_csv(names=True):
    """Duas plataformas com duas campanhas cada; na última semana, a maior do Google para de registrar a maior parte das vendas."""
    days = pd.date_range("2025-06-02", periods=140)                      # segunda a domingo, 20 semanas
    lines = ["date,platform,campaign_type,industry,country,campaign_name,ad_spend,revenue,conversions,clicks,impressions"]
    rng = np.random.default_rng(3)
    for i, d in enumerate(days):
        for platform, kind, spend in (("Google Ads", "Search", 300), ("Google Ads", "Video", 40), ("Meta Ads", "Video", 60), ("Meta Ads", "Display", 50)):
            sold = spend * 4 * rng.uniform(.95, 1.05) * (.2 if kind == "Search" and i >= 133 else 1)
            lines.append(f"{d.date()},{platform},{kind},Casa,BR,{f'{platform[:4]} {kind}' if names else ''},{spend},{sold:.2f},{round(sold / 20)},"
                         f"{spend},{spend * 50}")
    return "\n".join(lines).encode()


def _campaign_anomalies(client, app, names):
    from services import alert_service
    from services.filters import FilterSpec
    from tests.conftest import personal_ws
    from tests.test_imports_api import upload
    login(client)
    assert upload(client, _broken_campaign_csv(names), "quebra.csv").status_code == 201
    with app.app_context():
        from services.dashboard_service import load_context
        ws = personal_ws("ana@orga.com")
        return alert_service._extras(ws, {}, load_context(ws, FilterSpec())["frame"])["anomalies"]


def test_campaign_detector_has_a_ceiling_and_logs_the_cut(client, app, monkeypatch, caplog):
    from services import ml_service
    monkeypatch.setattr(ml_service, "MAX_ANOMALY_CAMPAIGNS", 2)
    with caplog.at_level("INFO", logger="adhub.alerts"):
        found = _campaign_anomalies(client, app, True)
    assert "2 ficaram de fora" in caplog.text
    assert {a["scope"] for a in found if a.get("entity_type") == "campaign"} == {"Goog Search (Google Ads)"}     # a maior em investimento


@pytest.mark.parametrize("names", [True, False])
def test_platform_anomaly_gives_way_to_the_campaign_that_explains_it(client, app, names):
    found = _campaign_anomalies(client, app, names)
    campaign = "Goog Search (Google Ads)" if names else "Google Ads / Search / BR / Casa"
    explained = {(a["metric"], a["period"]["start"]) for a in found if a["scope"] == campaign}
    assert explained
    assert not [a for a in found if a["scope"] == "Google Ads" and (a["metric"], a["period"]["start"]) in explained]


def test_agent_finds_the_alerts_of_a_campaign_without_name():
    from ai.fallback import _about
    google = {"tipo": "plataforma", "nome": "Google Ads"}
    assert _about(google, "Google Ads / Search / BR / Casa") and _about(google, "Marca (Google Ads)")
    assert not _about(google, "Meta Ads / Search / BR / Casa")


# ------------------------------------------------------------------ marca sazonal

def test_seasonal_mark_is_only_for_peaks_of_revenue_or_spend(demo_anomalies):
    marked = [a for a in demo_anomalies if a["calendar_event"]]
    assert marked and all(a["metric"] in ("revenue", "ad_spend") and a["direction"] == "up" for a in marked)
    assert not [a for a in marked if a["is_negative"]]


# ------------------------------------------------------------------ risco projetado

def _forecast(total, previous):
    return {"status": "ok", "derived": {"roas": 2}, "targets": {"revenue": {
        "status": "ok", "total": total, "previous_period": previous, "change_pct": (total / previous - 1) * 100,
        "low": total * .9, "high": total * 1.1, "model_label": "ETS", "reliability": "alta"}}}


def _risk(df, fc):
    return [f for f in eng.evaluate(df, _cfg(), "BRL", {"forecast": fc})[0] if f.category == "future_risk"]


def test_projected_drop_is_compared_with_the_same_period_of_last_year():
    # 400 dias com receita de 100 por dia: o mesmo período do ano anterior rendeu 3.000
    df = _df(days=400, campaigns={"A": (20, 100, 10, 20, 100, 10)})
    assert _risk(df, _forecast(3600, 5000)) == []                       # cai contra o mês passado, sobe no ano
    f = _risk(df, _forecast(2400, 5000))[0]                             # cai nas duas bases
    assert f.priority == "high" and "ano anterior" in f.evidence and "-20,0%" in f.evidence


def test_projected_drop_after_a_strong_date_without_last_year_is_medium():
    df = _df(days=60, campaigns={"A": (20, 100, 10, 20, 100, 10)})
    assert _risk(df, _forecast(2000, 3000))[0].priority == "high"       # fevereiro: sem data forte
    df["date"] += pd.Timestamp("2024-12-31") - df["date"].max()
    f = _risk(df, _forecast(2000, 3000))[0]
    assert f.priority == "medium" and "Natal" in f.evidence


# ------------------------------------------------------------------ recorte curto, plano de verba e classe

@pytest.fixture()
def demo(client):
    login(client)
    assert client.post("/api/imports/demo", headers={"X-CSRFToken": api_token(client)}).status_code == 201
    return client


def test_short_period_keeps_the_budget_plan_and_admits_anomalies_were_not_checked(demo):
    whole = demo.get("/api/ml/insights").get_json()
    short = demo.get("/api/ml/insights?start=2025-12-02&end=2025-12-31").get_json()
    assert whole["budget_plan"]["status"] == short["budget_plan"]["status"] == "ok"
    assert short["budget_plan"]["gain"] == pytest.approx(whole["budget_plan"]["gain"])
    assert short["budget_plan"]["history_end"] == "2025-12-31"
    assert not [r for r in short["recommendations"] if r["id"] in ("pause_to_scale", "platform_shift")]
    assert whole["anomaly_status"] == "ok"
    assert short["anomaly_status"] == "insufficient" and "12 semanas" in short["anomaly_message"]


def test_plan_warns_when_the_increase_goes_to_campaigns_that_sell_to_old_customers(demo):
    note = demo.get("/api/ml/insights").get_json()["budget_plan"]["new_customers_note"]
    assert "Pesquisa - Marca" in note and "Remarketing - Carrinho" in note and "clientes novos" in note
    assert "Panelas (Mercado Ads)" not in note


def test_seasonal_peaks_are_listed_for_the_dashboard(demo):
    peaks = demo.get("/api/ml/insights").get_json()["anomaly_seasonal"]
    assert "Black Friday" in {p["event"] for p in peaks} and all(p["count"] > 0 for p in peaks)


def test_campaigns_without_a_class_are_named_with_the_reason(demo):
    r = demo.get("/api/ml/classification").get_json()
    left = {x["campaign"]: x["reason"] for x in r["not_classified_rows"]}
    assert len(left) == r["not_classified"] == 2 and "YouTube - Institucional (Google Ads)" in left
    assert all("abaixo do mínimo para classificar" in reason for reason in left.values())


def test_ctr_wear_is_a_hypothesis_to_check_on_the_platform(demo):
    worn = [a for a in demo.get("/api/alerts?per_page=100").get_json()["alerts"]
            if a["category"] == "fatigue" and "TikTok" in a["entity"]]
    assert "pode ser desgaste do criativo" in worn[0]["recommendation"] and "Confira a frequência" in worn[0]["recommendation"]


def test_goals_change_alerts_right_away(client):
    """C-23: criar ou apagar meta só aparecia nos alertas depois de 15 minutos."""
    from tests.test_imports_api import upload
    login(client)
    raw = "data;plataforma;campanha;investimento;receita\n" + "".join(f"2026-01-{d:02d};Google;A;100;300\n" for d in range(1, 32))
    upload(client, raw.encode())
    open_goals = lambda: [a for a in client.get("/api/alerts?status=open").get_json()["alerts"] if a["category"] == "goal_breach"]
    assert open_goals() == []
    goal = json_req(client, "POST", "/api/goals", {"metric": "roas_min", "value": 5}).get_json()["goals"][0]
    assert len(open_goals()) == 1
    json_req(client, "DELETE", f"/api/goals/{goal['id']}")
    assert open_goals() == []


def test_goal_saved_during_an_evaluation_is_not_missed(client, monkeypatch):
    """Duas metas seguidas: a segunda chegava no meio da avaliação da primeira e esperava 15 minutos."""
    from services import goals_service
    from tests.test_imports_api import upload
    login(client)
    raw = "data;plataforma;campanha;investimento;receita\n" + "".join(f"2026-01-{d:02d};Google;A;100;300\n" for d in range(1, 32))
    upload(client, raw.encode())
    evaluate, calls = eng.evaluate, []

    def slow(*args):
        if not calls:
            goals_service.save(1, None, None, "roas_min", "5")
        calls.append(1)
        return evaluate(*args)
    monkeypatch.setattr(eng, "evaluate", slow)
    alerts = lambda: {a["metric"] for a in client.get("/api/alerts?status=open").get_json()["alerts"] if a["category"] == "goal_breach"}
    assert alerts() == set() and alerts() == {"roas_min"}

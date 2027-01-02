"""Modelos de desgaste, plano de verba e confiança da classe: dados simulados com resposta conhecida e a base de demonstração."""
import numpy as np
import pandas as pd
import pytest

from ai import fallback, guardrails
from machine_learning import budget_optimizer as bo
from machine_learning import classification as cl
from machine_learning import trend_detection as td
from machine_learning.common import entity_features
from scripts.avaliar_modelos import DAYS, NAMES, shop
from services.alert_engine import CATEGORIES, Finding, _drop_followers
from tests.conftest import api_token, json_req, login, personal_ws
from tests.test_imports_api import upload


@pytest.fixture(scope="module")
def demo_frame():
    from pathlib import Path
    from services.data_processing import process_file
    path = Path("sample_data/demo_loja_brasil_2025.csv")
    df, _ = process_file(path.read_bytes(), path.name)
    return df.assign(campaign=df["campaign_name"])


@pytest.fixture()
def demo(client):
    login(client)
    assert client.post("/api/imports/demo", headers={"X-CSRFToken": api_token(client)}).status_code == 201
    return client


# --------------------------------------------------------------------------- desgaste

def test_mann_kendall_direction_and_ties():
    up = np.arange(10.0)
    assert td.mann_kendall(up, 1) < .001 and td.mann_kendall(up, -1) == 1.0
    assert td.mann_kendall(np.ones(10), 1) == 1.0


def test_benjamini_hochberg_is_stricter_than_raw_cut():
    p = np.array([.001, .04, .045, .2, .9])
    assert td.benjamini_hochberg(p, .05).tolist() == [True, False, False, False, False]
    assert td.benjamini_hochberg(np.array([]), .05).size == 0


def test_fatigue_finds_the_planted_event(demo_frame):
    items = td.by_scope(td.detect(demo_frame)["items"])
    tiktok = next(i for i in items if i["scope"] == "Vídeo - Organizadores")
    assert tiktok["metric"] == "ctr" and tiktok["since"] == "2025-09-01" and tiktok["change_pct"] < -50
    assert tiktok["detected"] <= "2025-10-12"
    assert {i["scope"] for i in items} == {"Vídeo - Organizadores", "Shopping - Utilidades"}     # só os dois plantados


def test_fatigue_ignores_a_drop_shared_by_every_campaign():
    df, _ = shop(np.random.default_rng(1))
    assert td.detect(df)["items"] == []
    fade = np.clip(1 - (df["date"] - DAYS[250]).dt.days / 100 * .6, .4, 1)
    df["conversions"] = np.round(df["conversions"] * fade)
    df["clicks"] = np.round(df["clicks"] * fade)
    assert [i for i in td.detect(df)["items"] if i["metric"] == "ctr"] == []


def test_fatigue_drops_recovered_and_small_campaigns():
    df, _ = shop(np.random.default_rng(2), fade=(4, 150, 60, .4))
    name = NAMES[4]
    assert name in {i["scope"] for i in td.detect(df[df["date"] <= DAYS[225]])["items"]}
    fixed = df.copy()
    later = (fixed["campaign"] == name) & (fixed["date"] > DAYS[225])
    fixed.loc[later, "impressions"] *= .4                        # o CTR volta ao nível anterior
    assert (name, "ctr") not in {(i["scope"], i["metric"]) for i in td.detect(fixed)["items"]}
    tiny = df.assign(clicks=df["clicks"] / 1000)
    assert td.detect(tiny)["items"] == []


def test_fatigue_needs_history(demo_frame):
    short = demo_frame[demo_frame["date"] < "2025-02-10"]
    assert td.detect(short)["status"] == "insufficient"


# --------------------------------------------------------------------------- verba

def test_allocate_keeps_total_respects_limits_and_equalizes_marginal_return():
    spend, value, beta = np.array([100., 100, 100]), np.array([300., 200, 190]), np.array([.5, .5, .5])
    new = bo.allocate(spend, value, beta, max_change=.9)
    assert new.sum() == pytest.approx(300, rel=1e-6)
    marginal = beta * value / spend * (new / spend) ** (beta - 1)
    assert np.ptp(marginal) < 1e-4
    capped = bo.allocate(spend, value, beta, max_change=.1)
    assert capped.sum() == pytest.approx(300, rel=1e-6) and capped.min() >= 90 - 1e-6 and capped.max() <= 110 + 1e-6


def test_budget_plan_beats_the_current_split_when_the_truth_is_known():
    beta = np.random.default_rng(3).uniform(.4, .95, len(NAMES))
    df, _ = shop(np.random.default_rng(4), beta=beta, budget_sd=.25)
    plan = bo.recommend(df)
    assert plan["status"] == "ok" and plan["basis"] == "margem"
    assert sum(r["suggested"] for r in plan["rows"]) == pytest.approx(plan["total_spend"], rel=1e-4)
    assert all(abs(r["change_pct"]) <= 20.01 for r in plan["rows"])
    assert plan["gain_low"] < plan["gain"] < plan["gain_high"]
    last = df[df["date"] > DAYS[-1] - pd.Timedelta(days=28)]
    margin = (last["revenue"] - last["cogs"]).groupby(last["campaign"]).sum()
    true = sum(margin[r["campaign"]] * ((r["suggested"] / r["spend"]) ** beta[NAMES.index(r["campaign"])] - 1) for r in plan["rows"])
    assert true > 0


def test_budget_plan_uses_revenue_when_cost_is_unknown_and_refuses_short_history(demo_frame):
    partial = demo_frame.copy()
    partial.loc[partial["campaign"] == partial["campaign"].iloc[0], "cogs"] = np.nan
    assert bo.recommend(partial)["basis"] == "receita"
    # custo só nos produtos de margem baixa: 5% das vendas não podem falar pela campanha inteira
    few = demo_frame.copy()
    best = few["campaign"] == "Shopping - Utilidades"
    few.loc[best & (few["date"].dt.day > 2), "cogs"] = np.nan
    assert few.loc[best, "cogs"].notna().any() and bo.recommend(few)["basis"] == "receita"
    assert bo.recommend(demo_frame[demo_frame["date"] < "2025-02-01"])["status"] == "insufficient"


# --------------------------------------------------------------------------- confiança da classe

def test_vectorized_rules_match_the_official_rules(demo_frame):
    f = entity_features(demo_frame, "campaign").dropna(subset=["roas", "cpa", "ctr"])
    t = cl.thresholds(f)
    official = [cl.rule_label(r, t)[0] for _, r in f.iterrows()]
    fast = cl._labels(*(f[c].to_numpy(float)[None, :] for c in ("roas", "cpa", "ctr", "conversions")))[0]
    assert fast.tolist() == official


def test_class_confidence_range_and_borderline_flag(demo_frame):
    r = cl.classify(demo_frame)
    assert all(0 <= x["class_confidence"] <= 1 and x["borderline"] == (x["class_confidence"] < cl.CONFIDENT) for x in r["rows"])
    assert {x["borderline"] for x in r["rows"]} == {True, False}
    short = cl.classify(demo_frame[demo_frame["date"] >= "2025-12-01"])
    assert short["confidence_method"] is None and "class_confidence" not in short["rows"][0]


# --------------------------------------------------------------------------- alertas e integração

def test_campaign_drop_that_follows_the_account_is_not_an_alert():
    def drop(name, current):
        return Finding("revenue_drop", "campaign", name, "revenue", name, current, 100, "", "", "")
    now, prev = {"revenue": 60}, {"revenue": 100}
    kept = _drop_followers([drop("acompanha", 55), drop("pior", 30)], now, prev, "Atenção: Black Friday", 5)
    assert [f.entity for f in kept] == ["pior"]
    assert len(_drop_followers([drop("acompanha", 55)], now, prev, None, 5)) == 1         # sem data forte nem alerta da conta


def test_demo_end_to_end(demo, app):
    ins = demo.get("/api/ml/insights").get_json()
    assert ins["budget_plan"]["status"] == "ok" and "budget_plan" in {r["id"] for r in ins["recommendations"]}
    # a estimativa vem em % da margem, ao lado do que a simulação mediu, e não como "chance de mais de 99%"
    plan_card = next(r for r in ins["recommendations"] if r["id"] == "budget_plan")
    assert plan_card["indicator"]["value"] == "+10%" and "6,6%" in plan_card["caveat"]
    assert not {"pause_to_scale", "platform_shift"} & {r["id"] for r in ins["recommendations"]}      # não se contradizem
    assert "Vídeo - Organizadores (TikTok Ads)" in {i["scope"] for i in ins["fatigue"]}

    assert json_req(demo, "POST", "/api/alerts/refresh").status_code == 200
    alerts = demo.get("/api/alerts?per_page=100").get_json()["alerts"]
    worn = [a for a in alerts if a["category"] == "fatigue"]
    assert worn and all(a["priority"] == CATEGORIES["fatigue"][2] for a in worn)
    assert not any("BRL" in (a["evidence"] or "") for a in alerts)

    from ai.context import build
    from services.filters import FilterSpec
    with app.app_context():
        ctx = build(personal_ws("ana@orga.com"), FilterSpec())["context"]
    for question, expected in (("Como devo dividir a verba entre as campanhas?", "Ganho estimado"),
                               ("Quais campanhas estão perdendo força?", "Vídeo - Organizadores")):
        answer = fallback.answer(ctx, question)
        assert expected in answer and guardrails.check(answer, ctx)["ok"], answer


def test_costs_are_converted_with_the_same_rate_as_revenue(client):
    login(client)
    upload(client, b"date,platform,ad_spend,revenue,cogs,other_costs\n2024-01-01,Google,100,1000,400,50\n", "usd.csv", currency="USD")
    json_req(client, "POST", "/api/workspaces/current/rates", {"currency": "USD", "rate": 5, "valid_from": "2024-01-01"})
    values = client.get("/api/finance/summary").get_json()["current"]
    assert values["gross_profit"] == pytest.approx(3000) and values["net_profit"] == pytest.approx(2250)


def test_alerts_store_plain_python_numbers(demo, app):
    """O PostgreSQL recusa np.float64; o SQLite aceita e escondia o erro."""
    from services import alert_service
    from services.alert_engine import Finding as F
    from database.models import Alert
    alert = Alert()
    alert_service._fill(alert, F("cac_rising", "account", "Conta", "cac", "t", np.float64(2.5), np.float64("nan"), "", "", "", impact=np.float64(-1)), {}, "BRL")
    assert [type(v) for v in (alert.current_value, alert.reference_value, alert.impact)] == [float, type(None), float]


def test_group_matches_aggregate_with_missing_values():
    from services import metrics
    rng = np.random.default_rng(5)
    df = pd.DataFrame({c: np.where(rng.random(400) < .3, np.nan, rng.integers(0, 50, 400)).astype(float) for c in metrics.BASE})
    df["a"], df["b"] = rng.choice(["x", "y", "z"], 400), rng.choice(["p", "q"], 400)
    df.loc[df["a"] == "z", ["clicks", "revenue"]] = np.nan          # plataforma que não informa a métrica
    for by in ("a", ["a", "b"]):
        rows = metrics.group(df, by)
        expected = [metrics.aggregate(part) for _, part in df.groupby(by, sort=True)]
        assert len(rows) == len(expected)
        for got, want in zip(rows, expected):
            assert {k: got[k] for k in want} == pytest.approx(want)
    assert metrics.group(df, "a")[2]["unavailable"] == ["revenue", "clicks"]


def test_short_period_is_not_classified(demo):
    """C-19: um único dia bastava para mandar escalar e pausar campanhas."""
    r = demo.get("/api/ml/classification?start=2025-12-31&end=2025-12-31").get_json()
    assert r["status"] == "insufficient" and "tem 1 dia," in r["message"]
    i = demo.get("/api/ml/insights?start=2025-12-31&end=2025-12-31").get_json()
    assert "tem 1 dia," in i["classification_message"]
    assert demo.get("/api/ml/classification?start=2025-12-25&end=2025-12-31").get_json()["status"] == "ok"


def test_short_period_without_history_does_not_move_budget(client):
    """Sem histórico para o plano de verba, a conta simples mandava mover verba com um dia de vendas."""
    from tests.test_imports_api import upload
    login(client)
    raw = "data;plataforma;campanha;investimento;receita\n" + "".join(
        f"2026-01-0{d};{p};{p};100;{rev}\n" for d in range(1, 9) for p, rev in (("Google", 500), ("Meta", 200)))
    upload(client, raw.encode())
    ids = lambda q: [r["id"] for r in client.get("/api/ml/insights" + q).get_json()["recommendations"]]
    assert "platform_shift" in ids("") and ids("?start=2026-01-08&end=2026-01-08") == []


def test_insights_say_when_campaigns_were_not_compared(demo):
    """C-17: com 2 campanhas de Meta Ads a tela afirmava que nenhuma estava abaixo das demais."""
    i = demo.get("/api/ml/insights?platform=Meta Ads").get_json()
    assert i["top"] is None and "poucas campanhas" in i["classification_message"]
    assert demo.get("/api/ml/insights").get_json()["classification_message"] is None

from pathlib import Path

import pandas as pd
import pytest

from tests.conftest import csrf_token, login
from tests.test_imports_api import upload

SAMPLE = Path("sample_data/global_ads_performance_dataset.csv")


@pytest.fixture()
def loaded(client):
    login(client)
    assert upload(client, SAMPLE.read_bytes(), SAMPLE.name).status_code == 201
    return client


@pytest.fixture(scope="module")
def src():
    df = pd.read_csv(SAMPLE, parse_dates=["date"])
    df["campaign"] = df[["platform", "campaign_type", "country", "industry"]].agg(" / ".join, axis=1)
    return df


def roas(df):
    return df.revenue.sum() / df.ad_spend.sum()


# --------------------------------------------------------------------------- #
# Detalhamento
# --------------------------------------------------------------------------- #

def test_breakdown_by_country_matches_pandas(loaded, src):
    r = loaded.get("/api/analytics/breakdown?group_by=country").get_json()
    assert r["row_count"] == 7 and r["meta"]["campaign_rule"] is None
    for row in r["rows"]:
        part = src[src.country == row["country"]]
        assert row["ad_spend"] == pytest.approx(part.ad_spend.sum())
        assert row["roas"] == pytest.approx(roas(part))
        assert row["ctr"] == pytest.approx(part.clicks.sum() / part.impressions.sum() * 100)
    spends = [x["ad_spend"] for x in r["rows"]]
    assert spends == sorted(spends, reverse=True)
    assert sum(x["spend_share"] for x in r["rows"]) == pytest.approx(100)
    assert r["totals"]["revenue"] == pytest.approx(src.revenue.sum())


def test_breakdown_two_dimensions(loaded, src):
    r = loaded.get("/api/analytics/breakdown?group_by=platform,campaign_type").get_json()
    assert r["row_count"] == src.groupby(["platform", "campaign_type"]).ngroups
    row = next(x for x in r["rows"] if x["platform"] == "Meta Ads" and x["campaign_type"] == "Video")
    part = src[(src.platform == "Meta Ads") & (src.campaign_type == "Video")]
    assert row["roas"] == pytest.approx(roas(part))
    assert r["trend"] is None


def test_breakdown_respects_global_filters(loaded, src):
    r = loaded.get("/api/analytics/breakdown?group_by=industry&country=UK&start=2024-07-01").get_json()
    part = src[(src.country == "UK") & (src.date >= "2024-07-01")]
    assert r["totals"]["ad_spend"] == pytest.approx(part.ad_spend.sum())
    assert {x["industry"] for x in r["rows"]} == set(part.industry)


def test_trend_top_segments(loaded, src):
    t = loaded.get("/api/analytics/breakdown?group_by=country").get_json()["trend"]
    top5 = list(src.groupby("country").ad_spend.sum().sort_values(ascending=False).index[:5])
    assert [s["name"] for s in t["series"]] == top5 and t["omitted"] == 2
    usa = src[(src.country == top5[0]) & (src.date.dt.month == 1)]
    assert t["series"][0]["values"][0] == pytest.approx(roas(usa))


def test_campaign_definition_and_ranking(loaded, src):
    r = loaded.get("/api/analytics/breakdown?group_by=campaign").get_json()
    assert r["row_count"] == src.campaign.nunique() == 407
    assert "plataforma / tipo / país / setor" in r["meta"]["campaign_rule"]
    rk = r["ranking"]
    camp = src.groupby("campaign").agg(spend=("ad_spend", "sum"), rev=("revenue", "sum"))
    camp["roas"] = camp.rev / camp.spend
    threshold = camp.spend.median()
    eligible = camp[camp.spend >= threshold].sort_values("roas", ascending=False)
    assert rk["min_spend"] == pytest.approx(threshold) and rk["eligible"] == len(eligible)
    assert [x["campaign"] for x in rk["best"]] == list(eligible.index[:5])
    assert [x["campaign"] for x in rk["worst"]] == list(eligible.index[::-1][:5])
    assert all(x["ad_spend"] >= threshold for x in rk["best"] + rk["worst"])


def test_ranking_needs_enough_campaigns(client):
    login(client)
    raw = b"date,platform,ad_spend,revenue\n2024-01-01,Google,10,30\n2024-01-01,Meta,10,20\n"
    upload(client, raw)
    rk = client.get("/api/analytics/breakdown?group_by=platform").get_json()["ranking"]
    assert rk.get("insufficient") is True and rk["best"] == []


def test_named_campaigns_are_used_when_present(client):
    login(client)
    raw = (b"date,platform,campaign,ad_spend,revenue\n"
           b"2024-01-01,Google,Black Friday,10,30\n2024-01-02,Google,Black Friday,10,30\n"
           b"2024-01-01,Meta,Black Friday,10,20\n")
    upload(client, raw)
    r = client.get("/api/analytics/breakdown?group_by=campaign").get_json()
    names = {x["campaign"] for x in r["rows"]}
    assert names == {"Black Friday (Google Ads)", "Black Friday (Meta Ads)"}
    assert "nome informado" in r["meta"]["campaign_rule"]


@pytest.mark.parametrize("q", ["group_by=foo", "group_by=country,country", "group_by=a,b,c", "group_by="])
def test_breakdown_bad_dimension(loaded, q):
    assert loaded.get("/api/analytics/breakdown?" + q).status_code == 400


def test_breakdown_empty_states(client):
    login(client)
    r = client.get("/api/analytics/breakdown?group_by=platform").get_json()
    assert r["empty"] is True and r["meta"]["has_any_data"] is False


# --------------------------------------------------------------------------- #
# Comparativo
# --------------------------------------------------------------------------- #

def test_compare_platforms_matches_pandas(loaded, src):
    r = loaded.get("/api/analytics/compare?dimension=platform&a=Google Ads&b=TikTok Ads").get_json()
    g, t = src[src.platform == "Google Ads"], src[src.platform == "TikTok Ads"]
    rows = {x["metric"]: x for x in r["rows"]}
    assert rows["roas"]["a"] == pytest.approx(roas(g)) and rows["roas"]["b"] == pytest.approx(roas(t))
    assert rows["roas"]["diff_pct"] == pytest.approx((roas(g) / roas(t) - 1) * 100)
    assert rows["roas"]["better"] == "b" and rows["cpa"]["better"] == "b"
    assert rows["ad_spend"]["better"] is None        # volume não tem "melhor"
    assert rows["revenue"]["better"] is None and rows["conversions"]["better"] is None
    assert rows["cpc"]["a"] == pytest.approx(g.ad_spend.sum() / g.clicks.sum())
    assert "ROAS" in r["strengths"]["b"] and r["strengths"]["a"] == []
    assert {v["metric"] for v in r["volume"]} == {"ad_spend", "revenue", "conversions"}
    assert any("atribui conversões" in n for n in r["meta"]["notes"])
    assert len(r["roas_monthly"]["months"]) == 12
    dec = g[g.date.dt.month == 12]
    assert r["roas_monthly"]["a"][-1] == pytest.approx(roas(dec))


def test_compare_ignores_filter_on_compared_dimension_only(loaded, src):
    q = "dimension=platform&a=Google Ads&b=Meta Ads&platform=TikTok Ads&country=UK"
    r = loaded.get("/api/analytics/compare?" + q).get_json()
    assert r["meta"]["ignored_filters"] == ["Plataforma"]
    part = src[(src.platform == "Meta Ads") & (src.country == "UK")]
    assert r["b"]["metrics"]["revenue"] == pytest.approx(part.revenue.sum())


def test_compare_campaigns_uses_only_period(loaded, src):
    a, b = "TikTok Ads / Display / UAE / SaaS", "Google Ads / Shopping / USA / E-commerce"
    q = f"dimension=campaign&a={a}&b={b}&country=India&start=2024-01-01&end=2024-12-31"
    r = loaded.get("/api/analytics/compare", query_string=dict(
        dimension="campaign", a=a, b=b, country="India", start="2024-01-01", end="2024-12-31")).get_json()
    assert r["meta"]["filters"]["country"] == []
    assert r["a"]["metrics"]["roas"] == pytest.approx(roas(src[src.campaign == a]))


def test_compare_countries_and_industries(loaded, src):
    r = loaded.get("/api/analytics/compare?dimension=industry&a=SaaS&b=Fintech").get_json()
    assert r["a"]["metrics"]["ad_spend"] == pytest.approx(src[src.industry == "SaaS"].ad_spend.sum())
    assert not any("atribui" in n for n in r["meta"]["notes"])


@pytest.mark.parametrize("q,code", [
    ("dimension=platform&a=Google Ads&b=Google Ads", 400),
    ("dimension=platform&a=Google Ads", 400),
    ("dimension=nope&a=x&b=y", 400),
    ("dimension=platform&a=Google Ads&b=LinkedIn Ads", 404),
    ("dimension=platform&a=" + "x" * 400 + "&b=y", 400),
])
def test_compare_errors(loaded, q, code):
    r = loaded.get("/api/analytics/compare?" + q)
    assert r.status_code == code and r.get_json()["error"]


def test_entities_sorted_by_spend(loaded, src):
    vals = loaded.get("/api/analytics/entities?dimension=country").get_json()["values"]
    expected = list(src.groupby("country").ad_spend.sum().sort_values(ascending=False).index)
    assert [v["value"] for v in vals] == expected
    camps = loaded.get("/api/analytics/entities?dimension=campaign").get_json()
    assert len(camps["values"]) == 407 and camps["campaign_rule"]


def test_analytics_tenant_isolation(loaded):
    loaded.post("/logout", data={"csrf_token": csrf_token(loaded, "/dashboard")})
    login(loaded, email="bruno@orgb.com")
    assert loaded.get("/api/analytics/breakdown?group_by=platform").get_json()["empty"] is True
    assert loaded.get("/api/analytics/entities?dimension=platform").get_json()["values"] == []
    assert loaded.get("/api/analytics/compare?dimension=platform&a=Google Ads&b=Meta Ads").status_code == 404


def test_analytics_requires_login(client):
    for url in ("/api/analytics/breakdown", "/api/analytics/entities", "/api/analytics/compare"):
        assert client.get(url).status_code == 401


def test_pages_render(loaded):
    for path in ("/detalhamento", "/comparativo"):
        html = loaded.get(path).get_data(as_text=True)
        assert 'id="header-filters"' in html and "chart.umd.min.js" in html


def test_best_campaigns_are_above_the_average(client):
    """C-16: a 3ª de 6 entrava entre as melhores mesmo abaixo da média da conta."""
    login(client)
    raw = "data;plataforma;campanha;investimento;receita\n" + "".join(
        f"2026-01-01;Google;{name};{spend};{spend * roas_}\n"
        for name, spend, roas_ in (("A", 500, 10), ("B", 400, 9), ("C", 100, 4), ("D", 100, 3), ("E", 100, 2), ("F", 100, 1)))
    upload(client, raw.encode())
    rk = client.get("/api/analytics/breakdown?group_by=campaign").get_json()["ranking"]
    assert [c["campaign"] for c in rk["best"]] == ["A (Google Ads)", "B (Google Ads)"] and len(rk["worst"]) == 3


def test_worst_campaigns_are_below_the_average(client):
    """V-52: campanha acima da média aparecia em vermelho no ranking e em verde na tabela do Detalhamento."""
    login(client)
    raw = "data;plataforma;campanha;investimento;receita\n" + "".join(
        f"2026-01-01;Google;{name};{spend};{spend * roas_}\n"
        for name, spend, roas_ in (("A", 500, 2), ("B", 400, 10), ("C", 400, 9), ("D", 400, 8)))
    upload(client, raw.encode())
    r = client.get("/api/analytics/breakdown?group_by=campaign").get_json()
    worst = [c["campaign"] for c in r["ranking"]["worst"]]
    assert worst == ["A (Google Ads)"] and r["totals"]["roas"] < 8

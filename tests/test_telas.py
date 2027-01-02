"""O que as telas mostram: mesmo período em todas, hora com fuso, empate sem vencedor e visitante só de consulta."""
from services.times import iso_utc
from tests.conftest import api_token, csrf_token, login
from tests.test_imports_api import upload

CSV = ("data;plataforma;campanha;investimento;receita;conversoes;custo_produtos\n"
       "05/01/2024;Google;A;100;400;4;100\n05/02/2024;Google;A;200;900;9;200\n05/03/2024;Meta;B;102;430;4;100\n").encode()


def test_finance_without_period_matches_the_overview(client):
    login(client)
    upload(client, CSV)
    overview = client.get("/api/dashboard/overview").get_json()
    summary = client.get("/api/finance/summary").get_json()
    rows = client.get("/api/finance/breakdown?group_by=platform").get_json()
    assert summary["current"]["revenue"] == overview["kpis"]["revenue"] == 1730
    assert sum(r["revenue"] for r in rows["rows"]) == 1730
    assert (summary["current"]["period"]["start"], summary["current"]["period"]["end"]) == ("2024-01-05", "2024-03-05")
    assert rows["period"] == summary["current"]["period"]
    assert summary["comparison"]["label"] == overview["comparison"]["label"]
    assert summary["comparison"]["change_pct"]["revenue"] == overview["comparison"]["change_pct"]["revenue"]


def test_dates_leave_the_api_with_time_zone(client):
    login(client)
    upload(client, CSV)
    sent = client.get("/api/imports").get_json()["imports"][0]["created_at"]
    joined = client.get("/api/workspaces/current").get_json()["members"][0]["joined_at"]
    assert sent.endswith("+00:00") and joined.endswith("+00:00")
    assert iso_utc(None) is None


def test_comparison_has_no_winner_below_five_percent(client):
    login(client)
    upload(client, CSV)
    data = client.get("/api/analytics/compare?dimension=platform&a=Google Ads&b=Meta Ads&start=2024-01-01&end=2024-03-31").get_json()
    rows = {r["metric"]: r for r in data["rows"]}
    assert 0 < rows["roas"]["diff_pct"] < 5 and rows["roas"]["better"] is None      # 4,33x contra 4,22x
    assert rows["cpa"]["better"] == "a" and data["strengths"]["a"] == ["CPA"]


def test_guest_pages_have_no_write_actions(app):
    app.config.update(GUEST_LOGIN=True, DEMO_EMAIL="ana@orga.com")
    c = app.test_client()
    c.post("/visitante", data={"csrf_token": csrf_token(c)})
    html = c.get("/configuracoes").get_data(as_text=True)
    assert "Visitante" in html and "Proprietário" not in html and "Você está como visitante" in html
    for action in ("Salvar perfil", "Alterar senha", "Excluir minha conta", "Notificações por e-mail"):
        assert action not in html
    ws = c.get("/api/workspaces/current").get_json()
    assert ws["role_label"] == "Visitante" and not any(ws["permissions"].values())
    owner = app.test_client()
    login(owner)
    assert "Você está como visitante" not in owner.get("/configuracoes").get_data(as_text=True)


def test_screens_do_not_promise_email_when_sending_is_off(app, client):
    app.config["MAIL_BACKEND"] = "console"
    off = "O envio de e-mails está desligado neste servidor"
    forgot = client.post("/esqueci-senha", data={"csrf_token": csrf_token(client), "email": "ana@orga.com"}, follow_redirects=True)
    assert off in forgot.get_data(as_text=True) and "vai receber um link" not in forgot.get_data(as_text=True)
    login(client)
    h = {"X-CSRFToken": api_token(client)}
    assert client.post("/api/workspaces", json={"name": "Equipe"}, headers=h).status_code == 201
    r = client.post("/api/workspaces/current/invitations", json={"email": "nova@exemplo.com", "role": "member"}, headers=h)
    assert r.status_code == 201 and r.get_json()["email_sent"] is False


def test_password_error_names_the_field(client):
    login(client)
    page = client.post("/configuracoes/senha", data={"csrf_token": csrf_token(client, "/configuracoes"), "current": "errada", "new": "x", "confirm": "x"},
                       follow_redirects=True).get_data(as_text=True)
    assert 'data-kind="error:current"' in page


def test_model_texts_write_money_with_symbol():
    import pandas as pd
    from machine_learning.classification import rule_label
    from machine_learning.daily_forecast import _factors
    t = {"roas_p20": 1, "roas_p40": 2, "roas_p75": 3, "cpa_p50": 50, "cpa_p80": 80, "ctr_p25": 1, "conv_p25": 5}
    row = pd.Series({"roas": 4.0, "cpa": 30.0, "ctr": 2.0, "conversions": 20})
    assert "R$ 30,00" in rule_label(row, t, "R$ ")[1][1]
    days = pd.Series(range(1, 61), index=pd.date_range("2024-01-01", periods=60), dtype=float)
    text = " ".join(_factors("revenue", days, "ridge", {"coefs": {"investimento": 7.35, "tendencia": -2.0}}, "BRL"))
    assert "BRL" not in text and "Cada R$ 1 a mais" in text and "R$ 7,35 de receita" in text and "cai R$ 60,00 por mês" in text


def test_screens_arrive_with_a_skeleton(client):
    """V-46: o conteúdo ficava vazio até o script e a lista de filtros chegarem."""
    login(client)
    for path in ("/dashboard", "/detalhamento", "/comparativo", "/previsoes", "/financeiro", "/alertas", "/metas", "/relatorio", "/workspaces"):
        html = client.get(path).get_data(as_text=True)
        assert 'id="page"' in html and 'class="skeleton ' in html, path

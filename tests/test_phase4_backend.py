from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import select

from database.connection import get_session
from database.models import User
from tests.conftest import PASSWORD, csrf_token, login
from tests.test_imports_api import upload

SAMPLE = Path("sample_data/global_ads_performance_dataset.csv")


def change(client, current, new, confirm):
    token = csrf_token(client, "/configuracoes")
    return client.post("/configuracoes/senha", data={"csrf_token": token, "current": current, "new": new, "confirm": confirm},
                       follow_redirects=True)


def test_settings_page_shows_profile(client):
    login(client)
    html = client.get("/configuracoes").get_data(as_text=True)
    assert "ana@orga.com" in html and "Proprietário" in html and "Empresa A" in html


@pytest.mark.parametrize("current,new,confirm,msg", [
    ("errada-errada", "nova-senha-123", "nova-senha-123", "senha atual está incorreta"),
    (PASSWORD, "curta", "curta", "pelo menos"),
    (PASSWORD, "nova-senha-123", "outra-senha-123", "confirmação não confere"),
    (PASSWORD, PASSWORD, PASSWORD, "diferente da atual"),
])
def test_change_password_validations(client, current, new, confirm, msg):
    login(client)
    assert msg in change(client, current, new, confirm).get_data(as_text=True)


def test_change_password_works(client, app):
    login(client)
    assert "Senha alterada." in change(client, PASSWORD, "nova-senha-123", "nova-senha-123").get_data(as_text=True)
    client.post("/logout", data={"csrf_token": csrf_token(client, "/dashboard")})
    assert login(client).status_code == 401
    assert login(client, password="nova-senha-123").status_code == 302


def test_reset_password_cli(app):
    runner = app.test_cli_runner()
    r = runner.invoke(args=["reset-password", "--email", "vera@orga.com"], input="senha-nova-999\nsenha-nova-999\n")
    assert r.exit_code == 0 and "redefinida" in r.output
    r = runner.invoke(args=["reset-password", "--email", "ninguem@x.com"], input="senha-nova-999\nsenha-nova-999\n")
    assert r.exit_code != 0


def test_default_comparison_is_last_complete_month(client):
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name)
    ov = client.get("/api/dashboard/overview").get_json()
    c = ov["comparison"]
    src = pd.read_csv(SAMPLE, parse_dates=["date"])
    dec, nov = src[src.date.dt.month == 12], src[src.date.dt.month == 11]
    assert c["kind"] == "last_month" and c["label"] == "dez/24 vs. nov/24"
    assert c["change_pct"]["revenue"] == pytest.approx((dec.revenue.sum() / nov.revenue.sum() - 1) * 100)
    # Com período explícito continua comparando com o período anterior de mesma duração
    ov2 = client.get("/api/dashboard/overview?start=2024-07-01&end=2024-09-30").get_json()
    assert ov2["comparison"]["kind"] == "previous_period"


def test_report_has_preview_and_size(client):
    login(client)
    body = upload(client, SAMPLE.read_bytes(), SAMPLE.name).get_json()
    rep = body["report"]
    assert rep["file_size"] == len(SAMPLE.read_bytes()) and len(rep["preview"]) == 8
    first = pd.read_csv(SAMPLE, nrows=1).iloc[0]
    assert rep["preview"][0]["source_row"] == 2 and rep["preview"][0]["ad_spend"] == pytest.approx(first.ad_spend)


def test_no_comparison_when_data_does_not_cover_the_previous_period(client):
    """B-09: mar a dez contra 306 dias anteriores, com dados só desde janeiro, dava "+549,5%"."""
    login(client)
    upload(client, SAMPLE.read_bytes(), SAMPLE.name)                     # jan a dez de 2024
    q = "?start=2024-03-01&end=2024-12-31"
    assert client.get("/api/dashboard/overview" + q).get_json()["comparison"]["kind"] == "last_month"
    assert client.get("/api/finance/summary" + q).get_json()["comparison"] is None
    q = "?start=2024-07-01&end=2024-12-31"                               # faltam só 2 dos 184 dias: compara
    assert client.get("/api/dashboard/overview" + q).get_json()["comparison"]["kind"] == "previous_period"
    assert client.get("/api/finance/summary" + q).get_json()["comparison"]["values"]["revenue"] > 0

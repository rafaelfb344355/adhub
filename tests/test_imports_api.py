import json
import io
from pathlib import Path

import pandas as pd
import pytest

from app import create_app
from tests.conftest import api_token, csrf_token, login

SAMPLE = Path("sample_data/global_ads_performance_dataset.csv")


def upload(client, raw, name="dados.csv", token=None, **form):
    token = token or api_token(client)
    data = {"file": (io.BytesIO(raw), name), **form}
    return client.post("/api/imports", data=data, headers={"X-CSRFToken": token},
                       content_type="multipart/form-data")


@pytest.fixture()
def admin(client):
    login(client)
    return client


def logout(client):
    client.post("/logout", data={"csrf_token": csrf_token(client, "/dashboard")})


# --------------------------------------------------------------------------- #
# Upload e relatório
# --------------------------------------------------------------------------- #

def test_upload_sample_returns_report(admin, app, tmp_path):
    r = upload(admin, SAMPLE.read_bytes(), SAMPLE.name)
    assert r.status_code == 201
    body = r.get_json()
    rep = body["report"]
    assert body["rows_imported"] == 1800 and rep["status"] == "success" and rep["rows_dropped"] == 0
    assert body["currency"] == "BRL" and body["currency_assumed"] is True
    assert {c["target"] for c in rep["columns_identified"]} >= {"date", "platform", "ad_spend", "revenue"}
    stored = list((tmp_path / "uploads").rglob("*.csv"))
    assert len(stored) == 1 and stored[0].parent.name.startswith("ws-")
    listing = admin.get("/api/imports").get_json()["imports"]
    assert len(listing) == 1 and listing[0]["id"] == body["id"]


def test_duplicate_upload_is_blocked_then_replaced(admin):
    raw = SAMPLE.read_bytes()
    first = upload(admin, raw, SAMPLE.name).get_json()
    dup = upload(admin, raw, SAMPLE.name)
    assert dup.status_code == 409 and dup.get_json()["duplicate_of"]["id"] == first["id"]
    rep = upload(admin, raw, SAMPLE.name, replace="true")
    assert rep.status_code == 201
    ov = admin.get("/api/dashboard/overview").get_json()
    assert ov["kpis"]["rows"] == 1800  # não duplicou
    assert len(admin.get("/api/imports").get_json()["imports"]) == 1


def test_failed_import_is_recorded_with_reason(admin):
    r = upload(admin, b"data,canal\n2024-01-01,Google\n", "ruim.csv")
    assert r.status_code == 422
    body = r.get_json()
    assert body["status"] == "failed" and body["report"]["missing_required"] == ["ad_spend"]
    assert admin.get("/api/imports").get_json()["imports"][0]["status"] == "failed"


def test_unknown_platform_asks_for_mapping_and_saves_nothing(admin):
    raw = b"date,platform,ad_spend\n2024-01-01,Google,10\n2024-01-02,Orkut Ads,10\n2024-01-03,Orkut Ads,5\n"
    r = upload(admin, raw)
    assert r.status_code == 422
    body = r.get_json()
    assert body["code"] == "platform_mapping_required"
    assert body["unknown"] == [{"value": "Orkut Ads", "rows": 2}]
    assert "Shopee Ads" in body["platforms"]
    assert admin.get("/api/imports").get_json()["imports"] == []          # nada gravado


def test_mapping_ignore_drops_rows(admin):
    raw = b"date,platform,ad_spend\n2024-01-01,Google,10\n2024-01-02,Orkut Ads,10\n"
    body = upload(admin, raw, platform_map=json.dumps({"Orkut Ads": {"action": "ignore"}})).get_json()
    assert body["status"] == "partial" and body["rows_dropped"] == 1
    assert body["report"]["drop_reasons"][0]["reason"] == "plataforma ignorada na importação"


def test_mapping_new_platform_is_remembered(admin):
    raw = b"date,platform,ad_spend,revenue\n2024-01-01,Orkut Ads,10,30\n"
    m = {"Orkut Ads": {"action": "new", "name": "Orkut Ads", "category": "search_social"}}
    assert upload(admin, raw, platform_map=json.dumps(m)).status_code == 201
    cat = admin.get("/api/platforms").get_json()
    assert any(p["name"] == "Orkut Ads" and not p["builtin"] for p in cat["platforms"])
    assert "Orkut Ads" in cat["colors"]
    raw2 = b"date,platform,ad_spend\n2024-02-01,orkut ads,7\n"                   # próxima vez já reconhece
    assert upload(admin, raw2, "outro.csv").status_code == 201


def test_mapping_alias_to_builtin(admin):
    raw = b"date,platform,ad_spend\n2024-01-01,Face Insta,10\n"
    m = {"Face Insta": {"action": "alias", "target": "Meta Ads"}}
    assert upload(admin, raw, platform_map=json.dumps(m)).status_code == 201
    assert admin.get("/api/filters/options").get_json()["platform"] == ["Meta Ads"]
    bad = {"X": {"action": "alias", "target": "Plataforma Inventada"}}
    assert upload(admin, b"date,platform,ad_spend\n2024-01-01,X,1\n", "b.csv", platform_map=json.dumps(bad)).status_code == 400


def daily(days, spend=100, campaign="A", platform="Google Ads"):
    rows = "".join(f"{d},{platform},{campaign},{spend},{spend * 3}\n" for d in days)
    return ("date,platform,campaign,ad_spend,revenue\n" + rows).encode()


def test_overlapping_period_asks_before_adding_twice(admin):
    jan = [f"2025-01-{d:02d}" for d in range(1, 32)]
    feb = [f"2025-02-{d:02d}" for d in range(1, 29)]
    spend = lambda: admin.get("/api/dashboard/overview").get_json()["kpis"]["ad_spend"]
    first = upload(admin, daily(["2024-12-31"] + jan), "jan.csv").get_json()
    r = upload(admin, daily(jan + feb, spend=110), "jan_fev.csv")
    body = r.get_json()
    assert r.status_code == 409 and body["code"] == "period_overlap"
    assert (body["rows"], body["ad_spend"], body["currency"]) == (31, 3100, "BRL") and body["can_replace"] is True
    assert (body["period_start"], body["period_end"]) == ("2025-01-01", "2025-01-31")
    assert body["files"] == [{"id": first["id"], "filename": "jan.csv"}]
    assert len(admin.get("/api/imports").get_json()["imports"]) == 1 and spend() == 3200        # nada gravado
    # substituir troca só o trecho repetido: 31/12 continua valendo
    assert upload(admin, daily(jan + feb, spend=110), "jan_fev.csv", overlap="replace").status_code == 201
    assert spend() == 100 + 59 * 110
    old = admin.get(f"/api/imports/{first['id']}").get_json()
    assert old["rows_imported"] == 1 and old["period_end"] == "2024-12-31"
    assert any("substituídas" in w for w in old["report"]["warnings"])
    # quem quiser somar ainda pode
    assert upload(admin, daily(jan, spend=1), "extra.csv", overlap="keep").status_code == 201
    assert spend() == 100 + 59 * 110 + 31


def test_replacing_everything_removes_the_old_import_and_its_file(admin, tmp_path):
    files = lambda: sorted(p.name.split("_", 1)[1] for p in (tmp_path / "uploads").rglob("*.csv"))
    upload(admin, daily(["2025-01-01", "2025-01-02"]), "a.csv")
    second = daily(["2025-01-01"], spend=70)
    assert upload(admin, second, "b.csv", overlap="replace").status_code == 201
    assert files() == ["a.csv", "b.csv"]                                  # a.csv ainda tem o dia 2
    assert upload(admin, daily(["2025-01-02"], spend=70), "c.csv", overlap="replace").status_code == 201
    assert [i["filename"] for i in admin.get("/api/imports").get_json()["imports"]] == ["c.csv", "b.csv"]
    assert files() == ["b.csv", "c.csv"]
    assert upload(admin, second, "b2.csv", replace="true").status_code == 201     # o mesmo arquivo de novo
    assert files() == ["b2.csv", "c.csv"]


def test_failed_replace_keeps_the_old_file(admin, tmp_path, monkeypatch):
    from database.repositories import CampaignRepository
    upload(admin, daily(["2025-01-01"]), "a.csv")
    monkeypatch.setattr(CampaignRepository, "bulk_insert", staticmethod(lambda *a: 1 / 0))
    assert upload(admin, daily(["2025-01-01"], spend=70), "b.csv", overlap="replace").status_code == 500
    assert [p.name.split("_", 1)[1] for p in (tmp_path / "uploads").rglob("*.csv")] == ["a.csv"]


def test_same_period_of_other_campaign_or_platform_is_not_overlap(admin):
    days = ["2025-01-01", "2025-01-02"]
    for name, kw in (("a.csv", {}), ("b.csv", {"campaign": "B"}), ("c.csv", {"platform": "Meta Ads"})):
        assert upload(admin, daily(days, **kw), name).status_code == 201
    br, pt = (f"date,platform,campaign,country,ad_spend\n2025-03-01,Google,A,{c},10\n".encode() for c in ("Brasil", "Portugal"))
    assert upload(admin, br, "br.csv").status_code == upload(admin, pt, "pt.csv").status_code == 201


def test_overlap_by_product_compares_each_product_with_itself(admin):
    def products(names, campaign="", spend=10):
        rows = "".join(f"2025-03-01,Google,{campaign},{n},{spend + i}\n" for i, n in enumerate(names))
        return ("date,platform,campaign,product,ad_spend\n" + rows).encode()
    assert upload(admin, products("ABC"), "a.csv").status_code == 201
    assert upload(admin, products("DE"), "b.csv").status_code == 201                       # outros produtos: não repete
    assert upload(admin, products("CDF", spend=20), "c.csv").get_json()["rows"] == 2       # só C e D
    # com nome de campanha, o produto que só um dos arquivos informa não separa
    assert upload(admin, products("XY", "Verão"), "d.csv").status_code == 201
    no_product = "date,platform,campaign,ad_spend\n2025-03-01,Google,Verão,20\n".encode()
    assert upload(admin, no_product, "e.csv").get_json()["rows"] == 2


@pytest.mark.parametrize("campaign", [None, "Verão"])
def test_overlap_check_does_not_multiply_products_of_the_day(monkeypatch, campaign):
    """Cruzar só por dia e campanha dava 300 x 300 pares por dia e derrubava o servidor de 512 MB."""
    import tracemalloc

    from services import import_service
    days, products = pd.date_range("2025-01-01", periods=10), [f"SKU {n}" for n in range(300)]
    frame = pd.DataFrame([(d, "Google Ads", campaign, p) for d in days for p in products],
                         columns=["date", "platform", "campaign_name", "product"])
    frame[["campaign_type", "industry", "country"]] = "Não informado"
    stored = frame.assign(date=frame["date"].dt.date, id=range(len(frame)), dataset_id=1)
    monkeypatch.setattr(import_service.CampaignRepository, "stored_rows", staticmethod(lambda *a: stored))
    tracemalloc.start()
    found = import_service._overlap(1, frame, None)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(found) == 3000 and peak < 10 * 1024 * 1024, f"{peak / 1024 / 1024:.0f} MB"


META_EXPORT = (b"Campaign name,Reporting starts,Reporting ends,Amount spent (USD),Impressions,Clicks (all),Results\n"
               b"Prospecting,2025-03-01,2025-03-01,120.50,10000,200,5\nProspecting,2025-03-02,2025-03-02,99.10,9000,180,4\n")


def test_file_without_platform_column_asks_which_one(admin):
    r = upload(admin, META_EXPORT)
    body = r.get_json()
    assert r.status_code == 422 and body["code"] == "file_platform_required" and body["rows"] == 2
    assert "qual plataforma" in body["error"] and "Meta Ads" in body["platforms"]
    assert admin.get("/api/imports").get_json()["imports"] == []          # nada gravado
    r = upload(admin, META_EXPORT, platform="Meta Ads")
    body = r.get_json()
    assert r.status_code == 201 and body["rows_imported"] == 2 and body["currency"] == "USD"
    assert body["report"]["platforms"] == {"Meta Ads": 2} and body["report"]["highlights"]   # sem receita: avisa


@pytest.mark.parametrize("column,values", [("Network (with search partners)", ("Google search", "Search partners")),
                                           ("Rede (com parceiros de pesquisa)", ("Pesquisa Google", "Parceiros de pesquisa"))])
def test_google_network_column_is_not_the_platform(admin, column, values):
    raw = (f"Day,Campaign,{column},Cost,Conversions\n" + "".join(
        f"2025-03-0{d},Marca,{v},{d}0.5,{d}\n" for d, v in enumerate(values, 1))).encode()
    body = upload(admin, raw).get_json()
    assert body["code"] == "file_platform_required" and body["rows"] == 2                 # e não "Search partners"?
    report = upload(admin, raw, platform="Google Ads").get_json()["report"]
    assert report["platforms"] == {"Google Ads": 2} and report["columns_ignored"] == [column]
    assert any(f'"{column}"' in w and "não foi usada" in w for w in report["warnings"])


def test_file_platform_can_be_a_new_one(admin):
    body = upload(admin, META_EXPORT, platform="Orkut Ads").get_json()
    assert body["code"] == "platform_mapping_required" and body["unknown"] == [{"value": "Orkut Ads", "rows": 2}]
    m = {"Orkut Ads": {"action": "new", "name": "Orkut Ads", "category": "other"}}
    assert upload(admin, META_EXPORT, platform="Orkut Ads", platform_map=json.dumps(m)).status_code == 201


@pytest.mark.parametrize("name", ["x.exe", "x.pdf", "semextensao"])
def test_unsupported_extension_rejected(admin, name):
    assert upload(admin, b"abc", name).status_code == 400


def test_invalid_currency_rejected(admin):
    assert upload(admin, b"date,platform,ad_spend\n2024-01-01,Google,1\n", currency="XYZ").status_code == 400


def test_upload_requires_csrf(admin):
    r = admin.post("/api/imports", data={"file": (io.BytesIO(b"a"), "a.csv")},
                   content_type="multipart/form-data")
    assert r.status_code == 400


def test_member_can_import_but_only_delete_own_datasets(client):
    from tests.conftest import json_req, logout, share_with
    share_with(client, "ana@orga.com", "vera@orga.com", role="member")
    ana_ds = upload(client, SAMPLE.read_bytes(), SAMPLE.name).get_json()["id"]   # Ana (owner) importa
    logout(client)
    login(client, email="vera@orga.com")
    ws = [w for w in client.get("/api/workspaces").get_json()["workspaces"] if w["kind"] == "shared"][0]
    json_req(client, "POST", f"/api/workspaces/{ws['id']}/switch")
    listing = client.get("/api/imports").get_json()["imports"]
    assert [d["id"] for d in listing] == [ana_ds] and listing[0]["can_delete"] is False
    assert client.delete(f"/api/imports/{ana_ds}", headers={"X-CSRFToken": api_token(client)}).status_code == 403
    # substituir também exige permissão de excluir
    r = upload(client, SAMPLE.read_bytes(), SAMPLE.name, replace="true")
    assert r.status_code == 403
    line = SAMPLE.read_bytes().splitlines()
    same_day = b"\n".join(line[:2]) + b"\n"                                    # nem trocando só um trecho
    asked = upload(client, same_day, "trecho.csv").get_json()
    assert asked["code"] == "period_overlap" and asked["can_replace"] is False
    assert upload(client, same_day, "trecho.csv", overlap="replace").status_code == 403
    vera_ds = upload(client, b"date,platform,ad_spend\n2024-01-01,Google,10\n", "vera.csv").get_json()["id"]
    assert client.delete(f"/api/imports/{vera_ds}", headers={"X-CSRFToken": api_token(client)}).status_code == 200


def test_upload_size_limit(tmp_path):
    app = create_app("testing", {"UPLOAD_FOLDER": str(tmp_path), "MAX_CONTENT_LENGTH": 1024})
    with app.app_context():
        from services.auth_service import create_user
        create_user("a@a.com", "A", "senha-segura-123")
    c = app.test_client()
    login(c, email="a@a.com")
    r = upload(c, b"x" * 5000)
    assert r.status_code == 413 and "limite" in r.get_json()["error"]


def test_delete_removes_records_and_file(admin, tmp_path):
    body = upload(admin, SAMPLE.read_bytes(), SAMPLE.name).get_json()
    r = admin.delete(f"/api/imports/{body['id']}", headers={"X-CSRFToken": api_token(admin)})
    assert r.status_code == 200
    assert admin.get("/api/dashboard/overview").get_json()["empty"] is True
    assert not list((tmp_path / "uploads").rglob("*.csv"))


# --------------------------------------------------------------------------- #
# Multi-tenancy
# --------------------------------------------------------------------------- #

def test_tenant_isolation(client):
    login(client)  # workspace pessoal da Ana
    a_id = upload(client, SAMPLE.read_bytes(), SAMPLE.name).get_json()["id"]
    logout(client)

    login(client, email="bruno@orgb.com")  # workspace pessoal do Bruno
    token = api_token(client)
    assert client.get("/api/imports").get_json()["imports"] == []
    assert client.get(f"/api/imports/{a_id}").status_code == 404
    assert client.delete(f"/api/imports/{a_id}", headers={"X-CSRFToken": token}).status_code == 404
    ov = client.get("/api/dashboard/overview").get_json()
    assert ov["empty"] is True and ov["meta"]["has_any_data"] is False
    assert client.get("/api/filters/options").get_json()["platform"] == []
    # Bruno pode importar o mesmo arquivo: o bloqueio de duplicata é por workspace.
    assert upload(client, SAMPLE.read_bytes(), SAMPLE.name, token=token).status_code == 201
    logout(client)

    login(client)  # Ana continua com os seus dados intactos
    assert client.get("/api/dashboard/overview").get_json()["kpis"]["rows"] == 1800


# --------------------------------------------------------------------------- #
# Dashboard: números conferidos contra cálculo independente
# --------------------------------------------------------------------------- #

@pytest.fixture()
def loaded(admin):
    assert upload(admin, SAMPLE.read_bytes(), SAMPLE.name).status_code == 201
    return admin


def _src():
    return pd.read_csv(SAMPLE, parse_dates=["date"])


def test_overview_kpis_match_independent_calculation(loaded):
    ov = loaded.get("/api/dashboard/overview").get_json()
    src = _src()
    k = ov["kpis"]
    assert k["ad_spend"] == pytest.approx(src.ad_spend.sum())
    assert k["revenue"] == pytest.approx(src.revenue.sum())
    assert k["roas"] == pytest.approx(src.revenue.sum() / src.ad_spend.sum())
    assert k["cpa"] == pytest.approx(src.ad_spend.sum() / src.conversions.sum())
    assert k["ctr"] == pytest.approx(src.clicks.sum() / src.impressions.sum() * 100)
    assert ov["meta"]["currency_assumed"] is True and ov["meta"]["is_demo"] is False
    assert ov["meta"]["period"] == {"start": "2024-01-01", "end": "2024-12-30"}


def test_monthly_and_platform_add_up_to_totals(loaded):
    ov = loaded.get("/api/dashboard/overview").get_json()
    assert len(ov["monthly"]) == 12
    assert sum(m["revenue"] for m in ov["monthly"]) == pytest.approx(ov["kpis"]["revenue"])
    assert sum(p["ad_spend"] for p in ov["by_platform"]) == pytest.approx(ov["kpis"]["ad_spend"])
    assert sum(p["spend_share"] for p in ov["by_platform"]) == pytest.approx(100)
    src = _src()
    tiktok = src[src.platform == "TikTok Ads"]
    row = next(p for p in ov["by_platform"] if p["platform"] == "TikTok Ads")
    assert row["roas"] == pytest.approx(tiktok.revenue.sum() / tiktok.ad_spend.sum())


def test_filters_change_every_number(loaded):
    src = _src()
    q = "?platform=Meta Ads&country=Brazil&country=UK&start=2024-03-01&end=2024-06-30"
    ov = loaded.get("/api/dashboard/overview" + q).get_json()
    sub = src[(src.platform == "Meta Ads") & src.country.isin(["UK"])
              & (src.date >= "2024-03-01") & (src.date <= "2024-06-30")]
    assert ov["kpis"]["rows"] == len(sub)
    assert ov["kpis"]["revenue"] == pytest.approx(sub.revenue.sum())
    assert [p["platform"] for p in ov["by_platform"]] == ["Meta Ads"]
    assert [m["month"] for m in ov["monthly"]] == ["2024-03", "2024-04", "2024-05", "2024-06"]
    # período explícito -> comparação com os 92 dias anteriores
    q = "?platform=Meta Ads&country=Brazil&country=UK&start=2024-07-01&end=2024-09-30"
    prev = src[(src.platform == "Meta Ads") & src.country.isin(["UK"])
               & (src.date >= "2024-03-31") & (src.date <= "2024-06-30")]
    cmp_ = loaded.get("/api/dashboard/overview" + q).get_json()["comparison"]
    assert cmp_["period"] == {"start": "2024-03-31", "end": "2024-06-30"}
    assert cmp_["values"]["revenue"] == pytest.approx(prev.revenue.sum())


def test_filter_with_no_match_is_empty_not_error(loaded):
    ov = loaded.get("/api/dashboard/overview?country=Atlantis").get_json()
    assert ov["empty"] is True and ov["meta"]["has_any_data"] is True


@pytest.mark.parametrize("q", ["?start=2024-13-01", "?start=2024-06-01&end=2024-01-01", "?platform=" + "x" * 200])
def test_bad_filters_return_400(loaded, q):
    r = loaded.get("/api/dashboard/overview" + q)
    assert r.status_code == 400 and r.get_json()["error"]


def test_filter_options(loaded):
    opt = loaded.get("/api/filters/options").get_json()
    assert opt["platform"] == ["Google Ads", "Meta Ads", "TikTok Ads"]
    assert len(opt["country"]) == 7 and opt["min_date"] == "2024-01-01"


def test_missing_revenue_does_not_dilute_roas(admin):
    raw = (b"date,platform,ad_spend,revenue\n2024-01-01,Google,100,300\n"
           b"2024-01-02,Google,100,\n")
    upload(admin, raw)
    ov = admin.get("/api/dashboard/overview").get_json()
    assert ov["kpis"]["ad_spend"] == 200
    assert ov["kpis"]["roas"] == pytest.approx(3.0)     # só a linha com receita entra no ROAS
    assert ov["kpis"]["conversions"] is None              # coluna ausente -> sem valor, não 0
    assert any("receita" in n for n in ov["meta"]["notes"])


def test_demo_data_is_flagged(admin):
    r = admin.post("/api/imports/demo", headers={"X-CSRFToken": api_token(admin)})
    assert r.status_code == 201 and r.get_json()["is_demo"] is True
    assert admin.get("/api/dashboard/overview").get_json()["meta"]["is_demo"] is True
    assert admin.post("/api/imports/demo", headers={"X-CSRFToken": api_token(admin)}).status_code == 409


def test_mixed_currencies_never_summed(admin):
    upload(admin, SAMPLE.read_bytes(), SAMPLE.name, currency="USD")  # gasto grande
    upload(admin, b"date,platform,ad_spend,revenue\n2024-05-01,Google,10,50\n", "brl.csv", currency="BRL")
    ov = admin.get("/api/dashboard/overview").get_json()
    # Sem cotação, só a moeda principal do workspace (BRL) entra; o USD fica fora, com aviso
    assert ov["meta"]["currency"] == "BRL" and ov["kpis"]["rows"] == 1
    assert any("USD ficaram fora" in n for n in ov["meta"]["notes"])


def test_api_requires_login(client):
    for url in ("/api/imports", "/api/dashboard/overview", "/api/filters/options"):
        assert client.get(url).status_code == 401


def test_filter_value_with_comma_in_the_name(client):
    """B-25: a vírgula faz parte do nome do tipo de campanha."""
    login(client)
    csv = ('Data,Plataforma,Campanha,Tipo de campanha,Investimento,Receita\n'
           '2026-01-01,Google Ads,A,"Busca, marca",100,300\n2026-01-01,Google Ads,B,Display,40,90\n').encode()
    upload(client, csv, "virgula.csv")
    assert "Busca, marca" in client.get("/api/filters/options").get_json()["campaign_type"]
    ov = client.get("/api/dashboard/overview", query_string={"campaign_type": "Busca, marca"}).get_json()
    assert ov["kpis"]["ad_spend"] == 100


def test_same_file_twice_at_once_enters_only_once(tmp_path, monkeypatch):
    """B-05: dois envios juntos passavam os dois pela checagem de repetido e dobravam os totais."""
    import threading
    import time
    from services import import_service
    from services.auth_service import create_user
    from tests.conftest import PASSWORD
    app = create_app("testing", {"UPLOAD_FOLDER": str(tmp_path / "up"), "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'b05.db'}"})
    with app.app_context():
        create_user("ana@orga.com", "Ana", PASSWORD)
    read = import_service.process_file
    monkeypatch.setattr(import_service, "process_file", lambda *a, **k: (time.sleep(0.3), read(*a, **k))[1])
    clients = [app.test_client(), app.test_client()]
    for c in clients:
        login(c)
    tokens = [api_token(c) for c in clients]
    raw = b"data;plataforma;campanha;investimento;receita\n2026-01-01;Google;A;100;300\n"
    codes = []
    threads = [threading.Thread(target=lambda c=c, t=t: codes.append(upload(c, raw, token=t).status_code)) for c, t in zip(clients, tokens)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [201, 409]
    assert clients[0].get("/api/dashboard/overview").get_json()["kpis"]["ad_spend"] == 100

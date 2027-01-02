"""Melhorias feitas a partir da análise da proposta: detector, calendário, base de demonstração e modo núcleo."""
from pathlib import Path

import numpy as np
import pandas as pd

from app import create_app
from machine_learning import anomaly_detection
from services.data_processing import process_file
from tests.conftest import login

DEMO = Path(__file__).resolve().parent.parent / "sample_data" / "demo_loja_brasil_2025.csv"


def _weekly_campaign(conversions_in_broken_week: int) -> pd.DataFrame:
    """20 semanas de uma campanha estável (35 conversões/semana); na semana 16 o rastreamento quebra."""
    days = pd.date_range("2025-01-06", periods=20 * 7, freq="D")   # começa numa segunda-feira
    rng = np.random.default_rng(1)
    rows = []
    for i, d in enumerate(days):
        broken = 15 * 7 <= i < 16 * 7
        conv = (conversions_in_broken_week // 7) if broken else 5
        rows.append({"date": d, "platform": "Meta Ads", "ad_spend": 100 * rng.uniform(0.95, 1.05),
                     "revenue": conv * 200.0, "clicks": 300, "impressions": 20000, "conversions": conv})
    return pd.DataFrame(rows)


def test_conversion_collapse_is_evaluated_and_detected():
    # Antes: 7 conversões na semana ficavam abaixo do mínimo (20) e a semana nem era avaliada.
    res = anomaly_detection.detect(_weekly_campaign(7), by=None)
    hits = [a for a in res["alerts"] if a["metric"] in ("cpa", "roas") and a["is_negative"]]
    assert hits, "a queda de conversões por rastreamento quebrado deveria gerar alerta de CPA/ROAS"
    assert all(a["period"]["start"] == "2025-04-21" for a in hits)


def test_low_volume_history_is_still_skipped():
    # Campanha que sempre teve pouco volume continua fora da avaliação de razões (evita falso alarme).
    df = _weekly_campaign(7)
    df["conversions"] = (df["conversions"] > 0).astype(int)
    res = anomaly_detection.detect(df, by=None)
    assert not [a for a in res["alerts"] if a["metric"] in ("cpa", "roas")]


def test_retail_calendar_marks_black_friday():
    ts = pd.Timestamp
    assert anomaly_detection.calendar_event(ts("2025-11-24"), ts("2025-11-30")) == "Black Friday"
    assert anomaly_detection.calendar_event(ts("2025-05-05"), ts("2025-05-11")) == "Dia das Mães"
    assert anomaly_detection.calendar_event(ts("2025-03-03"), ts("2025-03-09")) is None


def test_demo_dataset_imports_whole_in_brl():
    df, report = process_file(DEMO.read_bytes(), DEMO.name)
    assert len(df) == 4380 and report.rows_dropped == 0
    assert report.currency == "BRL" and not report.currency_assumed
    assert set(df["platform"]) == {"Google Ads", "Meta Ads", "TikTok Ads", "Mercado Ads", "Shopee Ads", "Magalu Ads"}
    assert df["cogs"].notna().all() and df["new_customers"].notna().all()


def test_demo_dataset_planted_pixel_break_is_found():
    df, _ = process_file(DEMO.read_bytes(), DEMO.name)
    res = anomaly_detection.detect(df, by="campaign_name")
    assert any(a["scope"] == "Prospecção - Cozinha" and a["metric"] == "cpa" and a["is_negative"]
               and a["period"]["start"] == "2025-08-11" for a in res["alerts"])


def test_core_mode_hides_secondary_menu_items(tmp_path):
    for core, visible in ((False, True), (True, False)):
        app = create_app("testing", {"UPLOAD_FOLDER": str(tmp_path / "u"), "CORE_MODE": core})
        with app.app_context():
            from services.auth_service import create_user
            create_user("ana@orga.com", "Ana", "senha-segura-123", "Empresa A", verified=True)
        client = app.test_client()
        login(client)
        html = client.get("/dashboard").get_data(as_text=True)
        assert ('title="Previsões"' in html) is visible
        assert ('title="Comparativo"' in html) is visible
        assert 'title="Alertas"' in html and 'title="Rentabilidade"' in html
        from database.connection import get_engine
        with app.app_context():
            get_engine().dispose()


def test_single_platform_filter_drills_anomalies_down_to_campaigns(client):
    from tests.conftest import api_token
    login(client)
    assert client.post("/api/imports/demo", headers={"X-CSRFToken": api_token(client)}).status_code == 201
    wide = client.get("/api/ml/anomalies").get_json()
    assert wide["scope_by"] == "platform"
    meta = client.get("/api/ml/anomalies?platform=Meta%20Ads").get_json()
    assert meta["scope_by"] == "campaign"
    assert any(a["scope"] == "Prospecção - Cozinha (Meta Ads)" and a["metric"] == "cpa"
               and a["period"]["start"] == "2025-08-11" for a in meta["alerts"])


def test_alert_titles_read_naturally_and_flag_seasonality(client):
    from tests.conftest import api_token
    login(client)
    client.post("/api/imports/demo", headers={"X-CSRFToken": api_token(client)})
    client.post("/api/alerts/refresh", headers={"X-CSRFToken": api_token(client)})
    alerts = client.get("/api/alerts?per_page=100").get_json()["alerts"]
    assert alerts and not [a for a in alerts if " em a " in a["title"]]
    # dezembro comparado com a janela da Black Friday: a queda vem com o aviso de sazonalidade
    drop = [a for a in alerts if a["title"] == "Queda de receita na conta"]
    assert drop and "Black Friday" in drop[0]["evidence"]


def test_seed_demo_creates_account_with_data_once(app, monkeypatch):
    monkeypatch.setenv("DEMO_EMAIL", "demo@adhub.app")
    monkeypatch.setenv("DEMO_PASSWORD", "demonstracao-123")
    runner = app.test_cli_runner()
    first = runner.invoke(args=["seed-demo"])
    assert first.exit_code == 0 and "4380 linhas" in first.output
    second = runner.invoke(args=["seed-demo"])
    assert "já existe" in second.output
    client = app.test_client()
    assert login(client, email="demo@adhub.app", password="demonstracao-123").status_code == 302
    assert client.get("/api/dashboard/overview").get_json()["meta"]["is_demo"] is True


def test_seed_demo_without_credentials_does_nothing(app, monkeypatch):
    monkeypatch.delenv("DEMO_EMAIL", raising=False)
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    assert "nada a fazer" in app.test_cli_runner().invoke(args=["seed-demo"]).output


def test_seed_demo_with_short_password_warns_without_failing(app, monkeypatch):
    # Uma senha fora das regras não pode impedir o servidor de subir no Render.
    monkeypatch.setenv("DEMO_EMAIL", "demo-curta@adhub.app")
    monkeypatch.setenv("DEMO_PASSWORD", "curta")
    result = app.test_cli_runner().invoke(args=["seed-demo"])
    assert result.exit_code == 0
    assert "não criada" in result.output


def test_seed_demo_warms_alerts_and_model_cache(app, monkeypatch):
    # O primeiro visitante no plano gratuito não deve esperar o cálculo de alertas e modelos.
    monkeypatch.setenv("DEMO_EMAIL", "demo-cache@adhub.app")
    monkeypatch.setenv("DEMO_PASSWORD", "senha-de-teste-123")
    out = app.test_cli_runner().invoke(args=["seed-demo"]).output
    for step in ("alertas", "previsão", "classificação", "anomalias", "recomendações", "agente", "filtro Meta Ads"):
        assert f"Cache pronto: {step}" in out, out


def test_agent_and_platform_filter_reuse_the_warm_cache(app, monkeypatch):
    # Roteiro da defesa: filtrar Meta Ads e perguntar ao agente com o filtro ligado, sem rodar os modelos de novo.
    from ai import context as agent_context
    from database.models import User, Workspace
    from database.connection import get_session
    from services import ml_service, variance
    from services.filters import FilterSpec
    monkeypatch.setenv("DEMO_EMAIL", "demo-rapida@adhub.app")
    monkeypatch.setenv("DEMO_PASSWORD", "senha-de-teste-123")
    app.test_cli_runner().invoke(args=["seed-demo"])
    with app.app_context():
        s = get_session()
        user = s.query(User).filter_by(email="demo-rapida@adhub.app").one()
        ws = s.query(Workspace).filter_by(owner_id=user.id, kind="personal").one().id

        def recalculou(*args, **kwargs):
            raise AssertionError("modelo recalculado em vez de vir do cache")
        monkeypatch.setattr(ml_service, "load_context", recalculou)
        monkeypatch.setattr(variance, "monthly_drivers", recalculou)
        for spec in (FilterSpec(), FilterSpec(platform=("Meta Ads",))):
            built = agent_context.build(ws, spec)["context"]
            assert len(built["variacao_mensal_do_roas"]["meses"]) == 11
            assert built["previsao_diaria_30_dias"].get("status") != "indisponivel"


def test_reimporting_a_corrected_file_does_not_return_old_results(app):
    # O SQLite reaproveita o id da base apagada: com o mesmo número de linhas, o cache devolvia os números antigos.
    from database.connection import get_session
    from database.models import User, Workspace
    from services import ml_service
    from services.filters import FilterSpec
    from services.import_service import delete_import, import_file

    def planilha(receita_fev):
        linhas = ["data;plataforma;campanha;tipo;investimento;receita;cliques;impressoes;conversoes"]
        for mes, receita in (("01", 500), ("02", receita_fev)):
            for dia in range(1, 29):
                for plataforma in ("Meta Ads", "Google Ads"):
                    linhas.append(f"{dia:02d}/{mes}/2025;{plataforma};C1;Busca;100;{receita};50;1000;5")
        return "\n".join(linhas).encode()

    with app.app_context():
        s = get_session()
        user = s.query(User).filter_by(email="ana@orga.com").one()
        ws = s.query(Workspace).filter_by(owner_id=user.id, kind="personal").one().id
        roas = []
        for receita in (500, 900):
            ds = import_file(workspace_id=ws, user_id=user.id, raw=planilha(receita), filename="loja.csv",
                             storage=app.extensions["adhub_storage"])
            roas.append(ml_service.roas_drivers(ws, FilterSpec())["months"][0]["roas_cur"])
            delete_import(workspace_id=ws, user_id=user.id, dataset_id=ds.id, storage=app.extensions["adhub_storage"])
        assert roas == [5.0, 9.0]


def test_render_start_uses_the_database_prepared_at_build(tmp_path):
    # No plano gratuito, recalcular a demonstração a cada subida deixava o app minutos fora do ar.
    import os
    import subprocess
    from pathlib import Path
    script = Path(__file__).resolve().parent.parent / "scripts" / "render_start.sh"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "flask").write_text("#!/bin/sh\necho RECALCULOU\n")
    (bin_dir / "flask").chmod(0o755)
    (tmp_path / "startup.sh").write_text("echo SERVIDOR\n")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "DEMO_DB": str(tmp_path / "app.db")}

    def start():
        return subprocess.run(["sh", str(script)], cwd=tmp_path, env=env, capture_output=True, text=True).stdout.split()

    assert start() == ["RECALCULOU", "SERVIDOR"]          # sem a base do build: cria na hora
    demo = tmp_path / "instance" / "demo"
    demo.mkdir(parents=True)
    (demo / "adhub.db").write_bytes(b"pronta")
    assert start() == ["SERVIDOR"]
    assert (tmp_path / "app.db").read_bytes() == b"pronta"

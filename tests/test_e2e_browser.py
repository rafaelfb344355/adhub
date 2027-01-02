"""Teste de fumaça no navegador: abre cada tela e falha se houver erro de JavaScript.

Pega o que os testes de API não pegam (ex.: um módulo JS quebrado que deixa a
tela em branco). É pulado automaticamente se Playwright/Chrome não estiverem
instalados: `pip install playwright && playwright install chromium`.
"""
import os
import shutil
import threading
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from werkzeug.serving import make_server  # noqa: E402

from app import create_app  # noqa: E402
from services.auth_service import create_user  # noqa: E402

CHROME = os.getenv("ADHUB_E2E_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
SAMPLE = Path("sample_data/global_ads_performance_dataset.csv")
PASSWORD = "senha-segura-123"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    # Arquivo SQLite (não em memória): o navegador faz requisições em paralelo.
    base = tmp_path_factory.mktemp("e2e")
    app = create_app("testing", {"UPLOAD_FOLDER": str(base / "up"),
                                 "SQLALCHEMY_DATABASE_URI": f"sqlite:///{base / 'e2e.db'}"})
    with app.app_context():
        user = create_user("e2e@adhub.test", "E2E", PASSWORD)
        from database.repositories import WorkspaceRepository
        from services.import_service import import_file
        import_file(workspace_id=WorkspaceRepository.personal_of(user.id).id, user_id=user.id, raw=SAMPLE.read_bytes(),
                    filename=SAMPLE.name, storage=app.extensions["adhub_storage"])
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture(scope="module")
def page(server):
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"]) if CHROME else p.chromium.launch()
        except Exception as exc:  # navegador indisponível no ambiente
            pytest.skip(f"Chromium indisponível: {exc}")
        pg = browser.new_page(viewport={"width": 1280, "height": 900})
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(f"{e} | {(e.stack or '').splitlines()[1:3]} | {pg.url}"))
        pg.goto(server + "/login")
        pg.fill("#email", "e2e@adhub.test")
        pg.fill("#password", PASSWORD)
        pg.click("button[type=submit]")
        pg.wait_for_url("**/dashboard")
        yield pg
        browser.close()


@pytest.mark.parametrize("path,ready", [
    ("/dashboard", ".ai-card .ai-title"),          # recomendação vinda dos modelos
    ("/detalhamento?g=country", "th:has-text('Por quê')"),   # a aba Classificação abre primeiro
    ("/comparativo", ".metric-card"),
    ("/importacao", ".dropzone"),
    ("/configuracoes", "form[action$='/configuracoes/senha']"),
])
def test_page_renders_without_js_errors(page, server, path, ready):
    page.errors.clear()
    page.goto(server + path)
    page.wait_for_selector(ready, timeout=20000)
    assert not page.locator(".alert-error").count()
    assert page.errors == []


def test_filters_follow_navigation(page, server):
    page.goto(server + "/dashboard")
    page.wait_for_selector(".kpi-value")
    page.select_option("#f-platform", "Meta Ads")
    # (a CSP do app bloqueia avaliação de string; por isso esperas por seletor/texto)
    page.wait_for_selector(".scope-line:has-text('630 registros')")
    page.click("text=Detalhamento")
    page.wait_for_selector(".rank-list")
    assert page.input_value("#f-platform") == "Meta Ads" and "platform=Meta" in page.url
    page.click(".filter-btn")                       # "Limpar filtros" fica no painel de filtros
    page.click("text=Limpar filtros")
    page.wait_for_selector(".scope-line:has-text('1.800 registros')")
    assert "platform=" not in page.url


def test_agent_chat_answers_in_browser(page, server):
    page.goto(server + "/dashboard")
    page.wait_for_selector(".ai-title", timeout=20000)
    page.evaluate("sessionStorage.removeItem('adhub:agent')")
    page.click(".agent-fab")
    page.click("text=Qual plataforma apresenta o melhor retorno?")
    page.wait_for_selector(".msg-ai .md", timeout=20000)
    answer = page.locator(".msg-ai .md").last.inner_text()
    assert "TikTok Ads" in answer and "7,62x" in answer
    assert page.locator(".msg-ai .badge-success").count() >= 1          # números conferidos
    page.keyboard.press("Escape")
    assert page.locator(".agent-panel").is_hidden() and page.errors == []


def test_import_asks_platform_when_file_has_no_column(page, server):
    raw = b"Campaign name,Day,Amount spent (BRL),Impressions,Link clicks\nP,2024-06-01,10,100,5\nP,2024-06-02,20,200,9\n"
    page.errors.clear()
    page.goto(server + "/importacao")
    page.set_input_files("#file-input", {"name": "meta.csv", "mimeType": "text/csv", "buffer": raw})
    page.wait_for_selector("text=De qual plataforma é este arquivo?")
    go = page.locator(".mapping-card .btn-primary")
    assert go.is_disabled()
    page.select_option("#file-platform", "Meta Ads")
    go.click()
    page.wait_for_selector("text=Relatório de importação")
    assert "Meta Ads (2)" in page.inner_text("#report")
    assert "Importado sem receita." in page.inner_text("#report .alert-warning") and page.errors == []


def test_import_history_has_pages(page, server):
    page.errors.clear()
    page.goto(server + "/importacao")
    page.wait_for_selector(".dropzone")
    page.evaluate("""async () => {
        const token = document.querySelector('meta[name="csrf-token"]').content;
        for (let i = 0; i < 52; i++) {
            const fd = new FormData();
            fd.append("file", new File([`date,platform,campaign,ad_spend\\n2023-01-01,Google,H${i},1\\n`], `h${i}.csv`));
            await fetch("/api/imports", { method: "POST", body: fd, headers: { "X-CSRFToken": token } });
        }
    }""")
    page.reload()
    total = page.locator("h2:has-text('Histórico de importações') + .card-sub")
    total.wait_for()
    assert int(total.inner_text().split()[0]) >= 53
    assert page.locator("tr:has-text('h0.csv')").count() == 0
    page.click("text=Mais antigas")
    page.wait_for_selector("text=Página 2 de 2")
    assert page.locator("tr:has-text('h0.csv')").count() == 1 and page.errors == []

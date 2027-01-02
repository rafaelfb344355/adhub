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


def test_agent_names_the_ai_provider_and_says_what_it_receives(page, server):
    page.errors.clear()
    page.route("**/api/agent/status", lambda r: r.fulfill(json={"llm_enabled": True, "provider": "gemini", "suggestions": [],
                                                                 "label": "IA generativa · Google Gemini"}))
    try:
        page.goto(server + "/dashboard")
        page.evaluate("sessionStorage.removeItem('adhub:agent')")
        page.reload()
        page.click(".agent-fab")
        page.wait_for_selector(".agent-welcome >> text=O arquivo importado não vai")
        assert page.inner_text(".agent-status") == "IA generativa · Google Gemini" and page.errors == []
    finally:
        page.unroute("**/api/agent/status")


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


def test_invalid_platform_name_keeps_the_other_choices(page, server):
    raw = b"date,platform,campaign,ad_spend\n2024-06-01,Zeta Midia,A,10\n2024-06-01,Outra Rede,B,10\n"
    page.goto(server + "/importacao")
    page.set_input_files("#file-input", {"name": "novas.csv", "mimeType": "text/csv", "buffer": raw})
    page.wait_for_selector(".mapping-card .map-row")
    page.select_option("#map-act-1", "ignore")
    page.locator(".mapping-card .map-row").first.get_by_label("Nome da nova plataforma").fill("Z")
    page.click("text=Importar com estas escolhas")
    page.wait_for_selector("text=Informe o nome da plataforma")
    assert page.locator("#map-act-1").input_value() == "ignore" and page.locator(".mapping-card .btn-primary").is_enabled()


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


def test_focus_stays_on_the_control_after_the_screen_redraws(page, server):
    """V-24 e V-30: filtro, ordenação e aba recriam os controles; o foco fica e a mudança é anunciada."""
    focused = playwright.expect
    page.goto(server + "/dashboard")
    page.wait_for_selector(".scope-line")
    page.focus("#f-period")
    for _ in range(2):                                   # a segunda seta só funciona se o foco ficou
        page.keyboard.press("ArrowDown")
        focused(page.locator("#f-period")).to_be_focused()
    assert page.input_value("#f-period") == "90d"
    focused(page.locator("#status-line")).to_contain_text("Dados atualizados", timeout=20000)
    page.click("#f-more")
    page.focus("#more-filters .btn-link")
    page.keyboard.press("Enter")                         # "Limpar filtros" some: o foco vai para "Filtros"
    focused(page.locator("#f-more")).to_be_focused()
    page.goto(server + "/detalhamento")
    page.focus("th button:has-text('Receita')")
    page.keyboard.press("Enter")
    focused(page.locator("th button:has-text('Receita')")).to_be_focused()
    page.goto(server + "/alertas")
    page.focus(".tab:has-text('Histórico')")
    page.keyboard.press("Enter")
    page.wait_for_selector(".method-note")
    focused(page.locator(".tab:has-text('Histórico')")).to_be_focused()


def test_delete_confirmation_starts_on_cancel(page, server):
    """V-26: um Enter a mais não pode apagar; o foco circula na janela e volta ao botão ao sair."""
    page.goto(server + "/importacao")
    trash = page.locator("[aria-label^='Excluir ']").first
    trash.focus()
    page.keyboard.press("Enter")
    cancel, delete = page.locator("dialog button:has-text('Cancelar')"), page.locator("dialog button:has-text('Excluir')")
    playwright.expect(cancel).to_be_focused()
    page.keyboard.press("Tab")
    playwright.expect(delete).to_be_focused()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Enter")
    playwright.expect(page.locator("dialog")).to_have_count(0)
    playwright.expect(trash).to_be_focused()


def test_skip_link_jumps_over_the_menu(page, server):
    """V-31 e V-32: a primeira parada leva ao conteúdo, e a área de envio tem uma parada só."""
    page.goto(server + "/importacao")
    page.wait_for_selector(".dropzone")
    page.keyboard.press("Tab")
    playwright.expect(page.locator(".skip-link")).to_be_focused()
    page.keyboard.press("Enter")
    playwright.expect(page.locator("#conteudo")).to_be_focused()
    page.focus(".dropzone button")
    page.keyboard.press("Tab")
    playwright.expect(page.locator("#currency")).to_be_focused()


@pytest.mark.parametrize("path,call,ready", [
    ("/comparativo", "**/api/analytics/entities*", ".metric-card"), ("/financeiro", "**/api/finance/summary*", "#fin-group"),
    ("/alertas", "**/api/alerts?status*", ".method-note"), ("/metas", "**/api/goals", "form"), ("/importacao", "**/api/imports?page*", "td.strong"),
])
def test_failed_screen_offers_retry_and_recovers(page, server, path, call, ready):
    """V-67: com 502 (servidor acordando) a tela explica e o botão carrega de novo, sem recarregar a página."""
    page.route(call, lambda route: route.fulfill(status=502, content_type="text/html", body="<html></html>"))
    try:
        page.goto(server + path)
        playwright.expect(page.locator("main .alert-error")).to_contain_text("O servidor está iniciando")
    finally:
        page.unroute(call)
    page.click("main .alert-error button")
    page.wait_for_selector(f"#page {ready}", timeout=20000)
    assert not page.locator("main .alert-error").count()


def test_open_lists_close_when_focus_leaves_them(page, server):
    """V-82: o sino e o menu de workspaces não ficam abertos por cima da página ao sair com Tab."""
    page.goto(server + "/alertas")
    page.wait_for_selector(".method-note")
    for button, box in (("#notif-btn", "#notif-pop"), ("#ws-btn", "#ws-menu")):
        page.focus(button)
        page.keyboard.press("Enter")
        playwright.expect(page.locator(box)).to_be_visible()
        stops = page.locator(f"{box} a, {box} button").count()
        for _ in range(stops):
            page.keyboard.press("Tab")
            playwright.expect(page.locator(box)).to_be_visible()
        page.keyboard.press("Tab")
        playwright.expect(page.locator(box)).to_be_hidden()

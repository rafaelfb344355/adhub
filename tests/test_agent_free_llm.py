"""Agente com provedores gratuitos (API compatível com OpenAI) e novas seções do contexto.

Os testes de rede usam um servidor HTTP local que imita a API de chat do OpenAI/Groq/Gemini:
a biblioteca `openai` real faz a requisição, então cabeçalhos, corpo e erros são os de verdade."""
import json
import threading
from pathlib import Path

import pytest
from flask import Flask, jsonify, request
from werkzeug.serving import make_server

from ai import context as ctx_mod
from ai import llm_service
from services.filters import FilterSpec
from tests.conftest import api_token, login, personal_ws
from tests.test_imports_api import upload

SAMPLE = Path("sample_data/global_ads_performance_dataset.csv")
ENV_KEYS = ("LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL", "LLM_MAX_CONTEXT_CHARS", "LLM_TIMEOUT",
            "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT", "AZURE_OPENAI_API_KEY")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    llm_service.set_provider(None)
    llm_service._cache.clear()
    yield
    llm_service._cache.clear()


class FakeServer:
    """Imita POST /v1/chat/completions. mode: ok | 429 | empty | no_reasoning | 401"""

    def __init__(self):
        self.mode, self.reply, self.requests = "ok", "OK", []
        app = Flask("fake_llm")

        @app.post("/v1/chat/completions")
        def chat():
            body = request.get_json()
            self.requests.append({"auth": request.headers.get("Authorization"), "body": body})
            if self.mode == "429":
                return jsonify(error={"message": "Rate limit reached", "type": "rate_limit"}), 429
            if self.mode == "401":
                return jsonify(error={"message": "Invalid API key"}), 401
            if self.mode == "no_reasoning" and "reasoning_effort" in body:
                return jsonify(error={"message": "reasoning_effort is not supported for this model"}), 400
            content = "" if self.mode == "empty" else self.reply
            return jsonify(id="x", object="chat.completion", created=0, model=body["model"],
                           choices=[{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
                           usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2})

        self.srv = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/v1"


@pytest.fixture()
def fake(monkeypatch):
    s = FakeServer()
    monkeypatch.setenv("LLM_PROVIDER", "custom")
    monkeypatch.setenv("LLM_BASE_URL", s.url)
    monkeypatch.setenv("LLM_MODEL", "modelo-gratis")
    monkeypatch.setenv("LLM_API_KEY", "chave-de-teste")
    yield s
    s.srv.shutdown()


@pytest.fixture()
def loaded(client):
    login(client)
    assert upload(client, SAMPLE.read_bytes(), SAMPLE.name).status_code == 201
    return client


def ask(client, message):
    return client.post("/api/agent/chat", json={"message": message, "filters": {}}, headers={"X-CSRFToken": api_token(client)})


# --------------------------------------------------------------------------- configuração

def test_no_provider_means_rules_mode():
    assert llm_service.llm_settings() is None
    assert llm_service.missing_config() == ["LLM_PROVIDER"]


@pytest.mark.parametrize("name,url", [("gemini", "generativelanguage.googleapis.com"), ("groq", "api.groq.com"),
                                      ("openrouter", "openrouter.ai"), ("huggingface", "router.huggingface.co")])
def test_free_presets_need_only_provider_and_key(monkeypatch, name, url):
    monkeypatch.setenv("LLM_PROVIDER", name)
    assert llm_service.llm_settings() is None and llm_service.missing_config() == ["LLM_API_KEY"]
    monkeypatch.setenv("LLM_API_KEY", "k")
    s = llm_service.llm_settings()
    assert url in s.base_url and s.model and s.max_context > 0


def test_ollama_needs_no_key_and_model_can_be_overridden(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "llama3.1:8b")
    s = llm_service.llm_settings()
    assert s.base_url.startswith("http://localhost:11434") and s.model == "llama3.1:8b" and s.api_key is None


def test_unknown_provider_is_ignored(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "pago-caro")
    assert llm_service.llm_settings() is None


# --------------------------------------------------------------------------- chamadas reais por HTTP

def test_chat_through_free_provider_is_grounded_and_verified(loaded, app, fake):
    with app.app_context():
        ws = personal_ws("ana@orga.com")
    with app.test_request_context():
        from flask import g
        from database.repositories import UserRepository
        g.user_id_cached = UserRepository.by_email("ana@orga.com").id
        roas = ctx_mod.build(ws, FilterSpec())["context"]["kpis_do_periodo"]["roas"]
    fake.reply = f"O ROAS do período foi de {roas:.2f}x.".replace(".", ",")
    m = ask(loaded, "Qual o ROAS?").get_json()["message"]
    assert m["provider"] == "custom" and m["verification"]["status"] == "verified" and m["content"] == fake.reply
    body = fake.requests[-1]["body"]
    assert fake.requests[-1]["auth"] == "Bearer chave-de-teste" and body["model"] == "modelo-gratis"
    system = body["messages"][0]["content"]
    for section in ("rentabilidade_30_dias", "previsao_diaria_30_dias", "alertas_abertos_do_workspace", "metas_do_workspace"):
        assert section in system
    assert "NÃO é lucro" in system                                       # regra de lucro no prompt


def _content(resp_json):
    return resp_json["message"]


def test_rate_limit_falls_back_to_rules_with_clear_notice(loaded, fake):
    fake.mode = "429"
    r = _content(ask(loaded, "Qual foi meu lucro nos últimos 30 dias?").get_json())
    assert r["provider"] == "regras" and "limite gratuito" in r["notice"]
    assert "resultado sobre a mídia" in r["content"]


def test_empty_reply_falls_back(loaded, fake):
    fake.mode = "empty"
    assert _content(ask(loaded, "Resumo da conta").get_json())["provider"] == "regras"


def test_model_without_reasoning_option_is_retried(monkeypatch, fake):
    fake.mode = "no_reasoning"
    llm_service._cache.clear()
    p = llm_service.get_provider()
    p.extra = {"reasoning_effort": "low"}                                # como nos presets Groq/Gemini
    assert p.complete([{"role": "user", "content": "oi"}]) == "OK"
    assert "reasoning_effort" not in fake.requests[-1]["body"]


def test_check_connection_ok_and_bad_key(app, fake):
    with app.app_context():
        assert llm_service.check_connection()["ok"] is True
        fake.mode = "401"
        r = llm_service.check_connection()
        assert r["ok"] is False and "chave inválida" in r["message"] and "chave-de-teste" not in r["message"]


def test_cli_agent_check(app, fake):
    runner = app.test_cli_runner()
    assert runner.invoke(args=["agent-check"]).exit_code == 0
    fake.mode = "429"
    res = runner.invoke(args=["agent-check"])
    assert res.exit_code == 1 and "limite do plano gratuito" in res.output


def test_status_reports_free_provider(loaded, fake):
    s = loaded.get("/api/agent/status").get_json()
    assert s["llm_enabled"] is True and s["model"] == "modelo-gratis"


# --------------------------------------------------------------------------- contexto e limite

def test_context_fits_free_tier_budget_keeping_essentials(loaded, app):
    with app.test_request_context():
        from flask import g
        from database.repositories import UserRepository
        g.user_id_cached = UserRepository.by_email("ana@orga.com").id
        full = ctx_mod.build(personal_ws("ana@orga.com"), FilterSpec())["context"]
    small = ctx_mod.fit(full, 14000)                                      # orçamento do preset Groq
    assert len(ctx_mod.to_json(small)) < len(ctx_mod.to_json(full))
    assert small["secoes_omitidas_por_limite"]
    for key in ("escopo", "kpis_do_periodo", "rentabilidade_30_dias", "previsao_diaria_30_dias",
                "alertas_abertos_do_workspace", "metas_do_workspace"):
        assert key in small
    assert ctx_mod.fit(full, None) is full


# --------------------------------------------------------------------------- modo de regras: perguntas novas

@pytest.mark.parametrize("question,expect", [
    ("Qual foi meu lucro nos últimos 30 dias?", "Não dá para calcular lucro"),
    ("Qual meu CAC?", "CAC indisponível"),
    ("Quanto devo faturar nos próximos 30 dias?", "faixa de 80%"),
    ("Estou dentro das metas?", "Nenhuma meta cadastrada"),
    ("Quais alertas estão abertos?", "alerta"),
])
def test_rules_mode_answers_new_questions(loaded, question, expect):
    r = _content(ask(loaded, question).get_json())
    assert r["provider"] == "regras" and expect in r["content"]


def test_goal_breach_reported_by_rules_mode(loaded):
    from tests.conftest import json_req
    assert json_req(loaded, "POST", "/api/goals", {"metric": "roas_min", "value": 50}).status_code in (200, 201)
    r = _content(ask(loaded, "Estou dentro das metas?").get_json())
    assert "FORA" in r["content"]


def test_bad_request_shows_provider_reason_without_key(app, fake, monkeypatch):
    fake.mode = "bad_key"
    orig = fake.srv.app.view_functions["chat"]

    def chat():
        return ({"error": {"code": 400, "message": "API key not valid. Please pass a valid API key. chave-de-teste",
                           "status": "INVALID_ARGUMENT"}}, 400)
    fake.srv.app.view_functions["chat"] = chat
    with app.app_context():
        r = llm_service.check_connection()
    fake.srv.app.view_functions["chat"] = orig
    assert r["ok"] is False and "chave inválida" in r["message"] and "API key not valid" in r["message"]
    assert "chave-de-teste" not in r["message"]


def test_any_400_retries_without_extra_params(fake):
    fake.mode = "no_reasoning"
    llm_service._cache.clear()
    p = llm_service.get_provider()
    p.extra = {"reasoning_effort": "low"}
    fake_reply_before = len(fake.requests)
    assert p.complete([{"role": "user", "content": "oi"}]) == "OK"
    assert len(fake.requests) == fake_reply_before + 2

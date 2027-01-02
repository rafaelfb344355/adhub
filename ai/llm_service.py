"""Agente: escolhe o provedor de IA generativa, monta o contexto, chama o modelo e verifica os números.

Provedores gratuitos, todos pela API compatível com OpenAI (biblioteca `openai`):

  LLM_PROVIDER   gemini | groq | openrouter | huggingface | ollama | custom
  LLM_API_KEY    chave do provedor (ollama dispensa)            [segredo]
  LLM_MODEL      opcional: troca o modelo padrão do provedor
  LLM_BASE_URL   obrigatório só em "custom" (qualquer servidor compatível com OpenAI)
  LLM_MAX_CONTEXT_CHARS  opcional: limite do contexto enviado (padrão por provedor)
  LLM_TIMEOUT    opcional, em segundos (padrão 45)

Sem LLM_PROVIDER (ou sem a chave), o agente funciona no modo de regras, sem IA generativa.
O Azure OpenAI continua aceito por compatibilidade (variáveis AZURE_OPENAI_*), mas não é necessário.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from ai import context as ctx_builder
from ai import fallback, guardrails
from ai.prompt_builder import RETRY_NOTE, build_messages
from security.secrets import get_secret
from services.filters import FilterSpec

log = logging.getLogger(__name__)
DEFAULT_API_VERSION = "2024-10-21"
TIMEOUT_S = 45
MAX_TOKENS = 1200

# Provedores com camada gratuita. Os limites dos planos gratuitos mudam: confira no site de cada um.
# Gemini: o padrão é um modelo Flash-Lite porque, no plano grátis, ele permite bem mais perguntas por dia que o Flash.
# max_context: tamanho máximo (caracteres) do bloco de dados, para caber no limite de tokens por minuto do plano grátis.
PRESETS = {
    "gemini": {"label": "Google Gemini (plano gratuito)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               "model": "gemini-3.5-flash-lite", "max_context": 60000, "key_required": True,
               "extra": {"reasoning_effort": "low"}, "key_url": "https://aistudio.google.com/apikey"},
    "groq": {"label": "Groq (plano gratuito)", "base_url": "https://api.groq.com/openai/v1",
             "model": "openai/gpt-oss-120b", "max_context": 14000, "key_required": True,
             "extra": {"reasoning_effort": "low"}, "key_url": "https://console.groq.com/keys"},
    "openrouter": {"label": "OpenRouter (modelos gratuitos)", "base_url": "https://openrouter.ai/api/v1",
                   "model": "meta-llama/llama-3.3-70b-instruct:free", "max_context": 40000, "key_required": True,
                   "extra": {}, "key_url": "https://openrouter.ai/keys"},
    "huggingface": {"label": "Hugging Face Inference Providers", "base_url": "https://router.huggingface.co/v1",
                    "model": "meta-llama/Llama-3.3-70B-Instruct", "max_context": 40000, "key_required": True,
                    "extra": {}, "key_url": "https://huggingface.co/settings/tokens"},
    "ollama": {"label": "Ollama (local, sem custo)", "base_url": "http://localhost:11434/v1",
               "model": "qwen2.5:7b", "max_context": 24000, "key_required": False, "extra": {}, "key_url": None},
    "custom": {"label": "Servidor compatível com OpenAI", "base_url": None, "model": None, "max_context": 40000,
               "key_required": False, "extra": {}, "key_url": None},
}


@dataclass
class LLMSettings:
    provider: str
    label: str
    base_url: str
    model: str
    api_key: str | None
    max_context: int
    extra: dict


def llm_settings() -> LLMSettings | None:
    name = (os.getenv("LLM_PROVIDER") or "").strip().lower()
    if not name:
        return None
    if name not in PRESETS:
        log.warning("LLM_PROVIDER desconhecido: %s (use %s)", name, ", ".join(PRESETS))
        return None
    p = PRESETS[name]
    base_url = (os.getenv("LLM_BASE_URL") or p["base_url"] or "").strip()
    model = (os.getenv("LLM_MODEL") or p["model"] or "").strip()
    key = get_secret("LLM_API_KEY")
    if not base_url or not model or (p["key_required"] and not key):
        return None
    try:
        max_ctx = int(os.getenv("LLM_MAX_CONTEXT_CHARS") or p["max_context"])
    except ValueError:
        max_ctx = p["max_context"]
    return LLMSettings(name, p["label"], base_url, model, key, max_ctx, dict(p["extra"]))


def missing_config() -> list[str]:
    """O que falta para ligar a IA generativa (para a tela e o comando de diagnóstico)."""
    name = (os.getenv("LLM_PROVIDER") or "").strip().lower()
    if not name:
        return ["LLM_PROVIDER"]
    if name not in PRESETS:
        return [f"LLM_PROVIDER válido ({', '.join(PRESETS)})"]
    p, out = PRESETS[name], []
    if not (os.getenv("LLM_BASE_URL") or p["base_url"]):
        out.append("LLM_BASE_URL")
    if not (os.getenv("LLM_MODEL") or p["model"]):
        out.append("LLM_MODEL")
    if p["key_required"] and not get_secret("LLM_API_KEY"):
        out.append("LLM_API_KEY")
    return out


class OpenAICompatibleProvider:
    def __init__(self, s: LLMSettings):
        from openai import OpenAI
        timeout = float(os.getenv("LLM_TIMEOUT") or TIMEOUT_S)
        self.client = OpenAI(base_url=s.base_url, api_key=s.api_key or "nao-usada", timeout=timeout, max_retries=1)
        self.name, self.label, self.model = s.provider, s.label, s.model
        self.max_context, self.extra = s.max_context, s.extra

    def complete(self, messages: list[dict]) -> str:
        try:
            r = self.client.chat.completions.create(model=self.model, messages=messages, temperature=0.2,
                                                    max_tokens=MAX_TOKENS, **self.extra)
        except Exception as exc:
            # alguns modelos não aceitam reasoning_effort (o Gemini responde 400 sem dizer qual campo):
            # tenta de novo sem os parâmetros extras, uma vez
            if self.extra and (getattr(exc, "status_code", None) == 400 or "reasoning" in str(exc).lower()):
                self.extra = {}
                r = self.client.chat.completions.create(model=self.model, messages=messages, temperature=0.2,
                                                        max_tokens=MAX_TOKENS)
            else:
                raise
        text = (r.choices[0].message.content or "").strip() if r.choices else ""
        if not text:
            raise RuntimeError("O modelo devolveu uma resposta vazia.")
        return text


@dataclass
class AzureSettings:
    endpoint: str
    deployment: str
    api_version: str
    api_key: str | None
    managed_identity: bool


def azure_settings() -> AzureSettings | None:
    endpoint = get_secret("AZURE_OPENAI_ENDPOINT")
    deployment = get_secret("AZURE_OPENAI_DEPLOYMENT")
    if not endpoint or not deployment:
        return None
    mi = os.getenv("AZURE_OPENAI_USE_MANAGED_IDENTITY", "").lower() in ("1", "true", "sim", "yes")
    key = None if mi else get_secret("AZURE_OPENAI_API_KEY")
    if not key and not mi:
        return None
    return AzureSettings(endpoint, deployment, os.getenv("AZURE_OPENAI_API_VERSION", DEFAULT_API_VERSION), key, mi)


class AzureProvider:
    name = "azure_openai"
    label = "Azure OpenAI"
    max_context = None

    def __init__(self, s: AzureSettings):
        from openai import AzureOpenAI
        kwargs = {"azure_endpoint": s.endpoint, "api_version": s.api_version, "timeout": TIMEOUT_S, "max_retries": 1}
        if s.managed_identity:
            from azure.identity import DefaultAzureCredential, get_bearer_token_provider
            kwargs["azure_ad_token_provider"] = get_bearer_token_provider(
                DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")
        else:
            kwargs["api_key"] = s.api_key
        self.client = AzureOpenAI(**kwargs)
        self.deployment = s.deployment
        self.model = s.deployment

    def complete(self, messages: list[dict]) -> str:
        r = self.client.chat.completions.create(model=self.deployment, messages=messages, temperature=0.2,
                                                max_tokens=MAX_TOKENS)
        return (r.choices[0].message.content or "").strip()


_provider_override = None   # testes injetam um provedor simulado


def set_provider(provider) -> None:
    global _provider_override
    _provider_override = provider


_cache: dict = {}


def get_provider():
    if _provider_override is not None:
        return _provider_override
    s = llm_settings()
    if s:
        key = (s.provider, s.base_url, s.model, s.api_key)
        if _cache.get("key") != key:                 # reaproveita a conexão HTTP entre perguntas
            _cache.update(key=key, provider=OpenAICompatibleProvider(s))
        return _cache["provider"]
    a = azure_settings()
    return AzureProvider(a) if a else None


def status() -> dict:
    p = get_provider()
    if p is None:
        return {"llm_enabled": False, "provider": "regras", "label": "Modo de regras (sem IA generativa)",
                "missing": missing_config()}
    return {"llm_enabled": True, "provider": getattr(p, "name", "llm"), "model": getattr(p, "model", None),
            "label": f"IA generativa · {getattr(p, 'label', 'modelo de linguagem')}"}


def check_connection() -> dict:
    """Diagnóstico: manda uma pergunta mínima ao provedor. Não envia dados de nenhum workspace."""
    p = get_provider()
    if p is None:
        return {"ok": False, "message": "IA generativa desligada. Falta configurar: " + ", ".join(missing_config()) + "."}
    try:
        text = p.complete([{"role": "system", "content": "Responda apenas: OK"}, {"role": "user", "content": "Teste de conexão."}])
        return {"ok": True, "provider": getattr(p, "label", p.name), "model": getattr(p, "model", None), "reply": text[:80]}
    except Exception as exc:
        return {"ok": False, "provider": getattr(p, "label", p.name), "model": getattr(p, "model", None),
                "message": _describe_error(exc)}


def _provider_message(exc: Exception) -> str:
    """Texto de erro devolvido pelo provedor, curto e sem segredos."""
    import re
    body = getattr(exc, "body", None)
    msg = ""
    if isinstance(body, dict):
        err = body.get("error", body)
        msg = err.get("message", "") if isinstance(err, dict) else str(err)
    elif isinstance(body, list) and body and isinstance(body[0], dict):
        err = body[0].get("error", body[0])
        msg = err.get("message", "") if isinstance(err, dict) else str(err)
    msg = msg or str(exc)
    key = get_secret("LLM_API_KEY")
    if key:
        msg = msg.replace(key, "***")
    msg = re.sub(r"(AIza|gsk_|hf_|sk-)[A-Za-z0-9_\-]{8,}", r"\1***", msg)
    return re.sub(r"\s+", " ", msg).strip()[:300]


def _describe_error(exc: Exception) -> str:
    """Mensagem útil sem expor a chave."""
    status_code = getattr(exc, "status_code", None)
    detail = _provider_message(exc) if status_code else ""
    low = detail.lower()
    if status_code == 400 and ("api key" in low or "api_key" in low):
        return f"HTTP 400: chave inválida (LLM_API_KEY). Provedor: {detail}"
    if status_code == 400 and ("model" in low and ("not found" in low or "not supported" in low or "invalid" in low)):
        return f"HTTP 400: modelo indisponível; troque LLM_MODEL. Provedor: {detail}"
    hints = {401: "chave inválida ou expirada (LLM_API_KEY)", 403: "chave sem permissão para este modelo",
             404: "modelo não encontrado: confira LLM_MODEL no site do provedor",
             402: "créditos gratuitos do mês esgotados", 413: "contexto grande demais: reduza LLM_MAX_CONTEXT_CHARS",
             429: "limite do plano gratuito atingido (por minuto ou por dia): aguarde e tente de novo"}
    if status_code in hints:
        return f"HTTP {status_code}: {hints[status_code]}." + (f" Provedor: {detail}" if detail else "")
    if status_code:
        return f"HTTP {status_code}: o provedor recusou o pedido. Provedor: {detail}"
    name = exc.__class__.__name__
    if "Connection" in name or "Timeout" in name:
        return f"Sem conexão com o provedor ({name}). Verifique a internet/firewall e LLM_BASE_URL."
    return f"Falha no provedor ({name})."


def filters_label(spec: FilterSpec) -> str:
    parts = []
    if spec.start or spec.end:
        parts.append(f"período {spec.start or 'início'} a {spec.end or 'fim'}")
    for f, lab in (("platform", "plataforma"), ("campaign_type", "tipo"), ("country", "país"), ("industry", "setor")):
        if getattr(spec, f):
            parts.append(f"{lab}: {', '.join(getattr(spec, f))}")
    return "; ".join(parts) or "nenhum (todos os dados da conta)"


def answer(workspace_id: int, spec: FilterSpec, question: str, history: list[dict]) -> dict:
    built = ctx_builder.build(workspace_id, spec)
    ctx = built["context"]
    base = {"context_hash": built["hash"], "filters": spec.to_dict(), "filters_label": filters_label(spec)}
    provider = get_provider()

    if built["empty"] or provider is None:
        text, state = fallback.respond(ctx, question)
        return {**base, "content": text, "provider": "regras", "verification": {"status": state, "unsupported": []}}

    ctx = ctx_builder.fit(ctx, getattr(provider, "max_context", None))   # cabe no limite do plano gratuito
    index = guardrails.build_index(ctx)
    msgs = build_messages(ctx, history, question, base["filters_label"])
    try:
        text = provider.complete(msgs)
        check = guardrails.check(text, index=index)
        retried = False
        if not check["ok"]:
            retried = True
            retry = msgs + [{"role": "assistant", "content": text},
                            {"role": "user", "content": RETRY_NOTE.format(nums=", ".join(check["unsupported"][:10]))}]
            text = provider.complete(retry)
            check = guardrails.check(text, index=index)
    except Exception as exc:  # rede, cota, credencial: o usuário recebe a resposta por regras
        reason = _describe_error(exc)
        log.warning("Falha no LLM, usando modo de regras: %s", reason, extra={"event": "llm_error"})
        limit = getattr(exc, "status_code", None) in (402, 429)
        return {**base, "content": fallback.answer(built["context"], question), "provider": "regras",
                "verification": {"status": "llm_error", "unsupported": []},
                "notice": ("O limite gratuito da IA generativa foi atingido agora; " if limit else
                           "A IA generativa não respondeu agora; ") + "esta resposta foi montada pelo modo de regras."}

    result = {**base, "content": text, "provider": provider.name, "model": getattr(provider, "model", None),
              "verification": {"status": "verified" if check["ok"] else "unverified", "cited": check["cited"],
                               "unsupported": check["unsupported"], "retried": retried}}
    if not check["ok"]:
        result["notice"] = ("Alguns números desta resposta não foram encontrados nos seus dados: "
                            + ", ".join(check["unsupported"][:6]) + ". Confira antes de usar.")
    return result

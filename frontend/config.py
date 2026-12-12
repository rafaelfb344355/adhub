"""Configuração do App Service do frontend. Tudo vem de variáveis de ambiente.

BACKEND_URL é o ÚNICO lugar onde o endereço da API é definido. O navegador nunca fala com o
backend diretamente: chama o próprio domínio do frontend, que repassa /api e as páginas.
"""
import os

ENV = os.getenv("APP_ENV", "development").lower()
BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:5000" if ENV != "production" else "").rstrip("/")
FRONTEND_SHARED_SECRET = os.getenv("FRONTEND_SHARED_SECRET", "")
# Proxies confiáveis na frente deste app (Azure App Service: 1). Em desenvolvimento: 0.
PROXY_HOPS = int(os.getenv("PROXY_HOPS", "1" if ENV == "production" else "0"))
BACKEND_TIMEOUT = float(os.getenv("BACKEND_TIMEOUT", "300"))   # importação e modelos podem levar minutos
MAX_BODY_MB = int(os.getenv("MAX_BODY_MB", "26"))               # backend aceita até 25 MB de arquivo
_here = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.getenv("STATIC_DIR") or (os.path.join(_here, "static") if os.path.isdir(os.path.join(_here, "static"))
                                         else os.path.join(_here, "..", "static"))

if ENV == "production":
    missing = [n for n, v in (("BACKEND_URL", BACKEND_URL), ("FRONTEND_SHARED_SECRET", FRONTEND_SHARED_SECRET)) if not v]
    if missing:
        raise RuntimeError("Frontend em produção exige: " + ", ".join(missing))
    if not BACKEND_URL.startswith("https://"):
        raise RuntimeError("Em produção, BACKEND_URL precisa usar https://")

import os
import secrets as pysecrets
from datetime import timedelta

from security.secrets import get_secret


class BaseConfig:
    ENV_NAME = "base"
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")   # Lax | Strict | None (None exige HTTPS)
    SESSION_COOKIE_SECURE = False
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    # Regravar o cookie a cada resposta fazia um pedido ainda em andamento devolver a sessão depois do "Sair".
    SESSION_REFRESH_EACH_REQUEST = False
    MAX_CONTENT_LENGTH = 25 * 1024 * 1024  # limite de upload (usado na Fase 2)
    RATELIMIT_ENABLED = True
    ALLOW_SIGNUP = os.getenv("ALLOW_SIGNUP", "true").lower() in ("1", "true", "sim", "yes")
    RATELIMIT_STORAGE_URI = "memory://"  # produção multi-instância: usar Redis
    LOGIN_RATE_LIMIT = "10 per minute"
    WTF_CSRF_TIME_LIMIT = None  # o token vale pela sessão
    SQLALCHEMY_DATABASE_URI = ""
    SECRET_KEY = ""
    UPLOAD_FOLDER = os.getenv("UPLOAD_FOLDER") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
    AZURE_STORAGE_ACCOUNT_URL = os.getenv("AZURE_STORAGE_ACCOUNT_URL")  # se definido, usa Blob Storage
    AZURE_STORAGE_CONTAINER = os.getenv("AZURE_STORAGE_CONTAINER", "imports")
    PROXY_HOPS = int(os.getenv("PROXY_HOPS", "0"))  # proxies confiáveis na frente do app
    # E-mail: sem SMTP_HOST, os e-mails são escritos no terminal (modo console).
    SMTP_HOST = os.getenv("SMTP_HOST")
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USERNAME = os.getenv("SMTP_USERNAME")
    SMTP_STARTTLS = os.getenv("SMTP_STARTTLS", "true").lower() in ("1", "true", "sim", "yes")
    ACS_ENDPOINT = os.getenv("ACS_ENDPOINT")   # https://<recurso>.communication.azure.com (identidade gerenciada)
    MAIL_BACKEND = os.getenv("MAIL_BACKEND") or (
        "acs" if os.getenv("ACS_CONNECTION_STRING") or os.getenv("ACS_ENDPOINT") else "smtp" if os.getenv("SMTP_HOST") else "console")
    MAIL_FROM = os.getenv("MAIL_FROM", "AdHub <nao-responda@adhub.local>")
    APP_BASE_URL = os.getenv("APP_BASE_URL")  # ex.: https://adhub.exemplo.com (links dos e-mails)
    # Origens autorizadas a chamar /api/* de outro domínio (lista separada por vírgula, sem barra no fim).
    # Vazio = só a mesma origem. Com o frontend em proxy (padrão), não é preciso preencher.
    LOG_FORMAT = os.getenv("LOG_FORMAT")            # json | text (padrão: json em produção)
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
    INTERNAL_SCHEDULER = os.getenv("INTERNAL_SCHEDULER", "false").lower() in ("1", "true", "sim", "yes")
    SCHEDULER_INTERVAL_MIN = int(os.getenv("SCHEDULER_INTERVAL_MIN", "60"))
    SCHEDULER_LOCK_DIR = os.getenv("SCHEDULER_LOCK_DIR")   # padrão: pasta instance/ do app
    API_BASE_URL = os.getenv("API_BASE_URL", "").rstrip("/")   # vazio = mesmo domínio (frontend em proxy)
    CORS_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    # Segredo compartilhado com o App Service do frontend. Se definido, o backend recusa requisições
    # que não vierem do frontend (exceto /health), impedindo acesso direto que ignore o proxy.
    FRONTEND_SHARED_SECRET = get_secret("FRONTEND_SHARED_SECRET")
    # Modo núcleo: o menu mostra só o fluxo principal (importar, visão geral, detalhamento, rentabilidade,
    # alertas e agente). As demais telas continuam funcionando pelo endereço. Útil para a apresentação.
    # Botão "Entrar como visitante" na tela de login: abre a conta DEMO_EMAIL sem senha e só para consulta.
    # Ligue apenas em hospedagem de demonstração, com dados fictícios.
    GUEST_LOGIN = os.getenv("GUEST_LOGIN", "false").lower() in ("1", "true", "sim", "yes")
    DEMO_EMAIL = os.getenv("DEMO_EMAIL", "")
    CORE_MODE = os.getenv("CORE_MODE", "false").lower() in ("1", "true", "sim", "yes")


class DevelopmentConfig(BaseConfig):
    ENV_NAME = "development"
    DEBUG = True

    def __init__(self):
        self.SECRET_KEY = get_secret("SECRET_KEY") or pysecrets.token_hex(32)
        # Sem DATABASE_URL, cai em SQLite para rodar sem Docker.
        self.SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL", "sqlite:///adhub_dev.db")


class TestingConfig(BaseConfig):
    ENV_NAME = "testing"
    TESTING = True
    RATELIMIT_ENABLED = False
    SECRET_KEY = "test-secret"
    MAIL_BACKEND = "memory"
    AUTO_MIGRATE = False   # banco em memória: create_all; as migrações têm teste próprio
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"


class ProductionConfig(BaseConfig):
    ENV_NAME = "production"
    SESSION_COOKIE_SECURE = True
    ALLOW_SIGNUP = os.getenv("ALLOW_SIGNUP", "false").lower() in ("1", "true", "sim", "yes")  # fechado por padrão
    PROXY_HOPS = int(os.getenv("PROXY_HOPS", "1"))  # Azure App Service: 1 proxy na frente

    def __init__(self):
        key = get_secret("SECRET_KEY")
        url = get_secret("DATABASE_URL")
        if not key or not url:
            raise RuntimeError("Produção exige SECRET_KEY e DATABASE_URL (env ou Key Vault).")
        self.SECRET_KEY = key
        self.SQLALCHEMY_DATABASE_URI = url


def get_config(name: str | None = None):
    name = (name or os.getenv("APP_ENV", "development")).lower()
    cls = {"development": DevelopmentConfig, "testing": TestingConfig,
           "production": ProductionConfig}.get(name)
    if cls is None:
        raise ValueError(f"APP_ENV inválido: {name}")
    return cls() if cls is not TestingConfig else cls

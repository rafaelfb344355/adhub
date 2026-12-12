"""Logs estruturados (JSON em produção, texto no desenvolvimento) com identificador por requisição.

Cada requisição recebe um X-Request-ID (o do proxy, se vier válido, ou um novo), devolvido no
cabeçalho da resposta e nas respostas de erro: o usuário informa o código e o log mostra o que
houve. Nunca são registrados corpo, formulários, senhas, tokens, cookies nem query strings.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
import uuid
from datetime import datetime, timezone

from flask import g, request

_RID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+)")


def mask_email(text: str) -> str:
    """ana.souza@empresa.com -> a***@empresa.com (para logs)."""
    return _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", str(text))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {"ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
                "level": record.levelname, "logger": record.name, "msg": mask_email(record.getMessage())}
        for key in ("request_id", "method", "path", "status", "duration_ms", "user_id", "workspace_id", "event"):
            val = getattr(record, key, None)
            if val is not None:
                data[key] = val
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = f"{datetime.now().strftime('%H:%M:%S')} {record.levelname:<7} {record.name}: {mask_email(record.getMessage())}"
        rid = getattr(record, "request_id", None)
        if rid:
            base += f" [rid={rid}]"
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


def configure(app) -> None:
    fmt = app.config.get("LOG_FORMAT") or ("json" if app.config.get("ENV_NAME") == "production" else "text")
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())
    root = logging.getLogger("adhub")
    root.handlers[:] = [handler]
    root.setLevel(app.config.get("LOG_LEVEL", "INFO"))
    root.propagate = False
    access = logging.getLogger("adhub.request")

    def safe_path():
        """Caminho sem segredos: variáveis de rota chamadas token (links de e-mail) viram ***."""
        args = request.view_args or {}
        path = request.path
        for k, v in args.items():
            if "token" in k.lower() and isinstance(v, str) and v:
                path = path.replace(v, "***")
        return path

    @app.before_request
    def _start():
        incoming = request.headers.get("X-Request-ID", "")
        g.request_id = incoming if _RID.match(incoming) else uuid.uuid4().hex
        g._t0 = time.perf_counter()

    @app.after_request
    def _finish(resp):
        rid = g.get("request_id")
        if rid:
            resp.headers["X-Request-ID"] = rid
        if request.path.startswith("/static/") or request.path in ("/health", "/healthz"):
            return resp
        path = safe_path()
        access.info("%s %s %s", request.method, path, resp.status_code, extra={
            "event": "request", "request_id": rid, "method": request.method, "path": path,
            "status": resp.status_code, "duration_ms": round((time.perf_counter() - g.get("_t0", time.perf_counter())) * 1000, 1),
            # ids guardados no início da requisição: ler o objeto depois de um erro de banco falharia
            "user_id": g.get("user_id_cached"), "workspace_id": g.get("workspace_id_cached")})
        return resp

"""App Service do FRONTEND do AdHub.

Serve os arquivos estáticos (CSS, JS, ícones, Chart.js) e repassa páginas e /api para o backend.
Para o navegador tudo vem do mesmo domínio, então cookies de sessão, CSRF e a política de
segurança de conteúdo (CSP) continuam valendo sem afrouxar nada.

O backend só aceita requisições com o cabeçalho X-Frontend-Key (segredo compartilhado),
e confia nos cabeçalhos X-AdHub-* (IP real, domínio e https) apenas quando esse segredo confere.
"""
import logging
import re
import uuid

import requests
from flask import Flask, Response, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

import config

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
              "transfer-encoding", "upgrade", "host", "content-length", "content-encoding"}
# Cabeçalhos que o navegador não pode forjar para o backend
STRIP_FROM_CLIENT = {"x-frontend-key", "x-adhub-client-ip", "x-adhub-forwarded-host", "x-adhub-forwarded-proto",
                     "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto"}
_RID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
log = logging.getLogger("adhub.frontend")

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = config.MAX_BODY_MB * 1024 * 1024
if config.PROXY_HOPS:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=config.PROXY_HOPS, x_proto=config.PROXY_HOPS)
_http = requests.Session()


@app.get("/static/<path:filename>")
def static_files(filename):
    resp = send_from_directory(config.STATIC_DIR, filename, max_age=3600)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.get("/frontend-health")
def frontend_health():
    """Saúde do frontend e do caminho até o backend (sem dados)."""
    try:
        r = _http.get(config.BACKEND_URL + "/health", timeout=5, headers=_backend_headers())
        backend = "ok" if r.status_code == 200 else f"http {r.status_code}"
    except requests.RequestException:
        backend = "inacessível"
    code = 200 if backend == "ok" else 503
    return jsonify(status="ok" if code == 200 else "degradado", backend=backend), code


def _backend_headers(rid: str | None = None) -> dict:
    h = {"X-AdHub-Client-IP": request.remote_addr or "", "X-AdHub-Forwarded-Host": request.host,
         "X-AdHub-Forwarded-Proto": request.scheme}
    if config.FRONTEND_SHARED_SECRET:
        h["X-Frontend-Key"] = config.FRONTEND_SHARED_SECRET
    if rid:
        h["X-Request-ID"] = rid
    return h


@app.route("/", defaults={"path": ""}, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
@app.route("/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
def proxy(path):
    incoming = request.headers.get("X-Request-ID", "")
    rid = incoming if _RID.match(incoming) else uuid.uuid4().hex
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP | STRIP_FROM_CLIENT}
    headers.update(_backend_headers(rid))
    try:
        upstream = _http.request(request.method, f"{config.BACKEND_URL}/{path}", params=request.args.to_dict(flat=False),
                                 data=request.get_data(), headers=headers, cookies=None, allow_redirects=False,
                                 stream=True, timeout=(5, config.BACKEND_TIMEOUT))
    except requests.RequestException as exc:
        log.warning("Backend indisponível (%s) rid=%s", type(exc).__name__, rid)
        if path.startswith("api/"):
            return jsonify(error="Serviço temporariamente indisponível. Tente de novo em instantes.", request_id=rid), 502
        return Response("<h1>AdHub indisponível</h1><p>Tente de novo em instantes.</p>", 502, mimetype="text/html")
    out = Response(upstream.iter_content(chunk_size=64 * 1024), status=upstream.status_code)
    out.headers.pop("Content-Type", None)              # vem do backend
    for k, v in upstream.raw.headers.items():         # items() preserva vários Set-Cookie
        if k.lower() not in HOP_BY_HOP:
            out.headers.add(k, v)
    out.headers.setdefault("X-Request-ID", rid)
    return out


if __name__ == "__main__":   # desenvolvimento: python frontend/app.py
    import os
    app.run(port=int(os.getenv("PORT", "8000")), debug=False)

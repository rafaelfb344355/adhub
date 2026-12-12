"""Confiança no App Service do frontend (proxy reverso).

Com FRONTEND_SHARED_SECRET definido, o frontend envia X-Frontend-Key e os dados originais da
requisição (X-AdHub-Client-IP, X-AdHub-Forwarded-Host, X-AdHub-Forwarded-Proto). Este middleware
só aplica esses dados quando o segredo confere; caso contrário, remove-os. A recusa de quem não
tem o segredo fica em app.py (antes de qualquer rota), com exceção de /health.
"""
import hmac
import ipaddress


class TrustedFrontendMiddleware:
    def __init__(self, wsgi_app, secret: str):
        self.wsgi_app = wsgi_app
        self.secret = secret.encode()

    def __call__(self, environ, start_response):
        got = environ.get("HTTP_X_FRONTEND_KEY", "").encode()
        trusted = bool(got) and hmac.compare_digest(got, self.secret)
        if trusted:
            ip = environ.get("HTTP_X_ADHUB_CLIENT_IP", "").split(",")[0].strip()
            try:
                environ["REMOTE_ADDR"] = str(ipaddress.ip_address(ip))
            except ValueError:
                pass
            host = environ.get("HTTP_X_ADHUB_FORWARDED_HOST", "")
            if host and all(c.isalnum() or c in ".-:[]" for c in host):
                environ["HTTP_HOST"] = host
            proto = environ.get("HTTP_X_ADHUB_FORWARDED_PROTO", "")
            if proto in ("http", "https"):
                environ["wsgi.url_scheme"] = proto
        else:
            for k in ("HTTP_X_ADHUB_CLIENT_IP", "HTTP_X_ADHUB_FORWARDED_HOST", "HTTP_X_ADHUB_FORWARDED_PROTO"):
                environ.pop(k, None)
        return self.wsgi_app(environ, start_response)

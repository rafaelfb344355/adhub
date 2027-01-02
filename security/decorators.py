from functools import wraps
from urllib.parse import urlsplit

from flask import flash, g, jsonify, redirect, request, url_for


def login_redirect():
    """Vai ao login e guarda a tela para a volta. Em envio de formulário a tela é a que tinha o
    formulário: o endereço do envio só aceita POST e daria erro depois do login."""
    back = request.full_path
    if request.method not in ("GET", "HEAD"):
        flash("Sua sessão terminou e a última alteração não foi salva. Entre de novo para continuar.", "error")
        page = urlsplit(request.referrer or "")
        back = f"{page.path}?{page.query}"
    return redirect(url_for("auth.login", next=back.rstrip("?") or None))


def _unauthorized():
    if request.path.startswith("/api/"):
        return jsonify(error="Autenticação necessária."), 401
    return login_redirect()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if getattr(g, "user", None) is None:
            return _unauthorized()
        return view(*args, **kwargs)
    return wrapped

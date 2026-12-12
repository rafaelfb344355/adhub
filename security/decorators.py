from functools import wraps

from flask import g, jsonify, redirect, request, url_for


def _unauthorized():
    if request.path.startswith("/api/"):
        return jsonify(error="Autenticação necessária."), 401
    return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if getattr(g, "user", None) is None:
            return _unauthorized()
        return view(*args, **kwargs)
    return wrapped

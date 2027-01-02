from flask import Blueprint, jsonify, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from database.connection import get_session
from database.repositories import AuditRepository
from extensions import limiter
from security.decorators import login_required
from security.workspaces import workspace_required
from services.auth_service import MIN_PASSWORD_LEN, hash_password

bp = Blueprint("settings", __name__)


@bp.get("/configuracoes")
@workspace_required
def index():
    return render_template("settings.html", active="settings", min_len=MIN_PASSWORD_LEN)


@bp.post("/configuracoes/perfil")
@workspace_required
def update_profile():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Informe o nome.", "error:name")
    else:
        g.user.name = name[:120]
        g.user.company = request.form.get("company", "").strip()[:120] or None
        get_session().commit()
        flash("Perfil atualizado.", "success")
    return redirect(url_for("settings.index"))


@bp.post("/configuracoes/senha")
@workspace_required
@limiter.limit("10 per hour")
def change_password():
    current, new, confirm = (request.form.get(k, "") for k in ("current", "new", "confirm"))
    if not check_password_hash(g.user.password_hash or "", current):
        flash("A senha atual está incorreta.", "error:current")
    elif len(new) < MIN_PASSWORD_LEN:
        flash(f"A nova senha precisa ter pelo menos {MIN_PASSWORD_LEN} caracteres.", "error:new")
    elif new != confirm:
        flash("A confirmação não confere com a nova senha.", "error:confirm")
    elif new == current:
        flash("A nova senha precisa ser diferente da atual.", "error:new")
    else:
        g.user.password_hash = hash_password(new)
        g.user.session_version = (g.user.session_version or 0) + 1   # encerra as outras sessões
        get_session().commit()
        session["sv"] = g.user.session_version                       # esta continua válida
        AuditRepository.log("password_changed", None, g.user.id, ip=request.remote_addr)
        flash("Senha alterada. As outras sessões abertas desta conta foram encerradas.", "success")
    return redirect(url_for("settings.index"))


@bp.post("/configuracoes/excluir-conta")
@workspace_required
@limiter.limit("5 per hour")
def delete_account():
    from services.workspace_service import Invalid, delete_account as do_delete
    if not check_password_hash(g.user.password_hash or "", request.form.get("password", "")):
        flash("Senha incorreta. A conta não foi excluída.", "error:del-password")
        return redirect(url_for("settings.index") + "#excluir")
    if request.form.get("confirm", "").strip().upper() != "EXCLUIR":
        flash("Digite EXCLUIR para confirmar.", "error:del-confirm")
        return redirect(url_for("settings.index") + "#excluir")
    try:
        do_delete(g.user, current_app.extensions["adhub_storage"])
    except Invalid as exc:
        flash(str(exc), "error")
        return redirect(url_for("settings.index") + "#excluir")
    session.clear()
    flash("Sua conta e seus dados pessoais foram excluídos.", "success")
    return redirect(url_for("auth.login"))


@bp.put("/api/me/theme")
@login_required
@limiter.limit("60 per minute")
def set_theme():
    """Preferência de tema salva na conta: dark, light ou system (segue o aparelho)."""
    theme = (request.get_json(silent=True) or {}).get("theme")
    if theme not in ("dark", "light", "system"):
        return jsonify(error="Tema inválido."), 400
    if g.guest:                                  # conta compartilhada: o tema vale só no navegador do visitante
        return jsonify(theme=theme)
    g.user.theme = None if theme == "system" else theme
    get_session().commit()
    return jsonify(theme=theme)

from urllib.parse import urlparse

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for)

from datetime import datetime, timezone

from database.connection import get_session
from database.repositories import AuditRepository, InvitationRepository, UserRepository
from extensions import limiter
from security.decorators import login_required
from security.tokens import make_reset_token, make_verify_token, read_reset_token, read_verify_token
from machine_learning.common import plural
from services import email_service
from services.auth_service import MIN_PASSWORD_LEN, authenticate, create_user, hash_password

bp = Blueprint("auth", __name__)
NO_EMAIL = "O envio de e-mails está desligado neste servidor: fale com o administrador."


def _safe_next(target: str | None) -> str:
    """Só aceita caminhos relativos internos (evita open redirect)."""
    if target:
        p = urlparse(target)
        if not p.scheme and not p.netloc and target.startswith("/") and not target.startswith("//"):
            return target
    return url_for("dashboard.overview")


def _start_session(user):
    session.clear()  # evita fixação de sessão; o workspace atual volta a ser o pessoal
    session["user_id"] = user.id
    session["sv"] = user.session_version or 0   # versão da senha: muda ao trocar/redefinir
    session.permanent = True
    UserRepository.touch_login(user)


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit(lambda: current_app.config["LOGIN_RATE_LIMIT"], methods=["POST"])
def login():
    if getattr(g, "user", None):
        return redirect(url_for("dashboard.overview"))
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        user = authenticate(email, request.form.get("password", ""))
        if user:
            _start_session(user)
            AuditRepository.log("login", None, user.id, ip=request.remote_addr)
            return redirect(_safe_next(request.args.get("next")))
        AuditRepository.log("login_failed", detail=email[:100], ip=request.remote_addr)
        flash("E-mail ou senha incorretos.", "error")
        return render_template("login.html", email=email, allow_signup=current_app.config["ALLOW_SIGNUP"]), 401
    if request.args.get("motivo") == "sessao":                # a tela estava aberta e a API respondeu 401
        flash("Sua sessão terminou. Entre de novo para continuar.", "error")
    return render_template("login.html", email="", allow_signup=current_app.config["ALLOW_SIGNUP"])


@bp.post("/visitante")
@limiter.limit("20 per minute")
def guest():
    """Entra na conta de demonstração sem senha. A sessão é só de consulta (ver guest_is_read_only em app.py)."""
    email = current_app.config.get("DEMO_EMAIL")
    if not current_app.config.get("GUEST_LOGIN") or not email:
        abort(404)
    if getattr(g, "user", None):
        return redirect(url_for("dashboard.overview"))
    user = UserRepository.by_email(email.strip().lower())
    if user is None or not user.is_active:
        flash("A demonstração não está disponível agora. Tente de novo em alguns minutos.", "error")
        return redirect(url_for("auth.login"))
    _start_session(user)
    session["guest"] = True
    AuditRepository.log("login_guest", None, user.id, ip=request.remote_addr)
    return redirect(url_for("dashboard.overview"))


@bp.route("/cadastro", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def signup():
    if not current_app.config["ALLOW_SIGNUP"]:
        abort(404)
    if getattr(g, "user", None):
        return redirect(url_for("dashboard.overview"))
    form = {k: request.form.get(k, "").strip() for k in ("name", "company", "email")}
    if request.method == "GET" and not form["email"]:
        form["email"] = (request.args.get("email") or "").strip()[:254]   # vem do link do convite
    if request.method == "POST":
        password, confirm = request.form.get("password", ""), request.form.get("confirm", "")
        if password != confirm:
            flash("A confirmação não confere com a senha.", "error")
        else:
            try:
                user = create_user(form["email"], form["name"], password, form["company"])
            except ValueError as exc:
                flash(str(exc), "error")
            else:
                _start_session(user)
                AuditRepository.log("signup", None, user.id, ip=request.remote_addr)
                sent = send_verification_email(user) and email_service.delivers()
                pending = len(InvitationRepository.for_email(user.email))
                flash((f"Conta criada. Enviamos um link de confirmação para {user.email}." if sent else f"Conta criada. {NO_EMAIL}") +
                      (f" Depois de confirmar, você verá {plural(pending, 'convite pendente', 'convites pendentes')} em Workspaces." if pending else ""),
                      "success")
                return redirect(url_for("dashboard.overview"))
        return render_template("signup.html", form=form, min_len=MIN_PASSWORD_LEN), 400
    return render_template("signup.html", form=form, min_len=MIN_PASSWORD_LEN)


@bp.post("/logout")
def logout():
    if getattr(g, "user", None):
        AuditRepository.log("logout", None, g.user.id, ip=request.remote_addr)
    session.clear()
    return redirect(url_for("auth.login"))


# --------------------------------------------------------------------------- confirmação de e-mail

def send_verification_email(user) -> bool:
    link = email_service.base_url() + url_for("auth.verify_email", token=make_verify_token(user))
    return email_service.send_verification(user, link)


@bp.get("/verificar-email/<token>")
def verify_email(token):
    data = read_verify_token(token)
    user = UserRepository.by_id(data.get("uid")) if data else None
    if user is None or user.email != data.get("email"):
        flash("Link de confirmação inválido ou expirado. Entre e peça um novo.", "error")
        return redirect(url_for("auth.login"))
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)
        get_session().commit()
        AuditRepository.log("email_verified", None, user.id, ip=request.remote_addr)
    flash("E-mail confirmado. Convites para workspaces já estão disponíveis.", "success")
    if getattr(g, "user", None):
        return redirect(url_for("workspaces.page"))
    return redirect(url_for("auth.login"))


@bp.post("/verificar-email/reenviar")
@login_required
@limiter.limit("3 per hour")
def resend_verification():
    if g.user.email_verified_at is not None:
        flash("Seu e-mail já está confirmado.", "success")
    elif not email_service.delivers():
        flash(NO_EMAIL, "error")
    elif send_verification_email(g.user):
        flash(f"Enviamos um novo link para {g.user.email}.", "success")
    else:
        flash("Não foi possível enviar o e-mail agora. Tente de novo em alguns minutos.", "error")
    return redirect(_safe_next(request.form.get("next")))


# --------------------------------------------------------------------------- recuperação de senha

@bp.route("/esqueci-senha", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:254]
        user = UserRepository.by_email(email)
        if user and user.is_active and user.password_hash:
            link = email_service.base_url() + url_for("auth.reset_password", token=make_reset_token(user))
            email_service.send_password_reset(user, link)
            AuditRepository.log("password_reset_requested", None, user.id, ip=request.remote_addr)
        # Mesma resposta exista ou não a conta: não revela quem tem cadastro.
        if email_service.delivers():
            flash("Se este e-mail estiver cadastrado, você vai receber um link em instantes. Confira também o spam.", "success")
        else:
            flash(NO_EMAIL, "error")
        return redirect(url_for("auth.forgot_password"))
    return render_template("forgot.html", email="")


@bp.route("/redefinir-senha/<token>", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def reset_password(token):
    user = read_reset_token(token, UserRepository.by_id)
    if user is None:
        return render_template("reset_password.html", valid=False, min_len=MIN_PASSWORD_LEN), 400
    if request.method == "POST":
        password, confirm = request.form.get("password", ""), request.form.get("confirm", "")
        if len(password) < MIN_PASSWORD_LEN:
            flash(f"A senha precisa ter pelo menos {MIN_PASSWORD_LEN} caracteres.", "error")
        elif password != confirm:
            flash("A confirmação não confere com a senha.", "error")
        else:
            user.password_hash = hash_password(password)
            user.session_version = (user.session_version or 0) + 1      # derruba todas as sessões
            if user.email_verified_at is None:                           # o link provou a posse do e-mail
                user.email_verified_at = datetime.now(timezone.utc)
            get_session().commit()
            AuditRepository.log("password_reset", None, user.id, ip=request.remote_addr)
            session.clear()
            flash("Senha redefinida. Entre com a nova senha.", "success")
            return redirect(url_for("auth.login"))
        return render_template("reset_password.html", valid=True, email=user.email, min_len=MIN_PASSWORD_LEN), 400
    return render_template("reset_password.html", valid=True, email=user.email, min_len=MIN_PASSWORD_LEN)

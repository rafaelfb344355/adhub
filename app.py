import math
import time

import click
from flask import Flask, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFError

from config import get_config
from database.connection import init_db
from database.repositories import UserRepository
from extensions import csrf, limiter
from security.decorators import login_redirect


def create_app(config_name: str | None = None, overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(get_config(config_name))
    app.config.update(overrides or {})
    import logging_config
    logging_config.configure(app)
    if app.config["ENV_NAME"] == "production":
        app.config["PREFERRED_URL_SCHEME"] = "https"
    if app.config.get("FRONTEND_SHARED_SECRET"):
        # Atrás do App Service do frontend: IP real, domínio e https chegam nos cabeçalhos X-AdHub-*,
        # aceitos SOMENTE quando o segredo compartilhado confere (o navegador não consegue forjá-los).
        from security.frontend_gate import TrustedFrontendMiddleware
        app.wsgi_app = TrustedFrontendMiddleware(app.wsgi_app, app.config["FRONTEND_SHARED_SECRET"])
    elif app.config.get("PROXY_HOPS"):
        # Atrás do balanceador do Azure App Service: o IP real do usuário e o https vêm nos
        # cabeçalhos X-Forwarded-*. Sem isto, o limite de tentativas de login trataria todos
        # os usuários como um só IP (o do balanceador).
        from werkzeug.middleware.proxy_fix import ProxyFix
        hops = app.config["PROXY_HOPS"]
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)

    init_db(app)
    csrf.init_app(app)
    limiter.init_app(app)

    from services.storage import build_storage
    app.extensions["adhub_storage"] = build_storage(app.config)

    import machine_learning.anomaly_detection  # noqa: F401  carrega sklearn/statsmodels antes das requisições
    import machine_learning.classification  # noqa: F401
    import machine_learning.clustering  # noqa: F401
    import machine_learning.forecasting  # noqa: F401

    from routes import ai_agent, alerts, analytics, auth, dashboard, finance, goals, imports, ml, notifications, platforms, report, settings, workspaces
    app.register_blueprint(workspaces.bp)
    app.register_blueprint(ai_agent.bp)
    app.register_blueprint(analytics.bp)
    app.register_blueprint(ml.bp)
    app.register_blueprint(settings.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(imports.bp)
    app.register_blueprint(platforms.bp)
    app.register_blueprint(goals.bp)
    app.register_blueprint(finance.bp)
    app.register_blueprint(alerts.bp)
    app.register_blueprint(notifications.bp)
    app.register_blueprint(report.bp)

    @app.get("/health")
    @app.get("/healthz")
    @limiter.exempt
    def healthz():
        """Verificação de saúde (Health check do App Service e monitoramento). Não expõe dados."""
        from sqlalchemy import text
        from database.connection import get_session
        try:
            get_session().execute(text("SELECT 1"))
            return jsonify(status="ok", database="ok")
        except Exception:
            get_session().rollback()
            return jsonify(status="error", database="indisponível"), 503

    @app.get("/favicon.ico")
    def favicon():
        return redirect(url_for("static", filename="assets/favicon.svg"), code=301)

    @app.before_request
    def gate_and_cors_preflight():
        import hmac
        secret = app.config.get("FRONTEND_SHARED_SECRET")
        if secret and request.endpoint not in ("healthz",):
            got = request.headers.get("X-Frontend-Key", "")
            if not hmac.compare_digest(got.encode(), secret.encode()):
                return jsonify(error="Acesso direto ao backend não permitido."), 403
        if request.method == "OPTIONS" and request.path.startswith("/api/"):
            resp = app.make_default_options_response()
            return _cors(resp)

    def _cors(resp):
        origin = request.headers.get("Origin")
        if origin and origin.rstrip("/") in app.config.get("CORS_ORIGINS", []) and request.path.startswith("/api/"):
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Access-Control-Allow-Credentials"] = "true"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-CSRFToken, X-Request-ID"
            resp.headers["Access-Control-Max-Age"] = "600"
            resp.headers.add("Vary", "Origin")
        return resp

    @app.before_request
    def load_user():
        g.user = None
        g.guest = False
        if app.extensions.get("schema_error") and request.endpoint != "static":
            return render_template("error.html", code=500, message=app.extensions["schema_error"]), 500
        uid = session.get("user_id")
        if uid:
            user = UserRepository.by_id(uid)
            if user and user.is_active and session.get("sv", 0) == (user.session_version or 0):
                g.user = user
                g.user_id_cached = user.id
                g.guest = bool(session.get("guest"))
            else:
                session.clear()   # conta inativa ou senha trocada em outro lugar: sessão encerrada
        from database.connection import get_session
        from database.rls import refresh
        refresh(get_session())

    # Formulários de quem ainda não entrou.
    CSRF_FORM_PAGES = {"auth.login", "auth.guest", "auth.signup", "auth.forgot_password", "auth.reset_password"}

    # O visitante usa uma conta compartilhada: tudo que grava é recusado, menos o que está nesta lista.
    GUEST_WRITES = {"auth.logout", "ai_agent.chat", "ai_agent.delete_session", "settings.set_theme"}

    @app.before_request
    def guest_is_read_only():
        if not g.get("guest") or request.method in ("GET", "HEAD", "OPTIONS") or request.endpoint in GUEST_WRITES:
            return None
        message = "A conta de visitante é só para consulta."
        if request.path.startswith("/api/"):
            return jsonify(error=message), 403
        return render_template("error.html", code=403, message=message), 403

    @app.context_processor
    def inject_core_mode():
        return {"core_mode": app.config.get("CORE_MODE", False),
                "is_guest": bool(g.get("guest")), "guest_login": bool(app.config.get("GUEST_LOGIN") and app.config.get("DEMO_EMAIL"))}

    @app.context_processor
    def inject_workspace():
        """Workspace atual e lista de workspaces para o seletor do header (só em páginas autenticadas)."""
        access = getattr(g, "access", None)
        if access is None or getattr(g, "user", None) is None:
            return {}
        from database.repositories import DatasetRepository, InvitationRepository, WorkspaceRepository
        from security.workspaces import ROLE_LABELS, permissions
        from services import email_service
        return {"access": access, "ws_perms": permissions(access), "has_demo": DatasetRepository.has_demo(access.id), "role_labels": ROLE_LABELS,
                "user_workspaces": WorkspaceRepository.for_user(g.user.id),
                "pending_invites": len(InvitationRepository.for_email(g.user.email)) if g.user.email_verified_at else 0,
                "email_unverified": g.user.email_verified_at is None, "email_delivers": email_service.delivers()}

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            f"script-src 'self'; connect-src 'self'{(' ' + app.config['API_BASE_URL']) if app.config.get('API_BASE_URL') else ''}; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        if request.endpoint != "static":
            resp.headers.setdefault("Cache-Control", "no-store")
        if app.config["ENV_NAME"] == "production":
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return _cors(resp)

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith("/api/"):
            return jsonify(error="Recurso não encontrado."), 404
        return render_template("error.html", code=404, message="Página não encontrada."), 404

    @app.errorhandler(413)
    def too_large(e):
        mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return jsonify(error=f"Arquivo maior que o limite de {mb} MB."), 413

    @app.errorhandler(400)
    def bad_request(e):
        if request.path.startswith("/api/"):
            return jsonify(error=getattr(e, "description", "Requisição inválida.")), 400
        return e

    @app.errorhandler(CSRFError)
    def csrf_error(e):
        """A proteção CSRF roda antes de load_user. Sem sessão válida, o que falta é entrar de novo."""
        blocked = load_user()
        if blocked:
            return blocked
        api, form_page = request.path.startswith("/api/"), request.endpoint in CSRF_FORM_PAGES
        if g.user is None:
            if api:
                return jsonify(error="Sua sessão terminou. Entre de novo para continuar."), 401
            if request.endpoint == "auth.logout":
                return redirect(url_for("auth.login"))
            flash("A página expirou. Tente de novo." if form_page else
                  "Sua sessão terminou e a última alteração não foi salva. Entre de novo para continuar.", "error")
            if request.endpoint == "auth.guest":     # só aceita POST; o botão fica na tela de login
                return redirect(url_for("auth.login"))
            return redirect(request.full_path.rstrip("?")) if form_page else login_redirect()
        if form_page:                            # já entrou (clique duplo ou outra aba): segue para o app
            return redirect(url_for("dashboard.overview"))
        message = "Esta página ficou desatualizada. Recarregue e tente de novo."
        if api:
            return jsonify(error=message), 400
        return render_template("error.html", code=400, message=message), 400

    @app.errorhandler(429)
    def too_many(e):
        # Há limites por minuto e por hora. O reset_at da biblioteca vem com 1 segundo a mais.
        limit = limiter.current_limit
        minutes = max(1, math.ceil((limit.reset_at - 1 - time.time()) / 60)) if limit else 1
        message = f"Muitas tentativas. Aguarde {'um minuto' if minutes == 1 else f'{minutes} minutos'} e tente de novo."
        if request.path.startswith("/api/"):
            return jsonify(error=message), 429
        return render_template("error.html", code=429, message=message), 429

    @app.errorhandler(Exception)
    def unhandled(e):
        """Qualquer erro não tratado: registra com o identificador da requisição e responde sem detalhes internos."""
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            if request.path.startswith("/api/") and e.code not in (400, 404, 413, 429):
                return jsonify(error=e.description or e.name, code=e.name.lower().replace(" ", "_")), e.code
            return e
        import logging
        try:
            from database.connection import get_session
            get_session().rollback()          # sessão limpa para responder e registrar o erro
        except Exception:
            pass
        logging.getLogger("adhub.error").exception("Erro não tratado em %s %s", request.method, request.path,
                                                   extra={"request_id": g.get("request_id"), "event": "error"})
        return server_error(e)

    @app.errorhandler(500)
    def server_error(e):
        if request.path.startswith("/api/"):
            return jsonify(error="Erro interno. Se continuar, informe este código ao suporte.",
                           request_id=g.get("request_id")), 500
        return render_template("error.html", code=500, message="Algo deu errado do nosso lado."), 500

    @app.cli.command("create-user")
    @click.option("--email", required=True)
    @click.option("--name", required=True)
    @click.option("--company", default="", help="Empresa (opcional, só para exibição).")
    @click.option("--org", "company_legacy", default=None, hidden=True)
    @click.password_option(confirmation_prompt=True)
    def create_user_cmd(email, name, company, company_legacy, password):
        """Cria um usuário com o workspace pessoal (a senha é pedida de forma interativa)."""
        from services.auth_service import create_user
        try:
            u = create_user(email, name, password, company or company_legacy, verified=True)
        except ValueError as exc:
            # Não derruba o servidor: o app sobe sem a conta de demonstração e o motivo fica no log.
            click.echo(f"Conta de demonstração não criada: {exc} (ajuste DEMO_PASSWORD e reinicie).", err=True)
            return
        click.echo(f"Usuário {u.email} criado, com o workspace pessoal.")

    @app.cli.command("seed-demo")
    def seed_demo_cmd():
        """Cria a conta de demonstração (DEMO_EMAIL / DEMO_PASSWORD) com a base de demonstração carregada.

        Pensado para hospedagem gratuita com disco temporário (ex.: Render Free), onde o banco SQLite
        some a cada reinício: o comando roda no build e a subida copia o banco pronto (scripts/render_*.sh). Se a conta já
        existe, não faz nada. Sem as duas variáveis, também não faz nada. Se a senha não passar
        nas regras (mínimo de 10 caracteres), avisa no log e deixa o servidor subir mesmo assim.
        """
        import os
        from flask import g as flask_g
        from sqlalchemy import select
        from database.connection import get_session
        from database.models import Workspace
        from database.rls import refresh as rls_refresh
        from database.repositories import UserRepository as Users
        from services.auth_service import create_user
        from services.import_service import import_demo
        email, password = os.getenv("DEMO_EMAIL"), os.getenv("DEMO_PASSWORD")
        if not email or not password:
            click.echo("DEMO_EMAIL e DEMO_PASSWORD não definidos: nada a fazer.")
            return
        if Users.by_email(email):
            click.echo(f"Conta de demonstração {email} já existe.")
            return
        try:
            user = create_user(email, os.getenv("DEMO_NAME", "Conta de demonstração"), password,
                               "Loja Exemplo (fictícia)", verified=True)
        except ValueError as exc:
            # Não derruba o servidor: o app sobe sem a conta de demonstração e o motivo fica no log.
            click.echo(f"Conta de demonstração não criada: {exc} (ajuste DEMO_PASSWORD e reinicie).", err=True)
            return
        ws_id = get_session().execute(select(Workspace.id).where(
            Workspace.owner_id == user.id, Workspace.kind == "personal")).scalar_one()
        flask_g.rls_user_id = user.id
        rls_refresh(get_session())
        ds = import_demo(workspace_id=ws_id, user_id=user.id, storage=app.extensions["adhub_storage"])
        click.echo(f"Conta de demonstração {email} criada com {ds.rows_imported} linhas de dados.")
        _warm_demo_cache(ws_id)

    def _warm_demo_cache(ws_id):
        """Calcula antes de abrir o servidor o que as primeiras telas pedem (alertas e modelos).

        No plano gratuito (0,1 CPU) esse cálculo leva dezenas de segundos; feito aqui, o primeiro
        visitante encontra o resultado pronto no cache em vez de esperar com a tela carregando."""
        from ai import context as agent_context
        from database.repositories import CampaignRepository
        from services import alert_service, ml_service, recommendation_service
        from services.filters import FilterSpec
        steps = [("alertas", lambda: alert_service.refresh(ws_id, force=True)),
                 ("previsão", lambda: ml_service.forecast(ws_id, FilterSpec())),
                 ("classificação", lambda: ml_service.classify(ws_id, FilterSpec())),
                 ("anomalias", lambda: ml_service.anomalies(ws_id, FilterSpec())),
                 ("recomendações", lambda: recommendation_service.insights(ws_id, FilterSpec())),
                 ("agente", lambda: agent_context.build(ws_id, FilterSpec()))]
        # Cada filtro roda os modelos de novo, e o agente recebe o filtro da tela: o contexto dele já inclui as recomendações.
        for name in CampaignRepository.filter_options(ws_id)["platform"]:
            steps.append((f"filtro {name}", lambda spec=FilterSpec(platform=(name,)): agent_context.build(ws_id, spec)))
        for name, run in steps:
            started = time.monotonic()
            try:
                run()
                click.echo(f"Cache pronto: {name} ({time.monotonic() - started:.1f} s)")
            except Exception as exc:  # o cache é só um atalho: se falhar, a tela calcula na hora
                from database.connection import get_session
                get_session().rollback()
                click.echo(f"Cache não preparado ({name}): {exc}", err=True)

    @app.cli.command("reset-db")
    @click.option("--yes", is_flag=True, help="Confirma sem perguntar.")
    def reset_db_cmd(yes):
        """APAGA todas as tabelas e recria o esquema (só desenvolvimento)."""
        if app.config["ENV_NAME"] == "production":
            raise click.ClickException("Não disponível em produção.")
        if not yes:
            click.confirm("Isto apaga TODOS os dados do banco de desenvolvimento. Continuar?", abort=True)
        from database.connection import get_engine, upgrade
        from database.rls import apply_policies, drop_all_tables
        drop_all_tables(get_engine())
        upgrade(get_engine())
        apply_policies(get_engine())
        click.echo("Banco recriado. Crie um usuário com: flask create-user")

    @app.cli.command("agent-check")
    def agent_check_cmd():
        """Testa a conexão com o provedor de IA generativa (não envia dados de nenhum workspace)."""
        from ai import llm_service
        r = llm_service.check_connection()
        if r["ok"]:
            click.echo(f"OK: {r['provider']} · modelo {r['model']} respondeu: {r['reply']!r}")
        else:
            click.echo(f"FALHOU: {r.get('provider') or ''} {r.get('model') or ''} {r['message']}".strip())
            raise SystemExit(1)

    @app.cli.command("alerts-run")
    def alerts_run_cmd():
        """Reavalia os alertas de todos os workspaces (para agendar, ex.: a cada hora)."""
        from services.scheduler import run_alerts
        click.echo(f"Alertas reavaliados. Novos: {run_alerts()}.")

    def select_ws():
        from sqlalchemy import select
        from database.models import Workspace
        return select(Workspace.id, Workspace.owner_id).order_by(Workspace.id)

    @app.cli.command("notifications-send")
    def notifications_send_cmd():
        """Envia os resumos por e-mail vencidos (agendar a cada hora)."""
        from services import notification_service
        st = notification_service.run_digests()  # mesma rotina do agendador interno
        click.echo(f"Resumos: {st['emails']} e-mail(s); aceitos/registrados {st['accepted']}; falhas {st['failed']}.")

    @app.cli.command("migrate")
    def migrate_cmd():
        """Aplica as migrações pendentes do banco (seguro: não apaga dados)."""
        from database.connection import get_engine, upgrade
        upgrade(get_engine())
        app.extensions.pop("schema_error", None)
        click.echo("Banco atualizado para a versão mais recente.")

    @app.cli.command("reset-password")
    @click.option("--email", required=True)
    @click.password_option(confirmation_prompt=True)
    def reset_password_cmd(email, password):
        """Redefine a senha de um usuário (uso do administrador do servidor)."""
        from database.connection import get_session
        from database.repositories import AuditRepository, UserRepository
        from services.auth_service import MIN_PASSWORD_LEN, hash_password
        user = UserRepository.by_email(email)
        if user is None:
            raise click.ClickException("Usuário não encontrado.")
        if len(password) < MIN_PASSWORD_LEN:
            raise click.ClickException(f"A senha deve ter ao menos {MIN_PASSWORD_LEN} caracteres.")
        user.password_hash = hash_password(password)
        get_session().commit()
        AuditRepository.log("password_reset_cli", None, user.id)
        click.echo(f"Senha de {user.email} redefinida.")

    if app.config.get("INTERNAL_SCHEDULER"):
        from services import scheduler
        scheduler.start(app)
    return app


if __name__ == "__main__":
    create_app().run()

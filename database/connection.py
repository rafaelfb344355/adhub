from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


_session_factory: scoped_session | None = None
_engine = None


def init_db(app) -> None:
    """Cria engine/sessão e registra o encerramento da sessão por requisição."""
    global _session_factory, _engine
    url = app.config["SQLALCHEMY_DATABASE_URI"]
    kwargs = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs = {"connect_args": {"check_same_thread": False}}
        if ":memory:" in url:
            kwargs["poolclass"] = StaticPool
        else:   # ex.: sqlite:////home/data/adhub.db no Azure: cria a pasta se ainda não existir
            import os
            from sqlalchemy.engine import make_url
            db_file = make_url(url).database
            if db_file and os.path.dirname(db_file):
                os.makedirs(os.path.dirname(os.path.abspath(db_file)), exist_ok=True)
    _engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        from sqlalchemy import event

        @event.listens_for(_engine, "connect")
        def _fk_on(dbapi_conn, _):  # SQLite só respeita ON DELETE CASCADE com isto
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
    _session_factory = scoped_session(sessionmaker(bind=_engine, expire_on_commit=False))

    from database import models  # noqa: F401  (registra as tabelas no metadata)
    try:
        _check_legacy_schema(_engine)
    except LegacySchemaError as exc:
        # O app sobe (para 'flask reset-db' funcionar), mas as páginas mostram o aviso.
        app.extensions["schema_error"] = str(exc)
    else:
        if app.config.get("AUTO_MIGRATE", True):
            upgrade(_engine)                      # migrações Alembic (cria ou atualiza o esquema)
        else:
            Base.metadata.create_all(_engine)     # testes: banco em memória, sem histórico de migração
        from database.rls import apply_policies
        if app.config.get("RLS_ENABLED", True):
            apply_policies(_engine)
    from database.rls import install_hooks
    install_hooks(_engine, _session_factory.session_factory)

    @app.teardown_appcontext
    def _remove_session(exc=None):
        _session_factory.remove()


class LegacySchemaError(RuntimeError):
    pass


MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def alembic_config():
    from alembic.config import Config
    cfg = Config(str(MIGRATIONS.parent / "alembic.ini"))
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def upgrade(engine, revision: str = "head") -> None:
    from alembic import command
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, revision)


def _check_legacy_schema(engine) -> None:
    """Bancos criados antes das migrações (sem a tabela alembic_version) não são atualizáveis."""
    from sqlalchemy import inspect
    tables = set(inspect(engine).get_table_names())
    if tables and "alembic_version" not in tables:
        raise LegacySchemaError(
            "Este banco foi criado por uma versão anterior do AdHub, antes das migrações. "
            "Em desenvolvimento, apague o arquivo adhub_dev.db (ou rode 'flask reset-db --yes') e crie o usuário de novo. "
            "A partir desta versão, as próximas mudanças de estrutura serão aplicadas sem apagar dados.")


def get_engine():
    return _engine


def get_session():
    if _session_factory is None:
        raise RuntimeError("init_db() não foi chamado.")
    return _session_factory()

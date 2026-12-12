"""Ambiente do Alembic. Usa a conexão passada pelo app (init_db) ou, pela linha de
comando, o DATABASE_URL da configuração (variável de ambiente ou Key Vault)."""
from alembic import context
from sqlalchemy import create_engine

from database.connection import Base
from database import models  # noqa: F401  (registra as tabelas)

config = context.config
target_metadata = Base.metadata


def _run(connection):
    context.configure(connection=connection, target_metadata=target_metadata,
                      render_as_batch=connection.dialect.name == "sqlite",   # SQLite não tem ALTER completo
                      compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline():
    from config import get_config
    context.configure(url=get_config().SQLALCHEMY_DATABASE_URI, target_metadata=target_metadata,
                      literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    from dotenv import load_dotenv
    load_dotenv()
    from config import get_config
    engine = create_engine(get_config().SQLALCHEMY_DATABASE_URI)
    with engine.begin() as conn:
        _run(conn)
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

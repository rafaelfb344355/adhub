"""Row-Level Security no PostgreSQL: segunda barreira de isolamento.

A primeira barreira é a aplicação (repositórios filtram por workspace_id e a
autorização confere a participação). Esta camada garante, dentro do próprio
banco, que mesmo uma consulta sem filtro só enxergue linhas dos workspaces
dos quais o usuário autenticado é membro:

  - a cada transação, a aplicação grava o usuário em app.user_id
    (set_config(..., is_local => true): vale só para a transação);
  - cada tabela de dados tem a política:
        workspace_id IN (SELECT workspace_id FROM workspace_members
                         WHERE user_id = app.user_id)
    para leitura (USING) e escrita (WITH CHECK);
  - FORCE ROW LEVEL SECURITY aplica a política também ao dono das tabelas.

Sem usuário na transação (ex.: tela de login), as tabelas de dados retornam
vazio. Importante: o app NÃO pode conectar como superusuário nem como papel
com BYPASSRLS (superusuários ignoram RLS). Em SQLite nada disto se aplica.
"""
from __future__ import annotations

from sqlalchemy import event, text

from database.models import TENANT_TABLES

POLICY = "workspace_isolation"
MEMBERSHIP = ("workspace_id IN (SELECT wm.workspace_id FROM workspace_members wm "
              "WHERE wm.user_id = NULLIF(current_setting('app.user_id', true), '')::integer)")


def is_postgres(engine) -> bool:
    return engine.dialect.name == "postgresql"


def apply_policies(engine) -> None:
    """Idempotente: (re)cria as políticas em todas as tabelas de dados."""
    if not is_postgres(engine):
        return
    with engine.begin() as conn:
        for t in TENANT_TABLES:
            conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
            conn.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
            conn.execute(text(f"DROP POLICY IF EXISTS {POLICY} ON {t}"))
            conn.execute(text(f"CREATE POLICY {POLICY} ON {t} USING ({MEMBERSHIP}) WITH CHECK ({MEMBERSHIP})"))


def current_user_id():
    try:
        from flask import g, has_app_context
        if has_app_context():
            override = g.get("rls_user_id")
            if override is not None:
                return override
            uid = g.get("user_id_cached")       # id guardado ao carregar o usuário: ler user.id depois
            if uid is not None:                  # de um rollback recarregaria o objeto dentro deste gancho
                return uid
            user = g.get("user")
            return user.id if user is not None else None
    except RuntimeError:
        return None
    return None


def install_hooks(engine, session_factory) -> None:
    """Grava o usuário da requisição em cada transação (só PostgreSQL)."""
    if not is_postgres(engine):
        return

    @event.listens_for(session_factory, "after_begin")
    def _set_user(session, transaction, connection):
        uid = current_user_id()
        connection.exec_driver_sql("SELECT set_config('app.user_id', %s, true)", ("" if uid is None else str(uid),))


def refresh(session) -> None:
    """Regrava o usuário na transação em andamento (usado logo após identificar o usuário,
    porque a consulta que carrega o usuário já abriu a transação sem ele)."""
    bind = session.get_bind()
    if not is_postgres(bind):
        return
    uid = current_user_id()
    session.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": "" if uid is None else str(uid)})


def drop_policies(engine) -> None:
    """Remove as políticas (necessário antes de apagar tabelas: elas dependem de workspace_members)."""
    if not is_postgres(engine):
        return
    with engine.begin() as conn:
        for t in TENANT_TABLES:
            conn.execute(text(f"DROP POLICY IF EXISTS {POLICY} ON {t}"))


def drop_all_tables(engine) -> None:
    from sqlalchemy import MetaData, inspect
    if is_postgres(engine):
        existing = set(inspect(engine).get_table_names())
        with engine.begin() as conn:
            for t in TENANT_TABLES:
                if t in existing:
                    conn.execute(text(f"DROP POLICY IF EXISTS {POLICY} ON {t}"))
    md = MetaData()
    md.reflect(bind=engine)
    md.drop_all(bind=engine)

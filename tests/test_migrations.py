"""Migrações Alembic: o esquema criado pelas migrações é igual ao dos modelos."""
import os

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from app import create_app
from database.connection import Base, upgrade

PG_URL = os.getenv("ADHUB_TEST_DATABASE_URL")


def _diff(engine):
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        return compare_metadata(ctx, Base.metadata)


def test_fresh_database_is_migrated_and_matches_models(tmp_path):
    url = f"sqlite:///{tmp_path / 'novo.db'}"
    app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": url, "AUTO_MIGRATE": True})
    assert "schema_error" not in app.extensions
    eng = create_engine(url)
    with eng.connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0004"
    assert _diff(eng) == []
    create_app("testing", {"SQLALCHEMY_DATABASE_URI": url, "AUTO_MIGRATE": True})   # segunda subida: nada a fazer
    eng.dispose()


def test_database_from_before_migrations_is_flagged(tmp_path):
    url = f"sqlite:///{tmp_path / 'antigo.db'}"
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
    app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": url, "AUTO_MIGRATE": True})
    assert "antes das migrações" in app.extensions["schema_error"]
    r = app.test_client().get("/login")
    assert r.status_code == 500 and "reset-db" in r.get_data(as_text=True)


def test_downgrade_and_upgrade_again(tmp_path):
    from alembic import command
    from database.connection import alembic_config
    url = f"sqlite:///{tmp_path / 'ida_volta.db'}"
    eng = create_engine(url)
    upgrade(eng)
    cfg = alembic_config()
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "base")
    assert set(inspect(eng).get_table_names()) <= {"alembic_version"}
    upgrade(eng)
    assert _diff(eng) == []


@pytest.mark.skipif(not PG_URL, reason="defina ADHUB_TEST_DATABASE_URL para testar no PostgreSQL")
def test_postgres_migration_creates_rls_policies():
    from database.rls import drop_all_tables
    eng = create_engine(PG_URL)
    drop_all_tables(eng)
    upgrade(eng)
    assert _diff(eng) == []
    with eng.connect() as c:
        n = c.execute(text("SELECT count(*) FROM pg_policies WHERE policyname = 'workspace_isolation'")).scalar()
        forced = c.execute(text("SELECT count(*) FROM pg_class WHERE relforcerowsecurity AND relname IN "
                                "('datasets','goals','exchange_rates','custom_platforms','platform_aliases')")).scalar()
    assert n == 15 and forced == 5
    drop_all_tables(eng)
    eng.dispose()

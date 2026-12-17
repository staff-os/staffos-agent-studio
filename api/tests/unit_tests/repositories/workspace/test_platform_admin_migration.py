import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_migration_grants_only_initial_owner_and_downgrades() -> None:
    path = Path(__file__).parents[4] / "migrations/versions/c20a1200a001_add_platform_workspace_admin.py"
    spec = importlib.util.spec_from_file_location("platform_admin_migration", path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE accounts (id TEXT PRIMARY KEY, created_at TEXT, status TEXT)"))
        connection.execute(sa.text("CREATE TABLE tenant_account_joins (account_id TEXT, role TEXT)"))
        connection.execute(sa.text("CREATE TABLE dify_setups (version TEXT)"))
        connection.execute(sa.text("INSERT INTO dify_setups VALUES ('1.20.0')"))
        connection.execute(
            sa.text("INSERT INTO accounts VALUES ('root', '2020-01-01', 'active'), ('owner', '2021-01-01', 'active')")
        )
        connection.execute(sa.text("INSERT INTO tenant_account_joins VALUES ('root', 'owner'), ('owner', 'owner')"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            rows = dict(connection.execute(sa.text("SELECT id, is_platform_admin FROM accounts")).all())
            assert rows == {"root": 1, "owner": 0}
            migration.downgrade()
        assert "is_platform_admin" not in {column["name"] for column in sa.inspect(connection).get_columns("accounts")}
    engine.dispose()

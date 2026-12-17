"""Physical names shared by StaffOS models and their schema migrations."""

from sqlalchemy import inspect
from sqlalchemy.engine import Connection

from configs import dify_config


def staffos_db_name(suffix: str) -> str:
    """Qualify a code-defined identifier with the installation's validated database namespace."""
    return f"{dify_config.STAFFOS_DB_NAMESPACE}_{suffix}"


def verify_staffos_db_namespace(connection: Connection) -> None:
    """Abort an online migration if the existing managed-session tables use a different prefix."""
    tables = set(inspect(connection).get_table_names())
    session_suffix = "_managed_sessions"
    existing_namespaces = {
        table.removesuffix(session_suffix)
        for table in tables
        if table.endswith(session_suffix)
        and f"{table.removesuffix(session_suffix)}_managed_session_turns" in tables
        and f"{table.removesuffix(session_suffix)}_managed_session_events" in tables
    }
    if existing_namespaces and dify_config.STAFFOS_DB_NAMESPACE not in existing_namespaces:
        raise RuntimeError("Set STAFFOS_DB_NAMESPACE to the existing StaffOS table prefix before running migrations.")

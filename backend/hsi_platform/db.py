from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_engine_url: str | None = None


def _make_engine(url: str) -> Engine:
    kwargs: dict = {"pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, connection_record):  # noqa: ANN001
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

    return engine


def configure_database(url: str | None = None) -> Engine:
    global _engine, _session_factory, _engine_url
    url = url or get_settings().database_url
    if _engine is not None and _engine_url == url:
        return _engine
    if _engine is not None:
        _engine.dispose()
    _engine = _make_engine(url)
    _session_factory = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    _engine_url = url
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        configure_database()
    assert _engine is not None
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _session_factory is None:
        configure_database()
    assert _session_factory is not None
    return _session_factory


def init_db(url: str | None = None) -> Engine:
    engine = configure_database(url)
    # Import models so that metadata is populated.
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_sqlite_columns(engine)
    return engine


def _ensure_sqlite_columns(engine: Engine) -> None:
    """Additive migrations for existing local SQLite databases."""
    if engine.url.get_backend_name() != "sqlite":
        return
    with engine.begin() as connection:
        columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(runs)")
        }
        if "tmux_session" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE runs ADD COLUMN tmux_session VARCHAR(128)"
            )
        if "owner_id" not in columns:
            connection.exec_driver_sql("ALTER TABLE runs ADD COLUMN owner_id INTEGER")
        dataset_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(datasets)")
        }
        if "owner_id" not in dataset_columns:
            connection.exec_driver_sql("ALTER TABLE datasets ADD COLUMN owner_id INTEGER")
        if "deleted_at" not in dataset_columns:
            connection.exec_driver_sql("ALTER TABLE datasets ADD COLUMN deleted_at DATETIME")
        model_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(models)")
        }
        if "base_model" not in model_columns:
            connection.exec_driver_sql(
                "ALTER TABLE models ADD COLUMN base_model VARCHAR(256) DEFAULT ''"
            )
        if "variant_label" not in model_columns:
            connection.exec_driver_sql(
                "ALTER TABLE models ADD COLUMN variant_label VARCHAR(128) DEFAULT ''"
            )
        if "code_availability" not in model_columns:
            connection.exec_driver_sql(
                "ALTER TABLE models ADD COLUMN code_availability VARCHAR(32) DEFAULT 'reproduction'"
            )
        if "deleted_at" not in model_columns:
            connection.exec_driver_sql("ALTER TABLE models ADD COLUMN deleted_at DATETIME")
        paper_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(papers)")
        }
        if paper_columns and "partition" not in paper_columns:
            connection.exec_driver_sql(
                "ALTER TABLE papers ADD COLUMN partition VARCHAR(16) DEFAULT ''"
            )
        content_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(paper_contents)")
        }
        if content_columns and "text_hash" not in content_columns:
            connection.exec_driver_sql(
                "ALTER TABLE paper_contents ADD COLUMN text_hash VARCHAR(64) DEFAULT ''"
            )
        if content_columns:
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_paper_contents_text_hash ON paper_contents(text_hash)"
            )
        agent_task_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(agent_tasks)")
        }
        agent_task_additions = {
            "attempts": "INTEGER DEFAULT 0",
            "dedupe_key": "VARCHAR(256) DEFAULT ''",
            "claimed_at": "DATETIME",
            "started_at": "DATETIME",
            "finished_at": "DATETIME",
        }
        for column, definition in agent_task_additions.items():
            if agent_task_columns and column not in agent_task_columns:
                connection.exec_driver_sql(
                    f"ALTER TABLE agent_tasks ADD COLUMN {column} {definition}"
                )
        if agent_task_columns:
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_agent_tasks_dedupe_key ON agent_tasks(dedupe_key)"
            )
        audit_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(audit_events)")
        }
        audit_additions = {
            "actor_id": "INTEGER",
            "actor_username": "VARCHAR(128) DEFAULT ''",
            "actor_role": "VARCHAR(32) DEFAULT ''",
            "method": "VARCHAR(12) DEFAULT ''",
            "path": "VARCHAR(512) DEFAULT ''",
            "status_code": "INTEGER",
            "ip_address": "VARCHAR(64) DEFAULT ''",
            "user_agent": "VARCHAR(512) DEFAULT ''",
            "duration_ms": "INTEGER",
            "detail": "TEXT DEFAULT ''",
        }
        for column, definition in audit_additions.items():
            if column not in audit_columns:
                connection.exec_driver_sql(
                    f"ALTER TABLE audit_events ADD COLUMN {column} {definition}"
                )
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_audit_events_created_at ON audit_events(created_at)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_audit_events_actor_id ON audit_events(actor_id)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_audit_events_actor_username ON audit_events(actor_username)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_audit_events_method ON audit_events(method)"
        )


def reset_database_state() -> None:
    global _engine, _session_factory, _engine_url
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _engine_url = None


@contextmanager
def session_scope() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()

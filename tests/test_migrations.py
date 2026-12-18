from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from hsi_platform import models  # noqa: F401
from hsi_platform.db import (
    Base,
    get_engine,
    get_session_factory,
    init_db,
    reset_database_state,
)
from hsi_platform.models import User

ROOT = Path(__file__).resolve().parents[1]
LATEST_REVISION = "0005"


def _alembic_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    config.attributes["configure_logging"] = False
    return config


def _table_names(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _assert_schema_matches_metadata(url: str) -> None:
    engine = create_engine(url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        expected_tables = set(Base.metadata.tables)
        assert expected_tables
        assert "alembic_version" in tables
        assert tables == expected_tables | {"alembic_version"}
        for name, table in Base.metadata.tables.items():
            expected_columns = {column.name for column in table.columns}
            actual_columns = {column["name"] for column in inspector.get_columns(name)}
            assert actual_columns == expected_columns, f"columns differ for {name}"
            expected_indexes = {index.name for index in table.indexes}
            actual_indexes = {index["name"] for index in inspector.get_indexes(name)}
            assert actual_indexes == expected_indexes, f"indexes differ for {name}"
        with engine.connect() as connection:
            versions = [
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                )
            ]
        assert versions == [LATEST_REVISION]
    finally:
        engine.dispose()


def test_alembic_upgrade_matches_metadata_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    url = f"sqlite:///{tmp_path / 'migrate.db'}"
    config = _alembic_config(url)

    command.upgrade(config, "head")
    # Re-running upgrade at head must be a no-op.
    command.upgrade(config, "head")

    _assert_schema_matches_metadata(url)


def test_alembic_downgrade_base_and_reupgrade(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    url = f"sqlite:///{tmp_path / 'roundtrip.db'}"
    config = _alembic_config(url)

    command.upgrade(config, "head")
    command.downgrade(config, "base")
    remaining = _table_names(url)
    assert not (remaining & set(Base.metadata.tables))
    assert remaining <= {"alembic_version"}

    command.upgrade(config, "head")
    _assert_schema_matches_metadata(url)


def test_init_db_stamps_legacy_database(tmp_path):
    db_path = tmp_path / "legacy.db"
    url = f"sqlite:///{db_path}"
    legacy_engine = create_engine(url)
    try:
        Base.metadata.create_all(legacy_engine)
        with legacy_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE legacy_extra (id INTEGER PRIMARY KEY, note TEXT)"
            )
            connection.exec_driver_sql(
                "INSERT INTO legacy_extra (id, note) VALUES (1, 'keep')"
            )
            connection.exec_driver_sql(
                "CREATE TABLE agent_sessions (id INTEGER PRIMARY KEY)"
            )
            connection.exec_driver_sql(
                "INSERT INTO users "
                "(id, username, display_name, password_hash, role, is_active, created_at) "
                "VALUES (1, 'legacy', 'Legacy', 'x', 'admin', 1, '2025-01-01 00:00:00')"
            )
            # Simulate an old database that predates a manually-added column.
            connection.exec_driver_sql("ALTER TABLE runs DROP COLUMN tmux_session")
    finally:
        legacy_engine.dispose()

    try:
        init_db(url)
        engine = get_engine()
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert set(Base.metadata.tables) <= tables
        assert "alembic_version" in tables
        assert "legacy_extra" in tables
        assert "agent_sessions" in tables

        with engine.connect() as connection:
            versions = [
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                )
            ]
            note = connection.exec_driver_sql(
                "SELECT note FROM legacy_extra WHERE id = 1"
            ).scalar()
        assert versions == [LATEST_REVISION]
        assert note == "keep"
        assert "tmux_session" in {c["name"] for c in inspector.get_columns("runs")}

        session = get_session_factory()()
        try:
            user = session.get(User, 1)
            assert user is not None
            assert user.username == "legacy"
        finally:
            session.close()
    finally:
        reset_database_state()


def test_isolated_platform_fixture_initializes_schema(isolated_platform):
    engine = get_engine()
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert set(Base.metadata.tables) | {"alembic_version"} <= tables
    with engine.connect() as connection:
        versions = [
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            )
        ]
    assert versions == [LATEST_REVISION]


def test_init_db_accepts_percent_encoded_sqlite_path(tmp_path):
    db_dir = tmp_path / "space%20dir"
    db_dir.mkdir()
    db_path = db_dir / "migrate%20test.db"
    url = f"sqlite:///{db_path}"
    try:
        init_db(url)
        engine = get_engine()
        tables = set(inspect(engine).get_table_names())
        assert set(Base.metadata.tables) | {"alembic_version"} <= tables
        with engine.connect() as connection:
            versions = [
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                )
            ]
        assert versions == [LATEST_REVISION]
    finally:
        reset_database_state()


def test_alembic_config_escapes_options_and_keeps_password_out_of_config():
    from sqlalchemy.engine import URL

    from hsi_platform import db as db_module

    malformed = "postgresql://alice:s3cr%20et@db.invalid/hsi"
    config = db_module._alembic_config(malformed)
    # ConfigParser interpolation used to raise ValueError (including the
    # plaintext URL) for "%20" in the password.
    assert config.attributes["database_url"] == malformed
    assert "s3cr" not in (config.get_main_option("sqlalchemy.url") or "")
    assert "s3cr" not in (config.get_main_option("script_location") or "")

    # Internal online callers pass an already-redacted URL because migrations
    # run on an existing connection.
    url = URL.create(
        "postgresql",
        username="alice",
        password="s3cr%20et",
        host="db.invalid",
        database="hsi",
    )
    assert "s3cr" not in db_module._alembic_engine_url(type("E", (), {"url": url})())


def test_alembic_upgrade_config_hides_password_without_connecting(monkeypatch):
    from types import SimpleNamespace

    from sqlalchemy.engine import URL

    import alembic.command
    from hsi_platform import db as db_module

    captured = {}

    def fake_upgrade(config, revision):
        captured["config"] = config
        captured["revision"] = revision

    monkeypatch.setattr(alembic.command, "upgrade", fake_upgrade)

    url = URL.create(
        "postgresql",
        username="alice",
        password="topsecret",
        host="db.invalid",
        database="hsi",
    )

    class DummyEngine:
        def __init__(self):
            self.url = url

        def begin(self):
            return _DummyContext()

    class _DummyContext:
        def __enter__(self):
            return SimpleNamespace()

        def __exit__(self, exc_type, exc, tb):
            return False

    db_module._alembic_upgrade(DummyEngine())
    config = captured["config"]
    assert captured["revision"] == "head"
    assert "topsecret" not in str(config.attributes["database_url"])
    assert "topsecret" not in (config.get_main_option("sqlalchemy.url") or "")


def _assert_all_metadata_indexes_present(engine):
    inspector = inspect(engine)
    for name, table in Base.metadata.tables.items():
        actual = {index["name"] for index in inspector.get_indexes(name)}
        expected = {index.name for index in table.indexes}
        assert expected <= actual, f"missing indexes for {name}: {expected - actual}"


def test_init_db_legacy_restores_missing_indexes_and_preserves_data(tmp_path):
    db_path = tmp_path / "legacy-indexes.db"
    url = f"sqlite:///{db_path}"
    legacy_engine = create_engine(url)
    try:
        Base.metadata.create_all(legacy_engine)
        with legacy_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE legacy_extra (id INTEGER PRIMARY KEY, note TEXT)"
            )
            connection.exec_driver_sql(
                "INSERT INTO legacy_extra (id, note) VALUES (1, 'keep')"
            )
            connection.exec_driver_sql(
                "INSERT INTO users "
                "(id, username, display_name, password_hash, role, is_active, created_at) "
                "VALUES (7, 'olduser', 'Old User', 'x', 'admin', 1, '2025-01-01 00:00:00')"
            )
            connection.exec_driver_sql("DROP INDEX ix_datasets_owner_id")
            connection.exec_driver_sql("DROP INDEX ix_runs_owner_id")
            connection.exec_driver_sql("DROP INDEX ix_papers_partition")
            connection.exec_driver_sql("DROP INDEX ix_datasets_slug")
            connection.exec_driver_sql("DROP INDEX ix_runs_status_created")
    finally:
        legacy_engine.dispose()

    try:
        init_db(url)
        engine = get_engine()
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert set(Base.metadata.tables) <= tables
        assert {"alembic_version", "legacy_extra"} <= tables
        _assert_all_metadata_indexes_present(engine)
        indexes = {
            index["name"]: index
            for index in inspect(engine).get_indexes("datasets")
        }
        assert indexes["ix_datasets_slug"]["unique"]
        assert "ix_datasets_owner_id" in {
            index["name"] for index in inspect(engine).get_indexes("datasets")
        }
        assert "ix_runs_owner_id" in {
            index["name"] for index in inspect(engine).get_indexes("runs")
        }
        assert "ix_papers_partition" in {
            index["name"] for index in inspect(engine).get_indexes("papers")
        }
        with engine.connect() as connection:
            versions = [
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                )
            ]
            note = connection.exec_driver_sql(
                "SELECT note FROM legacy_extra WHERE id = 1"
            ).scalar()
            username = connection.exec_driver_sql(
                "SELECT username FROM users WHERE id = 7"
            ).scalar()
        assert versions == [LATEST_REVISION]
        assert note == "keep"
        assert username == "olduser"
    finally:
        reset_database_state()


def test_init_db_handles_empty_alembic_version_with_business_tables(tmp_path):
    db_path = tmp_path / "empty-version-legacy.db"
    url = f"sqlite:///{db_path}"
    legacy_engine = create_engine(url)
    try:
        Base.metadata.create_all(legacy_engine)
        with legacy_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE alembic_version "
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
            connection.exec_driver_sql("DROP INDEX ix_datasets_owner_id")
            connection.exec_driver_sql(
                "INSERT INTO users "
                "(id, username, display_name, password_hash, role, is_active, created_at) "
                "VALUES (3, 'emptyver', 'Empty Version', 'x', 'admin', 1, '2025-01-01 00:00:00')"
            )
    finally:
        legacy_engine.dispose()

    try:
        init_db(url)
        engine = get_engine()
        _assert_all_metadata_indexes_present(engine)
        with engine.connect() as connection:
            versions = [
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                )
            ]
            username = connection.exec_driver_sql(
                "SELECT username FROM users WHERE id = 3"
            ).scalar()
        assert versions == [LATEST_REVISION]
        assert username == "emptyver"
    finally:
        reset_database_state()


def test_init_db_handles_empty_alembic_version_without_business_tables(tmp_path):
    db_path = tmp_path / "empty-version-fresh.db"
    url = f"sqlite:///{db_path}"
    legacy_engine = create_engine(url)
    try:
        with legacy_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE alembic_version "
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
    finally:
        legacy_engine.dispose()

    try:
        init_db(url)
        _assert_schema_matches_metadata(url)
    finally:
        reset_database_state()

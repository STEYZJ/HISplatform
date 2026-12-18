"""auth mfa and oidc user columns

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-18 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    ("email", "ix_users_email"),
    ("oidc_subject", "ix_users_oidc_subject"),
    ("mfa_enabled", None),
    ("mfa_secret_encrypted", None),
    ("mfa_recovery_codes", None),
)


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(name: str) -> bool:
    return _inspector().has_table(name)


def _columns(table_name: str) -> set[str]:
    if not _has_table(table_name):
        return set()
    return {
        item["name"] for item in _inspector().get_columns(table_name) if item.get("name")
    }


def _indexes(table_name: str) -> set[str]:
    if not _has_table(table_name):
        return set()
    return {
        item["name"]
        for item in _inspector().get_indexes(table_name)
        if item.get("name")
    }


def _add_column_if_missing(table_name: str, column: sa.Column) -> None:
    if column.name in _columns(table_name):
        return
    op.add_column(table_name, column)


def _create_index_if_missing(table_name: str, index_name: str, columns: list[str]) -> None:
    if index_name in _indexes(table_name):
        return
    op.create_index(index_name, table_name, columns, unique=False)


def upgrade() -> None:
    # 旧库可能由 create_all 提前建出新列/索引，逐项探测保证幂等。
    _add_column_if_missing(
        "users",
        sa.Column("email", sa.String(length=255), nullable=False, server_default=""),
    )
    _add_column_if_missing(
        "users",
        sa.Column("oidc_subject", sa.String(length=255), nullable=False, server_default=""),
    )
    _add_column_if_missing(
        "users",
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    _add_column_if_missing(
        "users",
        sa.Column("mfa_secret_encrypted", sa.Text(), nullable=False, server_default=""),
    )
    _add_column_if_missing(
        "users",
        sa.Column("mfa_recovery_codes", sa.Text(), nullable=False, server_default="[]"),
    )
    _create_index_if_missing("users", "ix_users_email", ["email"])
    _create_index_if_missing("users", "ix_users_oidc_subject", ["oidc_subject"])


def downgrade() -> None:
    existing_indexes = _indexes("users")
    for _column_name, index_name in _COLUMNS:
        if index_name and index_name in existing_indexes:
            op.drop_index(index_name, table_name="users")
    existing_columns = _columns("users")
    for column_name, _index_name in reversed(_COLUMNS):
        if column_name in existing_columns:
            op.drop_column("users", column_name)

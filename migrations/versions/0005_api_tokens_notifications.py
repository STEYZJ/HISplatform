"""api tokens and user notification settings

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-18 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TOKEN_INDEXES = (
    ("ix_api_tokens_user_id", ["user_id"], False),
    ("ix_api_tokens_token_prefix", ["token_prefix"], False),
    ("ix_api_tokens_token_hash", ["token_hash"], True),
    ("ix_api_tokens_user_created", ["user_id", "created_at"], False),
)

_USER_COLUMNS = (
    ("notify_webhook_url", sa.String(length=512)),
    ("notify_email", sa.String(length=255)),
    ("notify_on_success", sa.Boolean()),
    ("notify_on_failure", sa.Boolean()),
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


def _create_index_if_missing(
    table_name: str, index_name: str, columns: list[str], unique: bool = False
) -> None:
    if not _has_table(table_name):
        return
    if index_name in _indexes(table_name):
        return
    op.create_index(index_name, table_name, columns, unique=unique)


def upgrade() -> None:
    # 旧库可能由 create_all 提前建出表/列/索引，逐项探测保证幂等。
    if not _has_table("api_tokens"):
        op.create_table(
            "api_tokens",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(length=128), nullable=False, server_default=""),
            sa.Column(
                "token_prefix", sa.String(length=24), nullable=False, server_default=""
            ),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column(
                "scopes", sa.String(length=128), nullable=False, server_default="read,write"
            ),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    for index_name, columns, unique in _TOKEN_INDEXES:
        _create_index_if_missing("api_tokens", index_name, columns, unique=unique)

    _add_column_if_missing(
        "users",
        sa.Column(
            "notify_webhook_url",
            sa.String(length=512),
            nullable=False,
            server_default="",
        ),
    )
    _add_column_if_missing(
        "users",
        sa.Column(
            "notify_email", sa.String(length=255), nullable=False, server_default=""
        ),
    )
    _add_column_if_missing(
        "users",
        sa.Column(
            "notify_on_success",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )
    _add_column_if_missing(
        "users",
        sa.Column(
            "notify_on_failure",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    if _has_table("api_tokens"):
        existing_indexes = _indexes("api_tokens")
        for index_name, _columns_list, _unique in reversed(_TOKEN_INDEXES):
            if index_name in existing_indexes:
                op.drop_index(index_name, table_name="api_tokens")
        op.drop_table("api_tokens")
    existing_columns = _columns("users")
    for column_name, _column_type in reversed(_USER_COLUMNS):
        if column_name in existing_columns:
            op.drop_column("users", column_name)

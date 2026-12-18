"""personal agent chat sessions and messages

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(name: str) -> bool:
    return _inspector().has_table(name)


def _has_index(table_name: str, index_name: str) -> bool:
    inspector = _inspector()
    if not inspector.has_table(table_name):
        return False
    return index_name in {
        item.get("name") for item in inspector.get_indexes(table_name) if item.get("name")
    }


def _ensure_index(
    table_name: str,
    index_name: str,
    columns: list[str],
    *,
    unique: bool = False,
) -> None:
    """幂等地补建索引（兼容 create_all 已提前建表的旧库）。"""
    if not _has_table(table_name) or _has_index(table_name, index_name):
        return
    op.create_index(index_name, table_name, columns, unique=unique)


def upgrade() -> None:
    # 旧库可能通过 Base.metadata.create_all 已经建过这两张表，因此先探测。
    if not _has_table("agent_chat_sessions"):
        op.create_table(
            "agent_chat_sessions",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("title", sa.String(length=256), nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("model", sa.String(length=128), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    _ensure_index("agent_chat_sessions", "ix_agent_chat_sessions_user_id", ["user_id"])
    _ensure_index(
        "agent_chat_sessions",
        "ix_agent_chat_sessions_user_updated",
        ["user_id", "updated_at"],
    )

    if not _has_table("agent_chat_messages"):
        op.create_table(
            "agent_chat_messages",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("session_id", sa.Integer(), nullable=False),
            sa.Column("role", sa.String(length=16), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("operations_json", sa.Text(), nullable=False),
            sa.Column("usage_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["session_id"], ["agent_chat_sessions.id"], ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("id"),
        )
    _ensure_index(
        "agent_chat_messages",
        "ix_agent_chat_messages_session_id",
        ["session_id", "id"],
    )


def downgrade() -> None:
    for table_name, indexes in (
        ("agent_chat_messages", ("ix_agent_chat_messages_session_id",)),
        (
            "agent_chat_sessions",
            (
                "ix_agent_chat_sessions_user_updated",
                "ix_agent_chat_sessions_user_id",
            ),
        ),
    ):
        if not _has_table(table_name):
            continue
        for index_name in indexes:
            if _has_index(table_name, index_name):
                op.drop_index(index_name, table_name=table_name)
        op.drop_table(table_name)

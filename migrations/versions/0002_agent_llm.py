"""agent llm config and usage ledger

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-18 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: Union[str, None] = "0001"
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
    # 旧库可能通过 Base.metadata.create_all 已经建过这两张表，因此每一步都先探测。
    if not _has_table("user_llm_configs"):
        op.create_table(
            "user_llm_configs",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("base_url", sa.String(length=512), nullable=False),
            sa.Column("model", sa.String(length=128), nullable=False),
            sa.Column("api_key_encrypted", sa.Text(), nullable=False),
            sa.Column("api_key_last4", sa.String(length=8), nullable=False),
            sa.Column("api_key_set_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("input_price_per_million", sa.Float(), nullable=False),
            sa.Column("output_price_per_million", sa.Float(), nullable=False),
            sa.Column("currency", sa.String(length=8), nullable=False),
            sa.Column("monthly_budget", sa.Float(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
    _ensure_index("user_llm_configs", "ix_user_llm_configs_user_id", ["user_id"], unique=True)

    if not _has_table("agent_usage_events"):
        op.create_table(
            "agent_usage_events",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("task_id", sa.Integer(), nullable=True),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("model", sa.String(length=128), nullable=False),
            sa.Column("operation", sa.String(length=64), nullable=False),
            sa.Column("prompt_tokens", sa.Integer(), nullable=False),
            sa.Column("completion_tokens", sa.Integer(), nullable=False),
            sa.Column("total_tokens", sa.Integer(), nullable=False),
            sa.Column("input_cost", sa.Float(), nullable=False),
            sa.Column("output_cost", sa.Float(), nullable=False),
            sa.Column("total_cost", sa.Float(), nullable=False),
            sa.Column("currency", sa.String(length=8), nullable=False),
            sa.Column("price_input_per_million", sa.Float(), nullable=False),
            sa.Column("price_output_per_million", sa.Float(), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("error", sa.Text(), nullable=False),
            sa.Column("request_id", sa.String(length=64), nullable=False),
            sa.Column("meta_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["task_id"], ["agent_tasks.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
    _ensure_index("agent_usage_events", "ix_agent_usage_events_user_id", ["user_id"])
    _ensure_index("agent_usage_events", "ix_agent_usage_events_task_id", ["task_id"])
    _ensure_index("agent_usage_events", "ix_agent_usage_events_created_at", ["created_at"])
    _ensure_index(
        "agent_usage_events", "ix_agent_usage_user_created", ["user_id", "created_at"]
    )


def downgrade() -> None:
    for table_name, indexes in (
        (
            "agent_usage_events",
            (
                "ix_agent_usage_user_created",
                "ix_agent_usage_events_created_at",
                "ix_agent_usage_events_task_id",
                "ix_agent_usage_events_user_id",
            ),
        ),
        ("user_llm_configs", ("ix_user_llm_configs_user_id",)),
    ):
        if not _has_table(table_name):
            continue
        for index_name in indexes:
            if _has_index(table_name, index_name):
                op.drop_index(index_name, table_name=table_name)
        op.drop_table(table_name)

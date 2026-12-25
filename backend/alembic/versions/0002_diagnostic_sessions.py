"""Add diagnostic_sessions and diagnostic_traces tables.

Revision ID: 0002_diagnostic_sessions
Revises: 0001_initial_schema
Create Date: 2026-12-25 19:15:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_diagnostic_sessions"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create persistent diagnostic_sessions and diagnostic_traces tables."""
    op.create_table(
        "diagnostic_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_machine_id", sa.String(length=32), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("diagnostic_query", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column("iteration_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_iterations", sa.Integer(), server_default="5", nullable=False),
        sa.Column("final_report_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("is_simulated", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name=op.f("fk_diagnostic_sessions_asset_id_assets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_diagnostic_sessions_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_diagnostic_sessions")),
    )
    op.create_index(
        op.f("ix_diagnostic_sessions_asset_id"),
        "diagnostic_sessions",
        ["asset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_diagnostic_sessions_created_at"),
        "diagnostic_sessions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_diagnostic_sessions_created_by_user_id"),
        "diagnostic_sessions",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_diagnostic_sessions_status"),
        "diagnostic_sessions",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_diagnostic_sessions_target_machine_id"),
        "diagnostic_sessions",
        ["target_machine_id"],
        unique=False,
    )

    op.create_table(
        "diagnostic_traces",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("iteration_number", sa.Integer(), nullable=False),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("sanitized_args", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=48), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("result_summary", sa.String(length=500), nullable=False),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["diagnostic_sessions.id"],
            name=op.f("fk_diagnostic_traces_session_id_diagnostic_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_diagnostic_traces")),
    )
    op.create_index(
        op.f("ix_diagnostic_traces_created_at"),
        "diagnostic_traces",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_diagnostic_traces_session_id"),
        "diagnostic_traces",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_diagnostic_traces_status"),
        "diagnostic_traces",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_diagnostic_traces_tool_name"),
        "diagnostic_traces",
        ["tool_name"],
        unique=False,
    )


def downgrade() -> None:
    """Drop diagnostic_traces and diagnostic_sessions tables."""
    op.drop_index(op.f("ix_diagnostic_traces_tool_name"), table_name="diagnostic_traces")
    op.drop_index(op.f("ix_diagnostic_traces_status"), table_name="diagnostic_traces")
    op.drop_index(op.f("ix_diagnostic_traces_session_id"), table_name="diagnostic_traces")
    op.drop_index(op.f("ix_diagnostic_traces_created_at"), table_name="diagnostic_traces")
    op.drop_table("diagnostic_traces")

    op.drop_index(
        op.f("ix_diagnostic_sessions_target_machine_id"), table_name="diagnostic_sessions"
    )
    op.drop_index(op.f("ix_diagnostic_sessions_status"), table_name="diagnostic_sessions")
    op.drop_index(
        op.f("ix_diagnostic_sessions_created_by_user_id"), table_name="diagnostic_sessions"
    )
    op.drop_index(op.f("ix_diagnostic_sessions_created_at"), table_name="diagnostic_sessions")
    op.drop_index(op.f("ix_diagnostic_sessions_asset_id"), table_name="diagnostic_sessions")
    op.drop_table("diagnostic_sessions")

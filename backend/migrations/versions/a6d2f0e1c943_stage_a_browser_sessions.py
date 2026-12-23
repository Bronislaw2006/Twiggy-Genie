"""stage a browser sessions

Revision ID: a6d2f0e1c943
Revises: 3afc91d7b842
Create Date: 2026-12-23

Allows WebAccount records to exist before MCP/User linking and adds opaque
browser sessions. No existing data is backfilled or deleted.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "a6d2f0e1c943"
down_revision: Union[str, Sequence[str], None] = "3afc91d7b842"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "web_accounts",
        "user_id",
        existing_type=postgresql.UUID(as_uuid=False),
        nullable=True,
    )
    op.create_table(
        "web_sessions",
        sa.Column(
            "id",
            sa.UUID(as_uuid=False),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", sa.UUID(as_uuid=False), nullable=True),
        sa.Column("web_account_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["web_account_id"],
            ["web_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_web_sessions_token_hash"),
    )
    op.create_index(
        "ix_web_sessions_user_id",
        "web_sessions",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_web_sessions_expires_at",
        "web_sessions",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM web_accounts WHERE user_id IS NULL) THEN
                    RAISE EXCEPTION
                        'Cannot downgrade browser sessions migration while unlinked web accounts exist';
                END IF;
            END
            $$;
            """
        )
    )
    op.drop_index("ix_web_sessions_expires_at", table_name="web_sessions")
    op.drop_index("ix_web_sessions_user_id", table_name="web_sessions")
    op.drop_table("web_sessions")
    op.alter_column(
        "web_accounts",
        "user_id",
        existing_type=postgresql.UUID(as_uuid=False),
        nullable=False,
    )

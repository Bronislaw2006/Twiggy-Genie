"""bind conversational previews to authenticated browser sessions

Revision ID: c51a7d8e2f90
Revises: d341ef907c2a
Create Date: 2026-12-23
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c51a7d8e2f90"
down_revision: Union[str, Sequence[str], None] = "d341ef907c2a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "web_order_previews",
        sa.Column("id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("web_session_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("web_account_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("user_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("confirmation_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["web_session_id"], ["web_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["web_account_id"], ["web_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["confirmation_id"], ["order_confirmations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "confirmation_id",
            name="uq_web_order_previews_confirmation_id",
        ),
    )
    op.create_index(
        "ix_web_order_previews_session_id",
        "web_order_previews",
        ["web_session_id"],
    )
    op.create_index(
        "ix_web_order_previews_expires_at",
        "web_order_previews",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_web_order_previews_expires_at", table_name="web_order_previews")
    op.drop_index("ix_web_order_previews_session_id", table_name="web_order_previews")
    op.drop_table("web_order_previews")

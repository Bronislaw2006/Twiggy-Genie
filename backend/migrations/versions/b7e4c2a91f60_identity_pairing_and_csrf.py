"""identity pairing, CSRF, and shared auth rate limits

Revision ID: b7e4c2a91f60
Revises: a6d2f0e1c943
Create Date: 2026-12-23
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "b7e4c2a91f60"
down_revision: Union[str, Sequence[str], None] = "a6d2f0e1c943"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("ix_web_sessions_user_id", table_name="web_sessions")
    op.drop_column("web_sessions", "user_id")
    op.create_index(
        "ix_web_sessions_web_account_id",
        "web_sessions",
        ["web_account_id"],
        unique=False,
    )
    op.create_table(
        "auth_pairing_codes",
        sa.Column(
            "id",
            sa.UUID(as_uuid=False),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("mcp_token_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "consumed_by_web_account_id",
            sa.UUID(as_uuid=False),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["mcp_token_id"], ["mcp_tokens.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["consumed_by_web_account_id"],
            ["web_accounts.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_hash", name="uq_auth_pairing_codes_code_hash"),
    )
    op.create_index(
        "ix_auth_pairing_codes_user_id",
        "auth_pairing_codes",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_auth_pairing_codes_expires_at",
        "auth_pairing_codes",
        ["expires_at"],
        unique=False,
    )
    op.create_table(
        "auth_rate_limits",
        sa.Column("bucket_hash", sa.String(length=64), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("bucket_hash"),
    )
    op.create_index(
        "ix_auth_rate_limits_window_started_at",
        "auth_rate_limits",
        ["window_started_at"],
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
                        'Cannot downgrade identity migration while unlinked web_accounts exist';
                END IF;
            END
            $$;
            """
        )
    )
    op.drop_index(
        "ix_auth_rate_limits_window_started_at",
        table_name="auth_rate_limits",
    )
    op.drop_table("auth_rate_limits")
    op.drop_index(
        "ix_auth_pairing_codes_expires_at",
        table_name="auth_pairing_codes",
    )
    op.drop_index(
        "ix_auth_pairing_codes_user_id",
        table_name="auth_pairing_codes",
    )
    op.drop_table("auth_pairing_codes")
    op.drop_index(
        "ix_web_sessions_web_account_id",
        table_name="web_sessions",
    )
    op.add_column(
        "web_sessions",
        sa.Column("user_id", sa.UUID(as_uuid=False), nullable=True),
    )
    op.create_foreign_key(
        "fk_web_sessions_user_id_users",
        "web_sessions",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute(
        sa.text(
            """
            UPDATE web_sessions AS session
            SET user_id = account.user_id
            FROM web_accounts AS account
            WHERE account.id = session.web_account_id
            """
        )
    )
    op.create_index(
        "ix_web_sessions_user_id",
        "web_sessions",
        ["user_id"],
        unique=False,
    )

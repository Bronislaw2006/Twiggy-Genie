"""create order confirmations

Revision ID: 3afc91d7b842
Revises: e7b3a9c41d25
Create Date: 2026-12-22 23:08:00

Creates order_confirmations and adds the composite cart ownership key required
by its foreign key. No existing data or other schema objects are modified.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "3afc91d7b842"
down_revision: Union[str, Sequence[str], None] = "e7b3a9c41d25"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create order confirmations and their required constraints and indexes."""
    op.create_unique_constraint(
        "uq_carts_id_user_id",
        "carts",
        ["id", "user_id"],
    )

    op.create_table(
        "order_confirmations",
        sa.Column(
            "id",
            sa.UUID(as_uuid=False),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("cart_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("confirmation_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "cart_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("subtotal", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "subtotal >= 0",
            name="ck_order_confirmations_subtotal_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["cart_id", "user_id"],
            ["carts.id", "carts.user_id"],
            name="fk_order_confirmations_cart_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "confirmation_hash",
            name="uq_order_confirmations_confirmation_hash",
        ),
    )
    op.create_index(
        "ix_order_confirmations_user_id",
        "order_confirmations",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_order_confirmations_cart_id",
        "order_confirmations",
        ["cart_id"],
        unique=False,
    )
    op.create_index(
        "ix_order_confirmations_expires_at",
        "order_confirmations",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop order confirmations and the composite cart ownership key."""
    op.drop_index(
        "ix_order_confirmations_expires_at",
        table_name="order_confirmations",
    )
    op.drop_index(
        "ix_order_confirmations_cart_id",
        table_name="order_confirmations",
    )
    op.drop_index(
        "ix_order_confirmations_user_id",
        table_name="order_confirmations",
    )
    op.drop_table("order_confirmations")
    op.drop_constraint("uq_carts_id_user_id", "carts", type_="unique")

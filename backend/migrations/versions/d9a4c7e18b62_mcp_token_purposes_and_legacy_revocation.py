"""classify MCP token purposes and revoke pre-provisioning tokens

Revision ID: d9a4c7e18b62
Revises: c51a7d8e2f90
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d9a4c7e18b62"
down_revision: Union[str, Sequence[str], None] = "c51a7d8e2f90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "mcp_tokens",
        sa.Column(
            "token_purpose",
            sa.String(length=16),
            server_default="legacy",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_mcp_tokens_purpose",
        "mcp_tokens",
        "token_purpose IN ('legacy', 'evaluation', 'website')",
    )
    op.execute(
        sa.text(
            "UPDATE mcp_tokens "
            "SET revoked_at = COALESCE(revoked_at, now()) "
            "WHERE token_purpose = 'legacy'"
        )
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_mcp_tokens_purpose",
        "mcp_tokens",
        type_="check",
    )
    op.drop_column("mcp_tokens", "token_purpose")

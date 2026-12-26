from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.user import User


class MCPToken(Base):
    """Bearer token used by MCP clients to authenticate on behalf of a User.

    The raw token is never stored. Only a secure hash (e.g. SHA-256) of the
    token is written to token_hash. Expiry and revocation are tracked here
    so the application can reject tokens without a round-trip to an external
    service.
    """

    __tablename__ = "mcp_tokens"
    __table_args__ = (
        CheckConstraint(
            "token_purpose IN ('legacy', 'evaluation', 'website')",
            name="ck_mcp_tokens_purpose",
        ),
        # Speeds up the common query: fetch all tokens for a given user
        # (e.g. to list or bulk-revoke them).
        Index("ix_mcp_tokens_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # SHA-256 (or equivalent) hash of the bearer token. Never store the raw value.
    token_hash: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )
    token_purpose: Mapped[str] = mapped_column(
        String(16), nullable=False, default="legacy", server_default="legacy"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # NULL means the token never expires.
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set when the token is explicitly revoked before its natural expiry.
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── Relationships ──────────────────────────────────────────────────────
    user: Mapped["User"] = relationship("User", back_populates="mcp_tokens")

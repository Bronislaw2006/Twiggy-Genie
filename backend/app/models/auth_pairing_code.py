from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AuthPairingCode(Base):
    __tablename__ = "auth_pairing_codes"
    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_auth_pairing_codes_code_hash"),
        Index("ix_auth_pairing_codes_user_id", "user_id"),
        Index("ix_auth_pairing_codes_expires_at", "expires_at"),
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
    mcp_token_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("mcp_tokens.id", ondelete="CASCADE"),
        nullable=False,
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consumed_by_web_account_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("web_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )

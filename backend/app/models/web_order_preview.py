"""Opaque, browser-session-bound references to one-time order previews."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WebOrderPreview(Base):
    __tablename__ = "web_order_previews"
    __table_args__ = (
        UniqueConstraint("confirmation_id", name="uq_web_order_previews_confirmation_id"),
        Index("ix_web_order_previews_session_id", "web_session_id"),
        Index("ix_web_order_previews_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    web_session_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("web_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    web_account_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("web_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    confirmation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("order_confirmations.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

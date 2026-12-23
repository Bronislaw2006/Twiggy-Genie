from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OrderApproval(Base):
    """Website review record for a high-value pending order."""

    __tablename__ = "order_approvals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending_review', 'reviewed', 'approved', 'expired')",
            name="ck_order_approvals_status",
        ),
        UniqueConstraint(
            "confirmation_id",
            name="uq_order_approvals_confirmation_id",
        ),
        UniqueConstraint("order_id", name="uq_order_approvals_order_id"),
        Index("ix_order_approvals_user_id_status", "user_id", "status"),
        Index("ix_order_approvals_expires_at", "expires_at"),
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
    confirmation_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("order_confirmations.id", ondelete="CASCADE"),
        nullable=False,
    )
    order_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reviewed_by_web_account_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("web_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approved_by_web_account_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("web_accounts.id", ondelete="SET NULL"),
        nullable=True,
    )

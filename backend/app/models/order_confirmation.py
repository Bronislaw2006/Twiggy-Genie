from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    and_,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from app.db.base import Base
from app.models.cart import Cart

if TYPE_CHECKING:
    from app.models.user import User


class OrderConfirmation(Base):
    """A time-limited confirmation for an independent cart snapshot.

    Only the SHA-256 hex digest is persisted, never the raw confirmation ID.
    The snapshot is intended to capture dish IDs, quantities, unit prices, and
    validation facts from confirmation creation.
    """

    __tablename__ = "order_confirmations"
    __table_args__ = (
        CheckConstraint(
            "subtotal >= 0",
            name="ck_order_confirmations_subtotal_nonnegative",
        ),
        ForeignKeyConstraint(
            ["cart_id", "user_id"],
            ["carts.id", "carts.user_id"],
            name="fk_order_confirmations_cart_user",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "confirmation_hash",
            name="uq_order_confirmations_confirmation_hash",
        ),
        Index("ix_order_confirmations_user_id", "user_id"),
        Index("ix_order_confirmations_cart_id", "cart_id"),
        Index("ix_order_confirmations_expires_at", "expires_at"),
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
    cart_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        nullable=False,
    )
    confirmation_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    cart_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    user: Mapped["User"] = relationship("User")
    cart: Mapped["Cart"] = relationship(
        "Cart",
        primaryjoin=lambda: and_(
            foreign(OrderConfirmation.cart_id) == Cart.id,
            OrderConfirmation.user_id == Cart.user_id,
        ),
    )

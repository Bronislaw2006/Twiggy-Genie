from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.restaurant import Restaurant


class Dish(Base):
    """A menu item offered by a Restaurant.

    ingredients, allergens and dietary_tags are PostgreSQL text arrays.
    price uses NUMERIC(10, 2) for exact decimal arithmetic — never Float.
    """

    __tablename__ = "dishes"
    __table_args__ = (
        CheckConstraint(
            "price > 0",
            name="ck_dishes_price_positive",
        ),
        CheckConstraint(
            "preparation_time_minutes > 0",
            name="ck_dishes_prep_time_positive",
        ),
        # Fetch all dishes for a restaurant (menu page, cart validation).
        Index("ix_dishes_restaurant_id", "restaurant_id"),
        # Filter to available dishes only within a restaurant query.
        Index("ix_dishes_restaurant_id_is_available", "restaurant_id", "is_available"),
    )

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    restaurant_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("restaurants.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(String(1024), nullable=False, server_default=text("''"))
    # Exact decimal; 10 digits total, 2 after the decimal point (e.g. 999.99).
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    # Flat list of ingredient labels, e.g. ['tomato', 'onion', 'cheese'].
    ingredients: Mapped[list] = mapped_column(
        ARRAY(String), nullable=False, server_default="{}"
    )
    # Allergen labels for this specific dish, e.g. ['gluten', 'dairy'].
    allergens: Mapped[list] = mapped_column(
        ARRAY(String), nullable=False, server_default="{}"
    )
    # Dietary classification tags, e.g. ['veg'], ['jain'], ['nonveg'].
    dietary_tags: Mapped[list] = mapped_column(
        ARRAY(String), nullable=False, server_default="{}"
    )
    preparation_time_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False
    )
    is_available: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # ── Relationships ──────────────────────────────────────────────────────
    restaurant: Mapped["Restaurant"] = relationship(
        "Restaurant", back_populates="dishes"
    )

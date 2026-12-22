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
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.restaurant import Restaurant


class Dish(Base):
    """A menu item offered by a Restaurant (official dataset schema).

    Uses the official string primary key (e.g. ``D0001``) and string foreign
    key ``restaurant_id`` (e.g. ``R001``) verbatim for automated evaluation.
    ``price`` uses NUMERIC(10, 2) for exact decimal arithmetic — never Float.
    ``spice_level`` allows 0–5 (matching the official dataset, which includes 0).
    """

    __tablename__ = "dishes"
    __table_args__ = (
        CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg')",
            name="ck_dishes_veg_type_valid",
        ),
        CheckConstraint(
            "NOT jain_friendly OR veg_type = 'veg'",
            name="ck_dishes_jain_requires_veg",
        ),
        CheckConstraint(
            "spice_level >= 0 AND spice_level <= 5",
            name="ck_dishes_spice_level_range",
        ),
        CheckConstraint(
            "price > 0",
            name="ck_dishes_price_positive",
        ),
        CheckConstraint(
            "prep_minutes > 0",
            name="ck_dishes_prep_minutes_positive",
        ),
        CheckConstraint(
            "rating IS NULL OR (rating >= 0 AND rating <= 5)",
            name="ck_dishes_rating_range",
        ),
        Index("ix_dishes_restaurant_id", "restaurant_id"),
        Index("ix_dishes_restaurant_id_veg_type", "restaurant_id", "veg_type"),
        Index("ix_dishes_jain_friendly", "jain_friendly"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(
        String(16),
        ForeignKey("restaurants.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    veg_type: Mapped[str] = mapped_column(String(16), nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    spice_level: Mapped[int] = mapped_column(Integer, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default="{}"
    )
    # Exact decimal rupees; 10 digits total, 2 after decimal point.
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    prep_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2), nullable=True)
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

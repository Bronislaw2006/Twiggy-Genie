from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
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
    from app.models.dish import Dish


class Restaurant(Base):
    """A restaurant listed on the platform.

    cuisines is stored as a PostgreSQL text array so it can be queried with
    array overlap operators (e.g. find restaurants serving both Indian and
    Chinese).  rating and total_ratings are updated by the application layer
    when new reviews arrive; they are not computed on the fly.

    latitude/longitude are paired: either both are present or both are NULL.
    This is enforced by ck_restaurants_coords_paired.
    """

    __tablename__ = "restaurants"
    __table_args__ = (
        CheckConstraint(
            "rating IS NULL OR (rating >= 0 AND rating <= 5)",
            name="ck_restaurants_rating_range",
        ),
        CheckConstraint(
            "total_ratings >= 0",
            name="ck_restaurants_total_ratings_non_negative",
        ),
        CheckConstraint(
            "average_preparation_time_minutes > 0",
            name="ck_restaurants_prep_time_positive",
        ),
        CheckConstraint(
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            name="ck_restaurants_latitude_range",
        ),
        CheckConstraint(
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            name="ck_restaurants_longitude_range",
        ),
        # Coordinates must be supplied together or not at all.
        CheckConstraint(
            "(latitude IS NULL) = (longitude IS NULL)",
            name="ck_restaurants_coords_paired",
        ),
        # Composite index: the most common listing query filters on city AND
        # only shows restaurants that are both open and active.
        Index("ix_restaurants_city", "city"),
        Index("ix_restaurants_is_open_is_active", "is_open", "is_active"),
    )

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(String(1024), nullable=False, server_default=text("''"))
    city: Mapped[str] = mapped_column(String(128), nullable=False)
    address: Mapped[str] = mapped_column(String(512), nullable=False)
    # Stored as NUMERIC(9,6): six decimal places give ~11 cm ground resolution.
    latitude: Mapped[Decimal | None] = mapped_column(
        Numeric(9, 6), nullable=True
    )
    longitude: Mapped[Decimal | None] = mapped_column(
        Numeric(9, 6), nullable=True
    )
    # Flat list of cuisine labels, e.g. ['Indian', 'Chinese'].
    cuisines: Mapped[list] = mapped_column(
        ARRAY(String), nullable=False, server_default="{}"
    )
    # Aggregate rating 0.00–5.00; NULL until at least one review exists.
    rating: Mapped[Decimal | None] = mapped_column(
        Numeric(3, 2), nullable=True
    )
    total_ratings: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    average_preparation_time_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False
    )
    is_open: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    is_active: Mapped[bool] = mapped_column(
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
    dishes: Mapped[list["Dish"]] = relationship(
        "Dish",
        back_populates="restaurant",
        cascade="all, delete-orphan",
    )

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.address import Address
    from app.models.mcp_token import MCPToken
    from app.models.web_account import WebAccount

_DIET_VALUES = ("veg", "jain", "eggetarian", "nonveg")
_DIET_CHECK = "diet IN ('veg', 'jain', 'eggetarian', 'nonveg')"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(_DIET_CHECK, name="ck_users_diet"),
    )

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )
    diet: Mapped[str] = mapped_column(String(16), nullable=False)
    # List of allergen strings, e.g. ["gluten", "nuts"].
    # Stored as JSONB so it can be queried with PostgreSQL JSON operators.
    allergens: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default="'[]'"
    )
    city: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Budget in Indian Rupees (whole units).
    default_budget: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # ── Relationships ──────────────────────────────────────────────────────
    # back_populates counterparts are defined on the child models.
    # cascade="all, delete-orphan" means deleting a User automatically
    # deletes all their associated rows at the ORM level; ON DELETE CASCADE
    # on the FK handles it at the DB level if rows are deleted directly.

    web_account: Mapped["WebAccount | None"] = relationship(
        "WebAccount",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    mcp_tokens: Mapped[list["MCPToken"]] = relationship(
        "MCPToken",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    addresses: Mapped[list["Address"]] = relationship(
        "Address",
        back_populates="user",
        cascade="all, delete-orphan",
    )

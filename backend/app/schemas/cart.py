"""Pydantic schemas for cart management responses."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class CartRestaurantSummary(BaseModel):
    """Restaurant metadata for the active cart."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    cuisine: str
    is_open: bool
    open_status: str = Field(
        description=(
            "Based on the dataset is_open flag only ('open' or 'closed'); "
            "not a real-time opening-hours guarantee."
        )
    )
    accepts_orders: bool


class CartItemSummary(BaseModel):
    """A single line item in the authenticated user's cart."""

    id: str
    dish_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    unit_price: Decimal
    quantity: int
    line_total: Decimal
    is_eligible: bool
    ineligibility_reasons: list[str] = Field(default_factory=list)


class CartResponse(BaseModel):
    """Response payload for ``add_to_cart`` and ``view_cart``."""

    is_empty: bool
    cart_id: str | None = None
    restaurant: CartRestaurantSummary | None = None
    items: list[CartItemSummary] = Field(default_factory=list)
    total_quantity: int = 0
    subtotal: Decimal = Decimal("0.00")
    has_ineligible_items: bool = False
    message: str

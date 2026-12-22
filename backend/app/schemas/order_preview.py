"""Pydantic schemas for order previews."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel


class OrderPreviewRestaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str


class OrderPreviewItem(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class OrderPreviewResponse(BaseModel):
    restaurant: OrderPreviewRestaurant
    items: list[OrderPreviewItem]
    subtotal: Decimal
    confirmation_id: str
    created_at: datetime
    expires_at: datetime
    requires_additional_confirmation: bool
    message: str

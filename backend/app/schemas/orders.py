from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel


class OrderRestaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str


class OrderItem(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class PlaceOrderResponse(BaseModel):
    status: Literal["placed", "pending_review"]
    order_id: str | None
    approval_url: str | None
    restaurant: OrderRestaurant
    items: list[OrderItem]
    subtotal: Decimal
    message: str


class OrderDetailsResponse(BaseModel):
    order_id: str
    status: Literal[
        "placed",
        "preparing",
        "out_for_delivery",
        "delivered",
        "cancelled",
    ]
    restaurant: OrderRestaurant
    items: list[OrderItem]
    subtotal: Decimal
    created_at: datetime
    updated_at: datetime


class OrderApprovalDetailsResponse(BaseModel):
    approval_id: str
    status: Literal["pending_review", "reviewed", "approved", "expired"]
    expires_at: datetime
    restaurant: OrderRestaurant
    items: list[OrderItem]
    subtotal: Decimal
    order_id: str | None


class OrderApprovalActionResponse(BaseModel):
    status: Literal["reviewed", "placed"]
    order_id: str | None
    already_completed: bool

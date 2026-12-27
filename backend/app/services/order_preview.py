"""Order preview generation and short-lived confirmation persistence."""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import _SessionLocal
from app.models.cart import Cart
from app.models.cart_item import CartItem
from app.models.dish import Dish
from app.models.order_confirmation import OrderConfirmation
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.order_preview import (
    OrderPreviewItem,
    OrderPreviewResponse,
    OrderPreviewRestaurant,
)
from app.services import cart as cart_service
from app.services.restaurant_menu import _get_user_profile

logger = logging.getLogger(__name__)

ORDER_PREVIEW_TTL = timedelta(minutes=10)
ADDITIONAL_CONFIRMATION_THRESHOLD = Decimal("2000.00")


class OrderPreviewError(Exception):
    """Base error for safe order-preview failures."""


class OrderPreviewUserNotFoundError(OrderPreviewError):
    """Raised when the authenticated user does not exist."""


class OrderPreviewCartNotFoundError(OrderPreviewError):
    """Raised when the user has no cart."""


class OrderPreviewEmptyCartError(OrderPreviewError):
    """Raised when the user's cart contains no items."""


class OrderPreviewInvalidCartError(OrderPreviewError):
    """Raised when cart contents fail current validation."""


class OrderPreviewUnavailableError(OrderPreviewError):
    """Raised when the preview cannot be persisted."""


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _money(value: Any) -> Decimal:
    amount = value if isinstance(value, Decimal) else Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise OrderPreviewInvalidCartError("A cart item has an invalid price.")
    return cart_service._quantize_money(amount)


def _rollback(db: Session) -> None:
    try:
        db.rollback()
    except Exception as exc:
        logger.warning(
            "order_preview_rollback_failed",
            extra={"error_type": type(exc).__name__},
        )


def build_current_cart_snapshot(
    db: Session,
    *,
    user_id: str,
    cart: Cart,
) -> tuple[list[OrderPreviewItem], Decimal, dict[str, Any]]:
    """Revalidate a cart and return its canonical order snapshot."""
    diet, excluded_allergens, _, _ = _get_user_profile(db, user_id)
    forbidden_allergens = set(excluded_allergens)

    restaurant_row = db.execute(
        select(
            Restaurant.id,
            Restaurant.name,
            Restaurant.city,
            Restaurant.cuisine,
            Restaurant.is_open,
        ).where(Restaurant.id == cart.restaurant_id)
    ).mappings().first()
    if restaurant_row is None:
        raise OrderPreviewInvalidCartError(
            "The cart's restaurant is no longer available."
        )
    if not bool(restaurant_row["is_open"]):
        raise OrderPreviewInvalidCartError(
            "The cart's restaurant is currently closed."
        )

    item_rows = db.execute(
        select(
            CartItem.dish_id,
            CartItem.quantity,
            Dish.id.label("existing_dish_id"),
            Dish.restaurant_id.label("dish_restaurant_id"),
            Dish.name,
            Dish.veg_type,
            Dish.jain_friendly,
            Dish.allergens,
            Dish.price,
        )
        .outerjoin(Dish, Dish.id == CartItem.dish_id)
        .where(CartItem.cart_id == cart.id)
        .order_by(CartItem.created_at.asc(), CartItem.dish_id.asc())
    ).mappings().all()
    if not item_rows:
        raise OrderPreviewEmptyCartError("Your cart is empty.")

    response_items: list[OrderPreviewItem] = []
    snapshot_items: list[dict[str, Any]] = []
    subtotal = Decimal("0.00")
    for row in item_rows:
        if row["existing_dish_id"] is None:
            raise OrderPreviewInvalidCartError(
                "One or more cart dishes are no longer available."
            )
        if row["dish_restaurant_id"] != cart.restaurant_id:
            raise OrderPreviewInvalidCartError(
                "A cart dish does not belong to the cart's restaurant."
            )

        quantity = int(row["quantity"])
        if (
            quantity < cart_service.MIN_ITEM_QUANTITY
            or quantity > cart_service.MAX_ITEM_QUANTITY
        ):
            raise OrderPreviewInvalidCartError(
                "A cart item has an invalid quantity."
            )

        raw_dish_allergens = row["allergens"]
        eligibility_reasons = cart_service._evaluate_item_eligibility(
            diet=diet,
            forbidden_allergens=forbidden_allergens,
            restaurant_is_open=bool(restaurant_row["is_open"]),
            veg_type=row["veg_type"],
            jain_friendly=bool(row["jain_friendly"]),
            dish_allergens=raw_dish_allergens,
        )
        if eligibility_reasons:
            raise OrderPreviewInvalidCartError(
                "One or more cart items are no longer eligible."
            )
        dish_allergens = list(raw_dish_allergens)

        unit_price = _money(row["price"])
        line_total = cart_service._quantize_money(unit_price * quantity)
        subtotal += line_total
        response_items.append(
            OrderPreviewItem(
                dish_id=row["dish_id"],
                name=row["name"],
                quantity=quantity,
                unit_price=unit_price,
                line_total=line_total,
            )
        )
        snapshot_items.append(
            {
                "dish_id": row["dish_id"],
                "name": row["name"],
                "quantity": quantity,
                "unit_price": format(unit_price, ".2f"),
                "line_total": format(line_total, ".2f"),
                "validation": {
                    "veg_type": row["veg_type"],
                    "jain_friendly": bool(row["jain_friendly"]),
                    "dish_allergens": dish_allergens,
                    "eligible_for_profile": True,
                },
            }
        )

    subtotal = cart_service._quantize_money(subtotal)
    requires_additional_confirmation = subtotal > ADDITIONAL_CONFIRMATION_THRESHOLD
    snapshot = {
        "schema_version": 2,
        "cart_id": str(cart.id),
        "cart_updated_at": _as_utc(cart.updated_at).isoformat(),
        "restaurant": {
            "id": restaurant_row["id"],
            "name": restaurant_row["name"],
            "city": restaurant_row["city"],
            "cuisine": restaurant_row["cuisine"],
        },
        "items": snapshot_items,
        "subtotal": format(subtotal, ".2f"),
        "validation": {
            "diet": diet,
            "excluded_allergens": sorted(forbidden_allergens),
            "restaurant_is_open": True,
        },
        "requires_additional_confirmation": requires_additional_confirmation,
    }
    return response_items, subtotal, snapshot


def preview_order(
    *,
    user_id: str,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> OrderPreviewResponse:
    """Validate the authenticated user's cart and persist an order preview."""
    db: Session | None = None
    try:
        db = session_factory()
        locked_user_id = db.execute(
            select(User.id).where(User.id == user_id).with_for_update()
        ).scalar_one_or_none()
        if locked_user_id is None:
            raise OrderPreviewUserNotFoundError(
                "Authenticated user was not found."
            )

        cart = db.execute(
            select(Cart).where(Cart.user_id == user_id)
        ).scalar_one_or_none()
        if cart is None:
            raise OrderPreviewCartNotFoundError("No cart was found for your account.")

        response_items, subtotal, snapshot = build_current_cart_snapshot(
            db,
            user_id=user_id,
            cart=cart,
        )
        requires_additional_confirmation = bool(
            snapshot["requires_additional_confirmation"]
        )
        created_at = datetime.now(timezone.utc)
        expires_at = created_at + ORDER_PREVIEW_TTL
        confirmation_id = secrets.token_urlsafe(32)
        confirmation_hash = hashlib.sha256(
            confirmation_id.encode("utf-8")
        ).hexdigest()
        db.execute(
            delete(OrderConfirmation).where(
                OrderConfirmation.user_id == user_id,
                OrderConfirmation.cart_id == cart.id,
                OrderConfirmation.used_at.is_(None),
            )
        )
        db.add(
            OrderConfirmation(
                id=str(uuid.uuid4()),
                user_id=user_id,
                cart_id=cart.id,
                confirmation_hash=confirmation_hash,
                cart_snapshot=snapshot,
                subtotal=subtotal,
                created_at=created_at,
                expires_at=expires_at,
            )
        )
        db.flush()

        message = "Order preview ready."
        if requires_additional_confirmation:
            message = (
                "Order preview ready. This subtotal exceeds \u20b92,000; "
                "separate explicit human approval is required before "
                "place_order can proceed."
            )
        response = OrderPreviewResponse(
            restaurant=OrderPreviewRestaurant(
                id=snapshot["restaurant"]["id"],
                name=snapshot["restaurant"]["name"],
                city=snapshot["restaurant"]["city"],
                cuisine=snapshot["restaurant"]["cuisine"],
            ),
            items=response_items,
            subtotal=subtotal,
            confirmation_id=confirmation_id,
            created_at=created_at,
            expires_at=expires_at,
            requires_additional_confirmation=requires_additional_confirmation,
            message=message,
        )
        db.commit()
        logger.info(
            "order_preview_created",
            extra={
                "event": "order_preview_created",
                "item_count": len(response_items),
                "requires_additional_confirmation": requires_additional_confirmation,
            },
        )
        return response
    except OrderPreviewError:
        if db is not None:
            _rollback(db)
        raise
    except SQLAlchemyError as exc:
        if db is not None:
            _rollback(db)
        logger.warning(
            "order_preview_database_error",
            extra={"error_type": type(exc).__name__},
        )
        raise OrderPreviewUnavailableError(
            "Order preview is temporarily unavailable."
        ) from None
    except Exception:
        if db is not None:
            _rollback(db)
        raise
    finally:
        if db is not None:
            try:
                db.close()
            except Exception as exc:
                logger.warning(
                    "order_preview_session_close_failed",
                    extra={"error_type": type(exc).__name__},
                )

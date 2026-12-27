"""Reusable cart management service for Twiggy Genie.

Security and integrity guarantees:
- User identity is always passed from the authenticated MCP context.
- Restaurant is always resolved from the ``dishes`` row, never from client input.
- Prices and subtotals are always computed server-side using ``Decimal``.
- Diet and allergen restrictions are strictly enforced server-side on add and
  revalidated (read-only, without silent mutation) on ``view_cart``.
- ``add_to_cart`` locks the authenticated user's row before any cart access.
- ``add_to_cart`` runs inside a single atomic transaction with rollback on error.
- ``view_cart`` runs inside a read-only transaction (``SET TRANSACTION READ ONLY``
  on PostgreSQL).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import _SessionLocal
from app.models.cart import Cart
from app.models.cart_item import CartItem
from app.models.dish import Dish
from app.models.order_confirmation import OrderConfirmation
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.cart import (
    CartItemSummary,
    CartResponse,
    CartRestaurantSummary,
)
from app.services.restaurant_menu import (
    _DIET_ALLOWED_VEG_TYPES,
    _allergen_metadata_is_complete,
    _get_user_profile,
    _has_forbidden_allergen,
    _open_status_fields,
    _validate_int_bounds,
)

logger = logging.getLogger(__name__)

MIN_ITEM_QUANTITY = 1
MAX_ITEM_QUANTITY = 20


class CartError(Exception):
    """Base error for cart management operations."""


class CartValidationError(CartError):
    """Raised when cart input arguments fail validation."""


class CartUserNotFoundError(CartError):
    """Raised when the authenticated user does not exist."""


class DishNotFoundError(CartError):
    """Raised when the requested dish ID does not exist."""


class RestaurantClosedError(CartError):
    """Raised when trying to add a dish from a closed restaurant."""


class DietaryViolationError(CartError):
    """Raised when a dish violates the authenticated user's diet."""


class AllergenViolationError(CartError):
    """Raised when a dish contains an allergen from the user's profile."""


class RestaurantConflictError(CartError):
    """Raised when adding from a different restaurant without replace_cart=True."""


def _evaluate_item_eligibility(
    *,
    diet: str,
    forbidden_allergens: set[str],
    restaurant_is_open: bool,
    veg_type: str,
    jain_friendly: bool,
    dish_allergens: list[str] | None,
) -> list[str]:
    """Return a list of human-readable ineligibility reasons (empty if eligible)."""
    reasons: list[str] = []

    if not restaurant_is_open:
        reasons.append("Restaurant is currently marked closed and does not accept orders.")

    if diet not in _DIET_ALLOWED_VEG_TYPES:
        reasons.append(f"Unsupported diet profile: {diet!r}.")
    elif diet == "jain":
        if veg_type != "veg" or not jain_friendly:
            reasons.append("Dish is not Jain-friendly (requires veg and jain_friendly=true).")
    elif veg_type not in _DIET_ALLOWED_VEG_TYPES[diet]:
        reasons.append(
            f"Dish veg_type '{veg_type}' is not allowed for '{diet}' diet."
        )

    if not _allergen_metadata_is_complete(dish_allergens):
        reasons.append("Dish allergen metadata is missing or incomplete.")
    elif _has_forbidden_allergen(dish_allergens, forbidden_allergens):
        matched = sorted(
            {
                a.strip().lower()
                for a in (dish_allergens or [])
                if isinstance(a, str) and a.strip().lower() in forbidden_allergens
            }
        )
        reasons.append(
            f"Dish contains excluded allergen(s): {', '.join(matched)}."
        )

    return reasons


def _quantize_money(amount: Decimal) -> Decimal:
    """Normalize monetary Decimal values to 2 decimal places."""
    return amount.quantize(Decimal("0.01"))


def _build_cart_response(
    db: Session,
    *,
    cart_id: str,
    restaurant_row: Any,
    diet: str,
    forbidden_allergens: set[str],
    message: str,
) -> CartResponse:
    """Fetch cart items joined with dishes and build a validated CartResponse."""
    item_rows = db.execute(
        select(
            CartItem.id.label("item_id"),
            CartItem.dish_id,
            CartItem.quantity,
            Dish.name,
            Dish.veg_type,
            Dish.jain_friendly,
            Dish.spice_level,
            Dish.allergens,
            Dish.price,
        )
        .join(Dish, Dish.id == CartItem.dish_id)
        .where(CartItem.cart_id == cart_id)
        .order_by(CartItem.created_at.asc(), CartItem.dish_id.asc())
    ).mappings().all()

    is_open = bool(restaurant_row["is_open"])
    open_status, accepts_orders = _open_status_fields(is_open)
    restaurant_summary = CartRestaurantSummary(
        id=restaurant_row["id"],
        name=restaurant_row["name"],
        city=restaurant_row["city"],
        cuisine=restaurant_row["cuisine"],
        is_open=is_open,
        open_status=open_status,
        accepts_orders=accepts_orders,
    )

    if not item_rows:
        return CartResponse(
            is_empty=True,
            cart_id=cart_id,
            restaurant=restaurant_summary,
            items=[],
            total_quantity=0,
            subtotal=Decimal("0.00"),
            has_ineligible_items=False,
            message="Your cart is empty.",
        )

    items: list[CartItemSummary] = []
    subtotal = Decimal("0.00")
    total_quantity = 0
    has_ineligible = False

    for row in item_rows:
        unit_price = (
            row["price"]
            if isinstance(row["price"], Decimal)
            else Decimal(str(row["price"]))
        )
        unit_price = _quantize_money(unit_price)
        quantity = int(row["quantity"])
        line_total = _quantize_money(unit_price * quantity)
        raw_dish_allergens = row["allergens"]
        dish_allergens = (
            [item for item in raw_dish_allergens if isinstance(item, str)]
            if isinstance(raw_dish_allergens, list)
            else []
        )

        reasons = _evaluate_item_eligibility(
            diet=diet,
            forbidden_allergens=forbidden_allergens,
            restaurant_is_open=is_open,
            veg_type=row["veg_type"],
            jain_friendly=bool(row["jain_friendly"]),
            dish_allergens=raw_dish_allergens,
        )
        is_eligible = len(reasons) == 0
        if not is_eligible:
            has_ineligible = True

        items.append(
            CartItemSummary(
                id=str(row["item_id"]),
                dish_id=row["dish_id"],
                name=row["name"],
                veg_type=row["veg_type"],
                jain_friendly=bool(row["jain_friendly"]),
                spice_level=int(row["spice_level"]),
                allergens=dish_allergens,
                unit_price=unit_price,
                quantity=quantity,
                line_total=line_total,
                is_eligible=is_eligible,
                ineligibility_reasons=reasons,
            )
        )
        subtotal += line_total
        total_quantity += quantity

    return CartResponse(
        is_empty=False,
        cart_id=str(cart_id),
        restaurant=restaurant_summary,
        items=items,
        total_quantity=total_quantity,
        subtotal=_quantize_money(subtotal),
        has_ineligible_items=has_ineligible,
        message=message,
    )


def add_to_cart(
    *,
    user_id: str,
    dish_id: str,
    quantity: int = 1,
    replace_cart: bool = False,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> CartResponse:
    """Add a dish to the authenticated user's cart atomically."""
    if not isinstance(dish_id, str) or not dish_id.strip():
        raise CartValidationError("dish_id must be a non-empty string.")
    cleaned_dish_id = dish_id.strip()

    try:
        validated_qty = _validate_int_bounds(
            quantity,
            field_name="quantity",
            min_value=MIN_ITEM_QUANTITY,
            max_value=MAX_ITEM_QUANTITY,
        )
    except Exception as exc:
        raise CartValidationError(str(exc)) from exc

    if not isinstance(replace_cart, bool):
        raise CartValidationError("replace_cart must be a boolean.")

    db: Session | None = None
    try:
        db = session_factory()
        # Locking the parent row also serializes first-cart creation.
        locked_user_id = db.execute(
            select(User.id).where(User.id == user_id).with_for_update()
        ).scalar_one_or_none()
        if locked_user_id is None:
            raise CartUserNotFoundError("Authenticated user was not found.")

        diet, excluded_allergens, _, _ = _get_user_profile(db, user_id)
        forbidden_set = set(excluded_allergens)

        dish_row = db.execute(
            select(
                Dish.id.label("dish_id"),
                Dish.name.label("dish_name"),
                Dish.restaurant_id,
                Dish.veg_type,
                Dish.jain_friendly,
                Dish.allergens,
                Restaurant.id.label("rest_id"),
                Restaurant.name.label("rest_name"),
                Restaurant.city.label("rest_city"),
                Restaurant.cuisine.label("rest_cuisine"),
                Restaurant.is_open.label("rest_is_open"),
            )
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(Dish.id == cleaned_dish_id)
        ).mappings().first()

        if dish_row is None:
            raise DishNotFoundError(f"Dish '{cleaned_dish_id}' was not found.")

        if not bool(dish_row["rest_is_open"]):
            raise RestaurantClosedError(
                f"Restaurant '{dish_row['rest_name']}' ({dish_row['rest_id']}) "
                "is currently closed and does not accept orders."
            )

        # Enforce dietary and allergen safety strictly server-side.
        if diet == "jain":
            if dish_row["veg_type"] != "veg" or not bool(dish_row["jain_friendly"]):
                raise DietaryViolationError(
                    f"Dish '{dish_row['dish_name']}' is not Jain-friendly."
                )
        elif diet in _DIET_ALLOWED_VEG_TYPES:
            if dish_row["veg_type"] not in _DIET_ALLOWED_VEG_TYPES[diet]:
                raise DietaryViolationError(
                    f"Dish '{dish_row['dish_name']}' ({dish_row['veg_type']}) "
                    f"violates your '{diet}' diet."
                )
        else:
            raise CartValidationError(f"Unsupported diet profile: {diet!r}.")

        if not _allergen_metadata_is_complete(dish_row["allergens"]):
            raise AllergenViolationError(
                f"Dish '{dish_row['dish_name']}' has missing or incomplete "
                "allergen metadata."
            )

        if _has_forbidden_allergen(dish_row["allergens"], forbidden_set):
            matched = sorted(
                {
                    a.strip().lower()
                    for a in (dish_row["allergens"] or [])
                    if isinstance(a, str) and a.strip().lower() in forbidden_set
                }
            )
            raise AllergenViolationError(
                f"Dish '{dish_row['dish_name']}' contains excluded allergen(s): "
                f"{', '.join(matched)}."
            )

        target_rest_id = dish_row["rest_id"]
        cart = db.execute(
            select(Cart).where(Cart.user_id == user_id)
        ).scalar_one_or_none()

        if cart is None:
            cart = Cart(
                id=str(uuid.uuid4()),
                user_id=user_id,
                restaurant_id=target_rest_id,
            )
            db.add(cart)
            db.flush()
            db.add(
                CartItem(
                    id=str(uuid.uuid4()),
                    cart_id=cart.id,
                    dish_id=cleaned_dish_id,
                    quantity=validated_qty,
                )
            )
            message = f"Added {validated_qty} x '{dish_row['dish_name']}' to your cart."
        elif cart.restaurant_id != target_rest_id:
            if not replace_cart:
                raise RestaurantConflictError(
                    f"Your cart currently contains items from restaurant "
                    f"'{cart.restaurant_id}'. Cannot add from '{target_rest_id}'. "
                    "Set replace_cart=true to clear the existing cart and switch restaurants."
                )
            db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
            cart.restaurant_id = target_rest_id
            cart.updated_at = func.now()
            db.flush()
            db.add(
                CartItem(
                    id=str(uuid.uuid4()),
                    cart_id=cart.id,
                    dish_id=cleaned_dish_id,
                    quantity=validated_qty,
                )
            )
            message = (
                f"Replaced cart with {validated_qty} x '{dish_row['dish_name']}' "
                f"from '{dish_row['rest_name']}'."
            )
        else:
            existing_item = db.execute(
                select(CartItem).where(
                    CartItem.cart_id == cart.id,
                    CartItem.dish_id == cleaned_dish_id,
                )
            ).scalar_one_or_none()
            if existing_item is not None:
                new_qty = existing_item.quantity + validated_qty
                if new_qty > MAX_ITEM_QUANTITY:
                    raise CartValidationError(
                        f"Total quantity for '{dish_row['dish_name']}' cannot "
                        f"exceed {MAX_ITEM_QUANTITY} (current: {existing_item.quantity}, "
                        f"requested addition: {validated_qty})."
                    )
                existing_item.quantity = new_qty
                existing_item.updated_at = func.now()
                message = (
                    f"Updated '{dish_row['dish_name']}' quantity to {new_qty}."
                )
            else:
                db.add(
                    CartItem(
                        id=str(uuid.uuid4()),
                        cart_id=cart.id,
                        dish_id=cleaned_dish_id,
                        quantity=validated_qty,
                    )
                )
                message = f"Added {validated_qty} x '{dish_row['dish_name']}' to your cart."
            cart.updated_at = func.now()

        db.execute(
            delete(OrderConfirmation).where(
                OrderConfirmation.user_id == user_id,
                OrderConfirmation.cart_id == cart.id,
                OrderConfirmation.used_at.is_(None),
            )
        )
        db.flush()
        restaurant_info = {
            "id": dish_row["rest_id"],
            "name": dish_row["rest_name"],
            "city": dish_row["rest_city"],
            "cuisine": dish_row["rest_cuisine"],
            "is_open": dish_row["rest_is_open"],
        }
        response = _build_cart_response(
            db,
            cart_id=cart.id,
            restaurant_row=restaurant_info,
            diet=diet,
            forbidden_allergens=forbidden_set,
            message=message,
        )
        db.commit()
        return response
    except CartError:
        if db is not None:
            try:
                db.rollback()
            except Exception as rb_exc:
                logger.warning("Cart rollback failed (%s)", type(rb_exc).__name__)
        raise
    except SQLAlchemyError as exc:
        if db is not None:
            try:
                db.rollback()
            except Exception as rb_exc:
                logger.warning("Cart rollback failed (%s)", type(rb_exc).__name__)
        logger.warning("add_to_cart database error (%s)", type(exc).__name__)
        raise
    except Exception:
        if db is not None:
            try:
                db.rollback()
            except Exception as rb_exc:
                logger.warning("Cart rollback failed (%s)", type(rb_exc).__name__)
        raise
    finally:
        if db is not None:
            try:
                db.close()
            except Exception as cl_exc:
                logger.warning("Cart session close failed (%s)", type(cl_exc).__name__)


def view_cart(
    *,
    user_id: str,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> CartResponse:
    """Return the authenticated user's cart with live eligibility revalidation."""
    db: Session | None = None
    try:
        db = session_factory()
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION READ ONLY"))

        diet, excluded_allergens, _, _ = _get_user_profile(db, user_id)
        forbidden_set = set(excluded_allergens)

        cart_row = db.execute(
            select(
                Cart.id.label("cart_id"),
                Restaurant.id,
                Restaurant.name,
                Restaurant.city,
                Restaurant.cuisine,
                Restaurant.is_open,
            )
            .join(Restaurant, Restaurant.id == Cart.restaurant_id)
            .where(Cart.user_id == user_id)
        ).mappings().first()

        if cart_row is None:
            return CartResponse(
                is_empty=True,
                message="Your cart is empty.",
            )

        response = _build_cart_response(
            db,
            cart_id=str(cart_row["cart_id"]),
            restaurant_row=cart_row,
            diet=diet,
            forbidden_allergens=forbidden_set,
            message="Cart retrieved.",
        )
        if response.has_ineligible_items:
            response = response.model_copy(
                update={
                    "message": (
                        "Some items in your cart are no longer eligible "
                        "(closed restaurant, dietary, or allergen mismatch). "
                        "No items were modified."
                    )
                }
            )
        elif not response.is_empty:
            response = response.model_copy(
                update={
                    "message": (
                        f"Your cart has {response.total_quantity} item(s) "
                        f"from '{cart_row['name']}'."
                    )
                }
            )
        return response
    finally:
        if db is not None:
            try:
                db.rollback()
            except Exception as rb_exc:
                logger.warning("view_cart rollback failed (%s)", type(rb_exc).__name__)
            try:
                db.close()
            except Exception as cl_exc:
                logger.warning("view_cart session close failed (%s)", type(cl_exc).__name__)

def set_cart_item_quantity(
    *,
    user_id: str,
    dish_id: str,
    quantity: int,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> CartResponse:
    """Set an existing cart item's absolute quantity atomically.

    Unlike add_to_cart, this operation replaces the current quantity rather
    than incrementing it. It never creates a new cart item.
    """
    if not isinstance(dish_id, str) or not dish_id.strip():
        raise CartValidationError("dish_id must be a non-empty string.")
    cleaned_dish_id = dish_id.strip()

    try:
        validated_qty = _validate_int_bounds(
            quantity,
            field_name="quantity",
            min_value=MIN_ITEM_QUANTITY,
            max_value=MAX_ITEM_QUANTITY,
        )
    except Exception as exc:
        raise CartValidationError(str(exc)) from exc

    db: Session | None = None
    try:
        db = session_factory()

        # Match add_to_cart's lock order to serialize all cart mutations.
        locked_user_id = db.execute(
            select(User.id).where(User.id == user_id).with_for_update()
        ).scalar_one_or_none()
        if locked_user_id is None:
            raise CartUserNotFoundError("Authenticated user was not found.")

        diet, excluded_allergens, _, _ = _get_user_profile(db, user_id)
        forbidden_set = set(excluded_allergens)

        dish_row = db.execute(
            select(
                Dish.id.label("dish_id"),
                Dish.name.label("dish_name"),
                Dish.restaurant_id,
                Dish.veg_type,
                Dish.jain_friendly,
                Dish.allergens,
                Restaurant.id.label("rest_id"),
                Restaurant.name.label("rest_name"),
                Restaurant.city.label("rest_city"),
                Restaurant.cuisine.label("rest_cuisine"),
                Restaurant.is_open.label("rest_is_open"),
            )
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(Dish.id == cleaned_dish_id)
        ).mappings().first()

        if dish_row is None:
            raise DishNotFoundError(f"Dish '{cleaned_dish_id}' was not found.")

        if not bool(dish_row["rest_is_open"]):
            raise RestaurantClosedError(
                f"Restaurant '{dish_row['rest_name']}' ({dish_row['rest_id']}) "
                "is currently closed and does not accept orders."
            )

        if diet == "jain":
            if dish_row["veg_type"] != "veg" or not bool(dish_row["jain_friendly"]):
                raise DietaryViolationError(
                    f"Dish '{dish_row['dish_name']}' is not Jain-friendly."
                )
        elif diet in _DIET_ALLOWED_VEG_TYPES:
            if dish_row["veg_type"] not in _DIET_ALLOWED_VEG_TYPES[diet]:
                raise DietaryViolationError(
                    f"Dish '{dish_row['dish_name']}' ({dish_row['veg_type']}) "
                    f"violates your '{diet}' diet."
                )
        else:
            raise CartValidationError(f"Unsupported diet profile: {diet!r}.")

        if not _allergen_metadata_is_complete(dish_row["allergens"]):
            raise AllergenViolationError(
                f"Dish '{dish_row['dish_name']}' has missing or incomplete "
                "allergen metadata."
            )

        if _has_forbidden_allergen(dish_row["allergens"], forbidden_set):
            matched = sorted(
                {
                    allergen.strip().lower()
                    for allergen in (dish_row["allergens"] or [])
                    if isinstance(allergen, str)
                    and allergen.strip().lower() in forbidden_set
                }
            )
            raise AllergenViolationError(
                f"Dish '{dish_row['dish_name']}' contains excluded allergen(s): "
                f"{', '.join(matched)}."
            )

        cart = db.execute(
            select(Cart)
            .where(Cart.user_id == user_id)
            .with_for_update()
        ).scalar_one_or_none()

        if cart is None or cart.restaurant_id != dish_row["rest_id"]:
            raise CartValidationError(
                "The requested dish is not in your current cart."
            )

        item = db.execute(
            select(CartItem)
            .where(
                CartItem.cart_id == cart.id,
                CartItem.dish_id == cleaned_dish_id,
            )
            .with_for_update()
        ).scalar_one_or_none()

        if item is None:
            raise CartValidationError(
                f"'{dish_row['dish_name']}' is not currently in your cart."
            )

        previous_quantity = int(item.quantity)
        item.quantity = validated_qty
        cart.updated_at = func.now()

        # Any absolute quantity change invalidates outstanding previews.
        db.execute(
            delete(OrderConfirmation).where(
                OrderConfirmation.user_id == user_id,
                OrderConfirmation.cart_id == cart.id,
                OrderConfirmation.used_at.is_(None),
            )
        )
        db.flush()

        restaurant_info = {
            "id": dish_row["rest_id"],
            "name": dish_row["rest_name"],
            "city": dish_row["rest_city"],
            "cuisine": dish_row["rest_cuisine"],
            "is_open": dish_row["rest_is_open"],
        }
        response = _build_cart_response(
            db,
            cart_id=cart.id,
            restaurant_row=restaurant_info,
            diet=diet,
            forbidden_allergens=forbidden_set,
            message=(
                f"Set '{dish_row['dish_name']}' quantity from "
                f"{previous_quantity} to {validated_qty}."
            ),
        )
        db.commit()
        return response

    except CartError:
        if db is not None:
            try:
                db.rollback()
            except Exception as rb_exc:
                logger.warning("Cart rollback failed (%s)", type(rb_exc).__name__)
        raise
    except SQLAlchemyError as exc:
        if db is not None:
            try:
                db.rollback()
            except Exception as rb_exc:
                logger.warning("Cart rollback failed (%s)", type(rb_exc).__name__)
        logger.warning("set_cart_item_quantity database error (%s)", type(exc).__name__)
        raise
    except Exception:
        if db is not None:
            try:
                db.rollback()
            except Exception as rb_exc:
                logger.warning("Cart rollback failed (%s)", type(rb_exc).__name__)
        raise
    finally:
        if db is not None:
            try:
                db.close()
            except Exception as cl_exc:
                logger.warning("Cart session close failed (%s)", type(cl_exc).__name__)

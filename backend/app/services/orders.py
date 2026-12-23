"""Authenticated order placement, tracking, cancellation, and web approval."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import logging
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import _SessionLocal
from app.models.cart import Cart
from app.models.order import Order
from app.models.order_approval import OrderApproval
from app.models.order_confirmation import OrderConfirmation
from app.models.user import User
from app.models.web_account import WebAccount
from app.schemas.orders import (
    OrderApprovalActionResponse,
    OrderApprovalDetailsResponse,
    OrderDetailsResponse,
    OrderItem,
    OrderRestaurant,
    PlaceOrderResponse,
)
from app.services.order_preview import (
    ADDITIONAL_CONFIRMATION_THRESHOLD,
    OrderPreviewError,
    _as_utc,
    build_current_cart_snapshot,
)

logger = logging.getLogger(__name__)


class OrderLifecycleError(Exception):
    """Base class for safe order lifecycle failures."""


class InvalidOrderConfirmationError(OrderLifecycleError):
    pass


class ExpiredOrderConfirmationError(OrderLifecycleError):
    pass


class ReusedOrderConfirmationError(OrderLifecycleError):
    pass


class OrderNotFoundError(OrderLifecycleError):
    pass


class OrderNotCancellableError(OrderLifecycleError):
    pass


class OrderApprovalNotFoundError(OrderLifecycleError):
    pass


class OrderApprovalExpiredError(OrderLifecycleError):
    pass


class OrderApprovalStateError(OrderLifecycleError):
    pass


class OrderApprovalIdentityError(OrderLifecycleError):
    pass


class OrderLifecycleUnavailableError(OrderLifecycleError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _rollback(db: Session) -> None:
    try:
        db.rollback()
    except Exception as exc:
        logger.warning(
            "order_lifecycle_rollback_failed",
            extra={"error_type": type(exc).__name__},
        )


def _close(db: Session) -> None:
    try:
        db.close()
    except Exception as exc:
        logger.warning(
            "order_lifecycle_session_close_failed",
            extra={"error_type": type(exc).__name__},
        )


def _read_confirmation_id(raw_confirmation_id: str) -> str:
    if (
        not isinstance(raw_confirmation_id, str)
        or not 32 <= len(raw_confirmation_id) <= 128
    ):
        raise InvalidOrderConfirmationError(
            "Order confirmation is invalid or expired; preview the cart again."
        )
    return hashlib.sha256(raw_confirmation_id.encode("utf-8")).hexdigest()


def _check_not_expired(expires_at: datetime) -> None:
    if _as_utc(expires_at) <= _now():
        raise ExpiredOrderConfirmationError(
            "Order confirmation is invalid or expired; preview the cart again."
        )


def _order_details(order: Order) -> OrderDetailsResponse:
    snapshot = order.order_snapshot
    return OrderDetailsResponse(
        order_id=str(order.id),
        status=order.status,
        restaurant=OrderRestaurant.model_validate(snapshot["restaurant"]),
        items=[OrderItem.model_validate(item) for item in snapshot["items"]],
        subtotal=order.subtotal,
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


def _snapshot_response_fields(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "restaurant": OrderRestaurant.model_validate(snapshot["restaurant"]),
        "items": [OrderItem.model_validate(item) for item in snapshot["items"]],
        "subtotal": Decimal(snapshot["subtotal"]),
    }


def _validate_current_confirmation(
    db: Session,
    *,
    user_id: str,
    confirmation: OrderConfirmation,
) -> dict[str, Any]:
    cart = db.execute(
        select(Cart)
        .where(
            Cart.id == confirmation.cart_id,
            Cart.user_id == user_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if cart is None:
        raise InvalidOrderConfirmationError(
            "Cart contents changed after preview; preview the cart again."
        )
    try:
        _items, _subtotal, current_snapshot = build_current_cart_snapshot(
            db,
            user_id=user_id,
            cart=cart,
        )
    except OrderPreviewError as exc:
        raise InvalidOrderConfirmationError(
            "Cart contents or eligibility changed after preview; preview the cart again."
        ) from exc
    if current_snapshot != confirmation.cart_snapshot:
        raise InvalidOrderConfirmationError(
            "Cart contents or eligibility changed after preview; preview the cart again."
        )
    return current_snapshot


def _require_user_lock(db: Session, user_id: str) -> None:
    existing_user_id = db.execute(
        select(User.id).where(User.id == user_id).with_for_update()
    ).scalar_one_or_none()
    if existing_user_id is None:
        raise OrderNotFoundError("Order was not found.")


def _load_confirmation(
    db: Session,
    *,
    user_id: str,
    confirmation_hash: str,
) -> OrderConfirmation:
    confirmation = db.execute(
        select(OrderConfirmation)
        .where(
            OrderConfirmation.confirmation_hash == confirmation_hash,
            OrderConfirmation.user_id == user_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if confirmation is None:
        raise InvalidOrderConfirmationError(
            "Order confirmation is invalid or expired; preview the cart again."
        )
    _check_not_expired(confirmation.expires_at)
    if confirmation.used_at is not None:
        raise ReusedOrderConfirmationError(
            "Order confirmation has already been used; preview the cart again."
        )
    return confirmation


def _create_order(
    db: Session,
    *,
    user_id: str,
    confirmation: OrderConfirmation,
    snapshot: dict[str, Any],
    now: datetime,
) -> Order:
    order = Order(
        id=str(uuid.uuid4()),
        user_id=user_id,
        confirmation_id=str(confirmation.id),
        status="placed",
        order_snapshot=snapshot,
        subtotal=Decimal(snapshot["subtotal"]),
        created_at=now,
        updated_at=now,
    )
    confirmation.used_at = now
    db.add(order)
    return order


def _pending_place_response(
    approval: OrderApproval,
    snapshot: dict[str, Any],
) -> PlaceOrderResponse:
    review_url = (
        f"{settings.ALLOWED_FRONTEND_ORIGIN.rstrip('/')}"
        f"/orders/review/{approval.id}"
    )
    return PlaceOrderResponse(
        status="pending_review",
        order_id=None,
        approval_url=review_url,
        **_snapshot_response_fields(snapshot),
        message=(
            "This order exceeds \u20b92,000 and is pending two explicit "
            "website approval actions. No order has been placed yet."
        ),
    )


def _place_order_by_confirmation_hash(
    *,
    user_id: str,
    confirmation_hash: str,
    session_factory: Callable[[], Session] = _SessionLocal,
    db: Session | None = None,
) -> PlaceOrderResponse:
    """Place using a trusted confirmation digest without recovering its secret."""
    owns_session = db is None
    try:
        if db is None:
            db = session_factory()
        _require_user_lock(db, user_id)
        confirmation = _load_confirmation(
            db,
            user_id=user_id,
            confirmation_hash=confirmation_hash,
        )
        snapshot = _validate_current_confirmation(
            db,
            user_id=user_id,
            confirmation=confirmation,
        )

        if Decimal(snapshot["subtotal"]) > ADDITIONAL_CONFIRMATION_THRESHOLD:
            existing_approval = db.execute(
                select(OrderApproval)
                .where(OrderApproval.confirmation_id == confirmation.id)
                .with_for_update()
            ).scalar_one_or_none()
            if existing_approval is not None:
                _check_not_expired(existing_approval.expires_at)
                if existing_approval.status not in {"pending_review", "reviewed"}:
                    raise ReusedOrderConfirmationError(
                        "Order confirmation has already been used; preview the cart again."
                    )
                if owns_session:
                    db.commit()
                return _pending_place_response(existing_approval, snapshot)

            now = _now()
            approval = OrderApproval(
                id=str(uuid.uuid4()),
                user_id=user_id,
                confirmation_id=str(confirmation.id),
                status="pending_review",
                created_at=now,
                expires_at=confirmation.expires_at,
            )
            db.add(approval)
            db.flush()
            response = _pending_place_response(approval, snapshot)
            if owns_session:
                db.commit()
            return response

        order = _create_order(
            db,
            user_id=user_id,
            confirmation=confirmation,
            snapshot=snapshot,
            now=_now(),
        )
        if owns_session:
            db.commit()
        else:
            db.flush()
        return PlaceOrderResponse(
            status="placed",
            order_id=str(order.id),
            approval_url=None,
            **_snapshot_response_fields(snapshot),
            message="Order placed.",
        )
    except OrderLifecycleError:
        if db is not None and owns_session:
            _rollback(db)
        raise
    except SQLAlchemyError as exc:
        if db is not None:
            _rollback(db)
        logger.warning(
            "order_placement_database_error",
            extra={"error_type": type(exc).__name__},
        )
        raise OrderLifecycleUnavailableError(
            "Order placement is temporarily unavailable."
        ) from None
    except Exception:
        if db is not None and owns_session:
            _rollback(db)
        raise
    finally:
        if db is not None and owns_session:
            _close(db)


def place_order(
    *,
    user_id: str,
    confirmation_id: str,
    confirm: bool,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> PlaceOrderResponse:
    """Place an ordinary order or create a high-value website approval."""
    if confirm is not True:
        raise InvalidOrderConfirmationError(
            "Explicit confirmation is required to place this order."
        )
    return _place_order_by_confirmation_hash(
        user_id=user_id,
        confirmation_hash=_read_confirmation_id(confirmation_id),
        session_factory=session_factory,
    )


def place_order_from_website_confirmation(
    *,
    user_id: str,
    confirmation_hash: str,
    session_factory: Callable[[], Session] = _SessionLocal,
    db: Session | None = None,
) -> PlaceOrderResponse:
    """Place only from a server-bound browser preview reference."""
    if (
        not isinstance(confirmation_hash, str)
        or len(confirmation_hash) != 64
        or any(char not in "0123456789abcdef" for char in confirmation_hash)
    ):
        raise InvalidOrderConfirmationError(
            "Order confirmation is invalid or expired; preview the cart again."
        )
    return _place_order_by_confirmation_hash(
        user_id=user_id,
        confirmation_hash=confirmation_hash,
        session_factory=session_factory,
        db=db,
    )


def track_order(
    *,
    user_id: str,
    order_id: str,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> OrderDetailsResponse:
    """Return an order only when it belongs to the authenticated MCP user."""
    try:
        normalized_id = str(uuid.UUID(order_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise OrderNotFoundError("Order was not found.") from exc

    db: Session | None = None
    try:
        db = session_factory()
        order = db.execute(
            select(Order).where(
                Order.id == normalized_id,
                Order.user_id == user_id,
            )
        ).scalar_one_or_none()
        if order is None:
            raise OrderNotFoundError("Order was not found.")
        return _order_details(order)
    except OrderLifecycleError:
        raise
    except SQLAlchemyError as exc:
        logger.warning(
            "order_tracking_database_error",
            extra={"error_type": type(exc).__name__},
        )
        raise OrderLifecycleUnavailableError(
            "Order lookup is temporarily unavailable."
        ) from None
    finally:
        if db is not None:
            _rollback(db)
            _close(db)


def cancel_order(
    *,
    user_id: str,
    order_id: str,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> OrderDetailsResponse:
    """Cancel an owned order only while it remains in the placed state."""
    try:
        normalized_id = str(uuid.UUID(order_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise OrderNotFoundError("Order was not found.") from exc

    db: Session | None = None
    try:
        db = session_factory()
        _require_user_lock(db, user_id)
        order = db.execute(
            select(Order)
            .where(
                Order.id == normalized_id,
                Order.user_id == user_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if order is None:
            raise OrderNotFoundError("Order was not found.")
        if order.status == "cancelled":
            db.commit()
            return _order_details(order)
        if order.status != "placed":
            raise OrderNotCancellableError(
                f"Order cannot be cancelled while its status is '{order.status}'."
            )
        order.status = "cancelled"
        order.updated_at = _now()
        db.commit()
        return _order_details(order)
    except OrderLifecycleError:
        if db is not None:
            _rollback(db)
        raise
    except SQLAlchemyError as exc:
        if db is not None:
            _rollback(db)
        logger.warning(
            "order_cancellation_database_error",
            extra={"error_type": type(exc).__name__},
        )
        raise OrderLifecycleUnavailableError(
            "Order cancellation is temporarily unavailable."
        ) from None
    except Exception:
        if db is not None:
            _rollback(db)
        raise
    finally:
        if db is not None:
            _close(db)


def _check_linked_web_account(
    db: Session,
    *,
    user_id: str,
    web_account_id: str,
    lock: bool = True,
) -> None:
    statement = select(WebAccount.id).where(
        WebAccount.id == web_account_id,
        WebAccount.user_id == user_id,
    )
    if lock:
        statement = statement.with_for_update()
    account_id = db.execute(statement).scalar_one_or_none()
    if account_id is None:
        raise OrderApprovalIdentityError(
            "A website account linked to this shopping identity is required."
        )


def _load_approval(
    db: Session,
    *,
    approval_id: str,
    user_id: str,
    lock: bool,
) -> OrderApproval:
    try:
        normalized_id = str(uuid.UUID(approval_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise OrderApprovalNotFoundError("Order approval was not found.") from exc
    statement = select(OrderApproval).where(
        OrderApproval.id == normalized_id,
        OrderApproval.user_id == user_id,
    )
    if lock:
        statement = statement.with_for_update()
    approval = db.execute(statement).scalar_one_or_none()
    if approval is None:
        raise OrderApprovalNotFoundError("Order approval was not found.")
    return approval


def get_order_approval(
    *,
    user_id: str,
    web_account_id: str,
    approval_id: str,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> OrderApprovalDetailsResponse:
    """Read a pending order review without changing its state."""
    db: Session | None = None
    try:
        db = session_factory()
        _check_linked_web_account(
            db,
            user_id=user_id,
            web_account_id=web_account_id,
            lock=False,
        )
        approval = _load_approval(
            db,
            approval_id=approval_id,
            user_id=user_id,
            lock=False,
        )
        confirmation = db.execute(
            select(OrderConfirmation).where(
                OrderConfirmation.id == approval.confirmation_id,
                OrderConfirmation.user_id == user_id,
            )
        ).scalar_one_or_none()
        if confirmation is None:
            raise OrderApprovalNotFoundError("Order approval was not found.")
        status = approval.status
        if status != "approved" and _as_utc(approval.expires_at) <= _now():
            status = "expired"
        return OrderApprovalDetailsResponse(
            approval_id=str(approval.id),
            status=status,
            expires_at=approval.expires_at,
            **_snapshot_response_fields(confirmation.cart_snapshot),
            order_id=approval.order_id,
        )
    except OrderLifecycleError:
        raise
    except SQLAlchemyError as exc:
        logger.warning(
            "order_approval_lookup_database_error",
            extra={"error_type": type(exc).__name__},
        )
        raise OrderLifecycleUnavailableError(
            "Order approval lookup is temporarily unavailable."
        ) from None
    finally:
        if db is not None:
            _rollback(db)
            _close(db)


def _load_approval_confirmation_and_snapshot(
    db: Session,
    *,
    user_id: str,
    approval: OrderApproval,
) -> tuple[OrderConfirmation, dict[str, Any]]:
    confirmation = db.execute(
        select(OrderConfirmation)
        .where(
            OrderConfirmation.id == approval.confirmation_id,
            OrderConfirmation.user_id == user_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if confirmation is None:
        raise OrderApprovalNotFoundError("Order approval was not found.")
    _check_not_expired(approval.expires_at)
    _check_not_expired(confirmation.expires_at)
    if confirmation.used_at is not None:
        raise ReusedOrderConfirmationError(
            "Order confirmation has already been used."
        )
    snapshot = _validate_current_confirmation(
        db,
        user_id=user_id,
        confirmation=confirmation,
    )
    if Decimal(snapshot["subtotal"]) <= ADDITIONAL_CONFIRMATION_THRESHOLD:
        raise OrderApprovalStateError(
            "This order does not require high-value approval."
        )
    return confirmation, snapshot


def record_order_review(
    *,
    user_id: str,
    web_account_id: str,
    approval_id: str,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> OrderApprovalActionResponse:
    """Record the first explicit website action: review the order details."""
    db: Session | None = None
    try:
        db = session_factory()
        _require_user_lock(db, user_id)
        _check_linked_web_account(
            db,
            user_id=user_id,
            web_account_id=web_account_id,
        )
        approval = _load_approval(
            db,
            approval_id=approval_id,
            user_id=user_id,
            lock=True,
        )
        if approval.status == "approved":
            db.commit()
            return OrderApprovalActionResponse(
                status="placed",
                order_id=approval.order_id,
                already_completed=True,
            )
        if approval.status not in {"pending_review", "reviewed"}:
            raise OrderApprovalStateError("This order approval is no longer active.")
        _load_approval_confirmation_and_snapshot(
            db,
            user_id=user_id,
            approval=approval,
        )
        if approval.status == "reviewed":
            if approval.reviewed_by_web_account_id != web_account_id:
                raise OrderApprovalIdentityError(
                    "The same linked website account must complete both actions."
                )
            db.commit()
            return OrderApprovalActionResponse(
                status="reviewed",
                order_id=None,
                already_completed=True,
            )
        approval.status = "reviewed"
        approval.reviewed_at = _now()
        approval.reviewed_by_web_account_id = web_account_id
        db.commit()
        return OrderApprovalActionResponse(
            status="reviewed",
            order_id=None,
            already_completed=False,
        )
    except OrderLifecycleError:
        if db is not None:
            _rollback(db)
        raise
    except SQLAlchemyError as exc:
        if db is not None:
            _rollback(db)
        logger.warning(
            "order_review_action_database_error",
            extra={"error_type": type(exc).__name__},
        )
        raise OrderLifecycleUnavailableError(
            "Order review could not be completed."
        ) from None
    except Exception:
        if db is not None:
            _rollback(db)
        raise
    finally:
        if db is not None:
            _close(db)


def approve_order(
    *,
    user_id: str,
    web_account_id: str,
    approval_id: str,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> OrderApprovalActionResponse:
    """Record a distinct final website action and place the order atomically."""
    db: Session | None = None
    try:
        db = session_factory()
        _require_user_lock(db, user_id)
        _check_linked_web_account(
            db,
            user_id=user_id,
            web_account_id=web_account_id,
        )
        approval = _load_approval(
            db,
            approval_id=approval_id,
            user_id=user_id,
            lock=True,
        )
        if approval.status == "approved":
            db.commit()
            return OrderApprovalActionResponse(
                status="placed",
                order_id=approval.order_id,
                already_completed=True,
            )
        if (
            approval.status != "reviewed"
            or approval.reviewed_at is None
            or approval.reviewed_by_web_account_id != web_account_id
        ):
            raise OrderApprovalStateError(
                "Review the order details first using the linked website account."
            )

        confirmation, snapshot = _load_approval_confirmation_and_snapshot(
            db,
            user_id=user_id,
            approval=approval,
        )
        now = _now()
        order = _create_order(
            db,
            user_id=user_id,
            confirmation=confirmation,
            snapshot=snapshot,
            now=now,
        )
        db.flush()
        approval.status = "approved"
        approval.approved_at = now
        approval.approved_by_web_account_id = web_account_id
        approval.order_id = order.id
        db.commit()
        return OrderApprovalActionResponse(
            status="placed",
            order_id=str(order.id),
            already_completed=False,
        )
    except OrderLifecycleError:
        if db is not None:
            _rollback(db)
        raise
    except SQLAlchemyError as exc:
        if db is not None:
            _rollback(db)
        logger.warning(
            "order_final_approval_database_error",
            extra={"error_type": type(exc).__name__},
        )
        raise OrderLifecycleUnavailableError(
            "Final order approval could not be completed."
        ) from None
    except Exception:
        if db is not None:
            _rollback(db)
        raise
    finally:
        if db is not None:
            _close(db)

"""Website endpoints for authenticated high-value order review and approval."""

from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.auth import get_current_web_account, require_browser_csrf
from app.models.web_account import WebAccount
from app.models.web_session import WebSession
from app.schemas.orders import (
    OrderApprovalActionResponse,
    OrderApprovalDetailsResponse,
)
from app.services.orders import (
    ExpiredOrderConfirmationError,
    InvalidOrderConfirmationError,
    OrderApprovalExpiredError,
    OrderApprovalIdentityError,
    OrderApprovalNotFoundError,
    OrderApprovalStateError,
    OrderLifecycleError,
    OrderLifecycleUnavailableError,
    get_order_approval,
    approve_order,
    record_order_review,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


def _require_linked_account(account: WebAccount) -> str:
    if account.user_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A linked website account is required to review this order.",
        )
    return str(account.user_id)


def _raise_approval_http_error(exc: OrderLifecycleError) -> NoReturn:
    if isinstance(exc, OrderApprovalNotFoundError):
        raise HTTPException(status_code=404, detail="Order approval was not found.")
    if isinstance(exc, OrderApprovalIdentityError):
        raise HTTPException(
            status_code=403,
            detail="A website account linked to this shopping identity is required.",
        )
    if isinstance(exc, OrderApprovalExpiredError | ExpiredOrderConfirmationError):
        raise HTTPException(
            status_code=410,
            detail="This order approval has expired; request a new preview.",
        )
    if isinstance(exc, OrderApprovalStateError | InvalidOrderConfirmationError):
        raise HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, OrderLifecycleUnavailableError):
        raise HTTPException(
            status_code=503,
            detail="Order approval is temporarily unavailable.",
        )
    raise HTTPException(status_code=409, detail=str(exc))


@router.get(
    "/approvals/{approval_id}",
    response_model=OrderApprovalDetailsResponse,
)
def view_order_approval(
    approval_id: str,
    response: Response,
    account: WebAccount = Depends(get_current_web_account),
) -> OrderApprovalDetailsResponse:
    user_id = _require_linked_account(account)
    try:
        result = get_order_approval(
            user_id=user_id,
            web_account_id=str(account.id),
            approval_id=approval_id,
        )
    except OrderLifecycleError as exc:
        _raise_approval_http_error(exc)
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/approvals/{approval_id}/review",
    response_model=OrderApprovalActionResponse,
)
def review_order_approval(
    approval_id: str,
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
) -> OrderApprovalActionResponse:
    _web_session, account = identity
    user_id = _require_linked_account(account)
    try:
        result = record_order_review(
            user_id=user_id,
            web_account_id=str(account.id),
            approval_id=approval_id,
        )
    except OrderLifecycleError as exc:
        _raise_approval_http_error(exc)
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/approvals/{approval_id}/approve",
    response_model=OrderApprovalActionResponse,
)
def approve_order_approval(
    approval_id: str,
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
) -> OrderApprovalActionResponse:
    _web_session, account = identity
    user_id = _require_linked_account(account)
    try:
        result = approve_order(
            user_id=user_id,
            web_account_id=str(account.id),
            approval_id=approval_id,
        )
    except OrderLifecycleError as exc:
        _raise_approval_http_error(exc)
    response.headers["Cache-Control"] = "no-store"
    return result

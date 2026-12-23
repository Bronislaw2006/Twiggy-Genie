"""Website conversational ordering endpoints."""

from datetime import datetime, timezone
import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import require_browser_csrf
from app.db.session import get_db
from app.models.order_confirmation import OrderConfirmation
from app.models.user import User
from app.models.web_order_preview import WebOrderPreview
from app.models.web_account import WebAccount
from app.models.web_session import WebSession
from app.schemas.agent import (
    AgentChatRequest,
    AgentChatResponse,
    WebsiteOrderConfirmationRequest,
    WebsiteOrderConfirmationResponse,
)
from app.services import agent as agent_service
from app.services.orders import (
    ExpiredOrderConfirmationError,
    InvalidOrderConfirmationError,
    OrderLifecycleError,
    place_order_from_website_confirmation,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/agent", tags=["agent"])


def _linked_identity(identity: tuple[WebSession, WebAccount]) -> tuple[str, str, str]:
    web_session, account = identity
    if account.user_id is None:
        raise HTTPException(
            status_code=403,
            detail="Link your website account to an MCP shopping identity to continue.",
        )
    return str(account.user_id), str(account.id), str(web_session.id)


@router.post("/chat", response_model=AgentChatResponse)
def chat(
    payload: AgentChatRequest,
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
) -> AgentChatResponse:
    user_id, web_account_id, web_session_id = _linked_identity(identity)
    try:
        result = agent_service.run_agent_turn(
            user_id=user_id,
            web_account_id=web_account_id,
            web_session_id=web_session_id,
            message=payload.message,
            history=payload.history,
        )
    except RuntimeError as exc:
        detail = str(exc)
        if detail == "The conversational assistant is not configured.":
            raise HTTPException(status_code=503, detail=detail) from None
        raise HTTPException(
            status_code=503,
            detail="The conversational assistant is temporarily unavailable.",
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/confirm",
    response_model=WebsiteOrderConfirmationResponse,
)
def confirm_order(
    payload: WebsiteOrderConfirmationRequest,
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
    db: Session = Depends(get_db),
) -> WebsiteOrderConfirmationResponse:
    user_id, web_account_id, web_session_id = _linked_identity(identity)
    try:
        existing_user_id = db.execute(
            select(User.id).where(User.id == user_id).with_for_update()
        ).scalar_one_or_none()
        if existing_user_id is None:
            raise HTTPException(
                status_code=404,
                detail="Linked shopping identity was not found.",
            )
        preview = db.execute(
            select(WebOrderPreview)
            .where(
                WebOrderPreview.id == payload.preview_id,
                WebOrderPreview.web_session_id == web_session_id,
                WebOrderPreview.web_account_id == web_account_id,
                WebOrderPreview.user_id == user_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if preview is None:
            raise HTTPException(
                status_code=404,
                detail="Order preview is invalid, expired, or belongs to another session.",
            )
        expires_at = preview.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise HTTPException(
                status_code=410,
                detail="Order preview expired; request a fresh preview.",
            )
        confirmation_hash = db.execute(
            select(OrderConfirmation.confirmation_hash).where(
                OrderConfirmation.id == preview.confirmation_id,
                OrderConfirmation.user_id == user_id,
            )
        ).scalar_one_or_none()
        if confirmation_hash is None:
            raise HTTPException(
                status_code=409,
                detail="Order preview is no longer available; request a fresh preview.",
            )
        placed = place_order_from_website_confirmation(
            user_id=user_id,
            confirmation_hash=confirmation_hash,
            db=db,
        )
        db.delete(preview)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except (ExpiredOrderConfirmationError, InvalidOrderConfirmationError) as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except OrderLifecycleError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except Exception as exc:
        db.rollback()
        logger.warning(
            "website_order_confirmation_failed",
            extra={"error_type": type(exc).__name__},
        )
        raise HTTPException(
            status_code=503,
            detail="Order confirmation is temporarily unavailable.",
        ) from None

    response.headers["Cache-Control"] = "no-store"
    return WebsiteOrderConfirmationResponse(
        status=placed.status,
        order_id=placed.order_id,
        approval_url=placed.approval_url,
        restaurant=placed.restaurant.model_dump(),
        items=placed.items,
        subtotal=str(placed.subtotal),
        message=placed.message,
    )

"""Website-authenticated MCP token provisioning and lifecycle operations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.mcp_token import MCPToken
from app.models.user import User
from app.models.web_account import WebAccount
from app.mcp.auth import hash_bearer_token
from app.schemas.auth import MCPIdentityProfileRequest

MCP_TOKEN_LIFETIME = timedelta(days=90)


class MCPTokenProvisioningError(Exception):
    """Base exception for website MCP token lifecycle operations."""


class MCPTokenAccountNotFound(MCPTokenProvisioningError):
    pass


class MCPTokenProfileRequired(MCPTokenProvisioningError):
    pass


class MCPTokenProfileNotAllowed(MCPTokenProvisioningError):
    pass


class MCPTokenNotFound(MCPTokenProvisioningError):
    pass


@dataclass(frozen=True)
class CreatedMCPToken:
    token: MCPToken
    plaintext: str


def create_website_mcp_token(
    db: Session,
    *,
    web_account_id: str,
    profile: MCPIdentityProfileRequest | None,
) -> CreatedMCPToken:
    try:
        account = db.execute(
            select(WebAccount)
            .where(WebAccount.id == web_account_id)
            .with_for_update()
        ).scalar_one_or_none()
        if account is None:
            raise MCPTokenAccountNotFound()

        if account.user_id is None:
            if profile is None:
                raise MCPTokenProfileRequired()
            user_id = str(uuid.uuid4())
            db.add(
                User(
                    id=user_id,
                    diet=profile.diet,
                    allergens=profile.allergens,
                    city=profile.city,
                    default_budget=profile.budget,
                )
            )
            account.user_id = user_id
        else:
            if profile is not None:
                raise MCPTokenProfileNotAllowed()
            user_id = str(account.user_id)

        now = datetime.now(timezone.utc)
        plaintext = secrets.token_hex(32)
        token = MCPToken(
            id=str(uuid.uuid4()),
            user_id=user_id,
            token_hash=hash_bearer_token(plaintext),
            token_purpose="website",
            created_at=now,
            expires_at=now + MCP_TOKEN_LIFETIME,
        )
        db.add(token)
        db.commit()
        return CreatedMCPToken(token=token, plaintext=plaintext)
    except MCPTokenProvisioningError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def list_website_mcp_tokens(
    db: Session,
    *,
    user_id: str | None,
) -> list[MCPToken]:
    if user_id is None:
        return []
    return list(
        db.execute(
            select(MCPToken)
            .where(
                MCPToken.user_id == user_id,
                MCPToken.token_purpose == "website",
            )
            .order_by(MCPToken.created_at.desc(), MCPToken.id)
        ).scalars()
    )


def revoke_website_mcp_token(
    db: Session,
    *,
    user_id: str,
    token_id: str,
) -> MCPToken:
    try:
        token = db.execute(
            select(MCPToken)
            .where(
                MCPToken.id == token_id,
                MCPToken.user_id == user_id,
                MCPToken.token_purpose == "website",
            )
            .with_for_update()
        ).scalar_one_or_none()
        if token is None:
            raise MCPTokenNotFound()
        if token.revoked_at is None:
            token.revoked_at = datetime.now(timezone.utc)
        db.commit()
        return token
    except MCPTokenProvisioningError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

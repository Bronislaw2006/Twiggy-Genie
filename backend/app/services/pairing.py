"""One-time MCP-to-website account pairing operations."""
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import re
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auth_pairing_code import AuthPairingCode
from app.models.mcp_token import MCPToken
from app.models.user import User
from app.models.web_account import WebAccount
from app.mcp.auth import hash_bearer_token

logger = logging.getLogger(__name__)

_CODE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_CODE_RE = re.compile(r"^[A-Z0-9]{16}$")


class InvalidPairingCode(Exception):
    pass


class PairingCodeUsed(Exception):
    pass


class AccountAlreadyLinked(Exception):
    pass


class InactiveMCPToken(Exception):
    pass


def hash_pairing_code(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def is_valid_pairing_code(code: str) -> bool:
    return isinstance(code, str) and _CODE_RE.fullmatch(code) is not None


def _token_is_active(token: MCPToken, now: datetime) -> bool:
    if token.revoked_at is not None:
        return False
    if token.expires_at is None:
        return True
    expires = token.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires > now


def create_pairing_code(
    db: Session,
    *,
    raw_mcp_token: str,
    authenticated_user_id: str,
) -> str:
    token_hash = hash_bearer_token(raw_mcp_token)
    try:
        token = db.execute(
            select(MCPToken)
            .where(MCPToken.token_hash == token_hash)
            .with_for_update()
        ).scalar_one_or_none()
        now = datetime.now(timezone.utc)
        if (
            token is None
            or token.user_id != authenticated_user_id
            or not _token_is_active(token, now)
        ):
            raise InactiveMCPToken()
        user = db.execute(
            select(User.id).where(User.id == authenticated_user_id)
        ).scalar_one_or_none()
        if user is None:
            raise InactiveMCPToken()
        raw_code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(16))
        db.add(
            AuthPairingCode(
                user_id=authenticated_user_id,
                mcp_token_id=token.id,
                code_hash=hash_pairing_code(raw_code),
                created_at=now,
                expires_at=now + timedelta(minutes=5),
            )
        )
        db.commit()
        return raw_code
    except InactiveMCPToken:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.warning("Pairing code creation failed")
        raise


def redeem_pairing_code(
    db: Session,
    *,
    code: str,
    web_account_id: str,
) -> bool:
    if not is_valid_pairing_code(code):
        raise InvalidPairingCode()

    now = datetime.now(timezone.utc)
    try:
        pairing = db.execute(
            select(AuthPairingCode)
            .where(AuthPairingCode.code_hash == hash_pairing_code(code))
            .with_for_update()
        ).scalar_one_or_none()
        if pairing is None:
            raise InvalidPairingCode()

        token = db.execute(
            select(MCPToken)
            .where(MCPToken.id == pairing.mcp_token_id)
            .with_for_update()
        ).scalar_one_or_none()
        if (
            token is None
            or token.user_id != pairing.user_id
            or not _token_is_active(token, now)
        ):
            raise InactiveMCPToken()

        expires_at = pairing.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            raise InvalidPairingCode()

        user = db.execute(
            select(User)
            .where(User.id == pairing.user_id)
            .with_for_update()
        ).scalar_one_or_none()
        if user is None:
            raise InactiveMCPToken()

        if pairing.consumed_at is not None:
            if pairing.consumed_by_web_account_id == web_account_id:
                account = db.execute(
                    select(WebAccount)
                    .where(WebAccount.id == web_account_id)
                    .with_for_update()
                ).scalar_one_or_none()
                if account is not None and account.user_id == pairing.user_id:
                    db.commit()
                    return True
            raise PairingCodeUsed()

        account = db.execute(
            select(WebAccount)
            .where(WebAccount.id == web_account_id)
            .with_for_update()
        ).scalar_one_or_none()
        if account is None:
            raise InvalidPairingCode()
        if account.user_id is not None and account.user_id != pairing.user_id:
            raise AccountAlreadyLinked()

        existing_account = db.execute(
            select(WebAccount.id).where(
                WebAccount.user_id == pairing.user_id,
                WebAccount.id != web_account_id,
            )
        ).scalar_one_or_none()
        if existing_account is not None:
            raise AccountAlreadyLinked()

        account.user_id = pairing.user_id
        pairing.consumed_at = now
        pairing.consumed_by_web_account_id = web_account_id
        db.commit()
        return False
    except (InvalidPairingCode, PairingCodeUsed, AccountAlreadyLinked, InactiveMCPToken):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.warning("Pairing code redemption failed")
        raise

"""Opaque website session and synchronizer-CSRF token helpers."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.web_session import WebSession


SESSION_TOKEN_BYTES = 32


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    return secrets.token_hex(SESSION_TOKEN_BYTES)


def is_valid_session_token(raw_token: str) -> bool:
    if not isinstance(raw_token, str) or len(raw_token) != 64:
        return False
    return all(char in "0123456789abcdef" for char in raw_token)


def csrf_token_for_session(session_id: str, signing_key: str | None = None) -> str:
    key = (signing_key or settings.CSRF_SIGNING_KEY).encode("utf-8")
    message = f"twiggy-genie:csrf:v1:{session_id}".encode("utf-8")
    return hmac.new(key, message, "sha256").hexdigest()


def verify_csrf_token(
    presented_token: str,
    session_id: str,
    signing_key: str | None = None,
) -> bool:
    if not is_valid_session_token(presented_token):
        return False
    expected_token = csrf_token_for_session(session_id, signing_key)
    return hmac.compare_digest(presented_token, expected_token)


def create_web_session(db: Session, web_account_id: str) -> tuple[str, WebSession]:
    raw_token = generate_session_token()
    now = datetime.now(timezone.utc)
    lifetime = timedelta(seconds=settings.SESSION_LIFETIME_SECONDS)
    row = WebSession(
        web_account_id=web_account_id,
        token_hash=hash_session_token(raw_token),
        created_at=now,
        expires_at=now + lifetime,
        last_seen_at=now,
    )
    db.add(row)
    return raw_token, row

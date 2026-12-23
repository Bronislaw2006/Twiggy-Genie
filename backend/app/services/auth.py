import logging

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.web_account import WebAccount
from app.services.passwords import (
    hash_password,
    password_hash_needs_rehash,
    verify_password,
    verify_dummy_password,
)

logger = logging.getLogger(__name__)


class DuplicateEmailError(Exception):
    pass


class AuthenticationError(Exception):
    pass


def normalize_email(email: str) -> str:
    return email.strip().lower()


def register_web_account(db: Session, email: str, password: str) -> WebAccount:
    normalized = normalize_email(email)
    existing = db.execute(
        select(WebAccount).where(func.lower(WebAccount.email) == normalized)
    ).scalar_one_or_none()
    if existing is not None:
        raise DuplicateEmailError()

    account = WebAccount(
        email=normalized,
        password_hash=hash_password(password),
        user_id=None,
    )
    db.add(account)
    try:
        db.commit()
        db.refresh(account)
        return account
    except IntegrityError:
        db.rollback()
        raise DuplicateEmailError()
    except Exception:
        db.rollback()
        logger.warning("Website registration database operation failed")
        raise


def authenticate_web_account(db: Session, email: str, password: str) -> WebAccount:
    normalized = normalize_email(email)
    try:
        account = db.execute(
            select(WebAccount).where(func.lower(WebAccount.email) == normalized)
        ).scalar_one_or_none()
    except Exception:
        logger.warning("Website login database lookup failed")
        raise
    if account is None:
        verify_dummy_password(password)
        raise AuthenticationError()
    if not verify_password(password, account.password_hash):
        raise AuthenticationError()
    if password_hash_needs_rehash(account.password_hash):
        try:
            account.password_hash = hash_password(password)
            db.commit()
        except Exception:
            db.rollback()
            logger.warning("Website password hash upgrade failed")
            raise
    return account

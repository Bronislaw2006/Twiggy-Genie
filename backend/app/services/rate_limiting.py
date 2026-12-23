"""Database-backed, cross-worker authentication rate limiting."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging

from sqlalchemy import case, delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.auth_rate_limit import AuthRateLimit

logger = logging.getLogger(__name__)


class RateLimitExceeded(Exception):
    pass


class RateLimitUnavailable(Exception):
    pass


def rate_limit_bucket(action: str, source: str) -> str:
    message = f"{action}:{source}".encode("utf-8")
    return hmac.new(
        settings.AUTH_RATE_LIMIT_KEY.encode("utf-8"),
        message,
        hashlib.sha256,
    ).hexdigest()


def enforce_rate_limit(
    db: Session,
    *,
    action: str,
    source: str,
    maximum: int,
) -> None:
    now = datetime.now(timezone.utc)
    window = timedelta(seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS)
    cutoff = now - window
    bucket = rate_limit_bucket(action, source)
    try:
        db.execute(
            delete(AuthRateLimit).where(AuthRateLimit.window_started_at <= cutoff)
        )
        stmt = insert(AuthRateLimit).values(
            bucket_hash=bucket,
            window_started_at=now,
            request_count=1,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[AuthRateLimit.bucket_hash],
            set_={
                "window_started_at": case(
                    (AuthRateLimit.window_started_at <= cutoff, now),
                    else_=AuthRateLimit.window_started_at,
                ),
                "request_count": case(
                    (AuthRateLimit.window_started_at <= cutoff, 1),
                    else_=AuthRateLimit.request_count + 1,
                ),
            },
        ).returning(AuthRateLimit.request_count)
        count = db.execute(stmt).scalar_one()
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Authentication rate limiter unavailable (%s)", type(exc).__name__)
        raise RateLimitUnavailable() from exc

    if count > maximum:
        raise RateLimitExceeded()

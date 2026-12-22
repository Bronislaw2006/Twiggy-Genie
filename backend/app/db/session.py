from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings


def _normalise_url(url: str) -> str:
    """Rewrite plain postgresql:// URLs to use the psycopg3 driver.

    Supabase (and many other hosted providers) supply connection strings
    beginning with 'postgresql://' or 'postgres://'.  SQLAlchemy requires an
    explicit driver prefix; we normalise both forms to 'postgresql+psycopg://'.
    """
    for plain in ("postgresql://", "postgres://"):
        if url.startswith(plain):
            return "postgresql+psycopg://" + url[len(plain):]
    return url


_engine = create_engine(
    _normalise_url(settings.DATABASE_URL),
    pool_pre_ping=True,
    # The engine is configured here but no connection is opened until a query
    # is actually executed — SQLAlchemy is lazy by default.
)

_SessionLocal = sessionmaker(
    bind=_engine,
    autoflush=False,
    autocommit=False,
    class_=Session,
)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a database session.

    Usage::

        @router.get("/example")
        def example(db: Session = Depends(get_db)) -> ...:
            ...
    """
    db = _SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_connectivity() -> dict[str, str]:
    """Execute SELECT 1 and return a plain success/failure dict.

    Credentials are never included in the returned value or in any exception
    message surfaced to callers.
    """
    try:
        with _engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"database": "ok"}
    except Exception:
        # Log the exception through the application's logging framework in a
        # real deployment.  We deliberately do not propagate the raw exception
        # to avoid leaking driver-level messages that may contain credentials.
        return {"database": "unavailable"}

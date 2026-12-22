from logging.config import fileConfig

from sqlalchemy import create_engine, pool
from alembic import context

from app.core.config import settings
from app.db.base import Base

# ---------------------------------------------------------------------------
# Alembic config object — provides access to values in alembic.ini.
# ---------------------------------------------------------------------------
config = context.config

# Set up Python logging as declared in alembic.ini.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# ---------------------------------------------------------------------------
# Metadata for autogenerate support.
# Importing app.models registers all ORM models with Base.metadata so that
# Alembic can diff them against the live schema during autogenerate.
# Add new model modules to app/models/__init__.py as they are created.
# ---------------------------------------------------------------------------
import app.models  # noqa: F401 — side-effect import, registers all models

target_metadata = Base.metadata


def _get_url() -> str:
    """Return the normalised database URL from application settings.

    Rewrites bare postgresql:// / postgres:// strings to use the psycopg3
    driver prefix that SQLAlchemy requires.  Credentials are never logged.
    """
    url: str = settings.DATABASE_URL
    for plain in ("postgresql://", "postgres://"):
        if url.startswith(plain):
            return "postgresql+psycopg://" + url[len(plain):]
    return url


def run_migrations_offline() -> None:
    """Run migrations without an active database connection.

    Alembic renders SQL to stdout instead of executing it.  Useful for
    generating scripts to be reviewed and run manually in production.
    """
    context.configure(
        url=_get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live database connection.

    NullPool is used so that Alembic does not hold any connections open after
    the migration completes — important in short-lived CLI contexts.
    The engine is disposed in a finally block so its resources are always
    released, even if connecting or running migrations raises an exception.
    """
    connectable = create_engine(
        _get_url(),
        poolclass=pool.NullPool,
    )

    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
            )

            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

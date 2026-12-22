from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base for all ORM models.

    Import this class in every model module and inherit from it.
    The metadata on this base is what Alembic will use for migrations.
    """

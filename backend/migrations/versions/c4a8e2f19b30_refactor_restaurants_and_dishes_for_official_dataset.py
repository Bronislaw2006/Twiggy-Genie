"""refactor restaurants and dishes for official dataset

Transitions ``restaurants`` and ``dishes`` from the unused synthetic UUID
schema (revision ``9f02ca1ced17``) to the official competition dataset schema
with string primary keys (``R001`` / ``D0001``).

Unrelated user and authentication tables (``users``, ``web_accounts``,
``mcp_tokens``, ``addresses``) are not modified or dropped.

Both ``upgrade()`` and ``downgrade()`` refuse to run in online mode if either
``restaurants`` or ``dishes`` already contains rows, preventing accidental data
loss.

Revision ID: c4a8e2f19b30
Revises: 9f02ca1ced17
Create Date: 2026-12-22 15:20:00.000000
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c4a8e2f19b30"
down_revision: Union[str, Sequence[str], None] = "9f02ca1ced17"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _ensure_tables_empty(action: str) -> None:
    """Abort if restaurants or dishes contain data (online mode only)."""
    if context.is_offline_mode():
        return
    bind = op.get_bind()
    for table_name in ("dishes", "restaurants"):
        count = bind.execute(sa.text(f"SELECT COUNT(*) FROM {table_name}")).scalar_one()
        if count > 0:
            raise RuntimeError(
                f"Cannot {action} migration {revision}: table '{table_name}' "
                f"is not empty ({count} row(s))."
            )


def upgrade() -> None:
    """Upgrade restaurants and dishes to the official dataset schema."""
    _ensure_tables_empty("upgrade")

    # Drop child table first to respect foreign key dependency.
    op.drop_index("ix_dishes_restaurant_id_is_available", table_name="dishes")
    op.drop_index("ix_dishes_restaurant_id", table_name="dishes")
    op.drop_table("dishes")

    op.drop_index("ix_restaurants_is_open_is_active", table_name="restaurants")
    op.drop_index("ix_restaurants_city", table_name="restaurants")
    op.drop_table("restaurants")

    op.create_table(
        "restaurants",
        sa.Column("id", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("city", sa.String(length=128), nullable=False),
        sa.Column("cuisine", sa.String(length=128), nullable=False),
        sa.Column(
            "description",
            sa.String(length=1024),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column("lat", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column("lng", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column("rating", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column("open_hours", sa.String(length=32), nullable=False),
        sa.Column("is_open", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("price_band", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "rating IS NULL OR (rating >= 0 AND rating <= 5)",
            name="ck_restaurants_rating_range",
        ),
        sa.CheckConstraint(
            "price_band >= 1 AND price_band <= 4",
            name="ck_restaurants_price_band_range",
        ),
        sa.CheckConstraint(
            "lat IS NULL OR (lat >= -90 AND lat <= 90)",
            name="ck_restaurants_lat_range",
        ),
        sa.CheckConstraint(
            "lng IS NULL OR (lng >= -180 AND lng <= 180)",
            name="ck_restaurants_lng_range",
        ),
        sa.CheckConstraint(
            "(lat IS NULL) = (lng IS NULL)",
            name="ck_restaurants_coords_paired",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_restaurants_city", "restaurants", ["city"], unique=False)
    op.create_index("ix_restaurants_cuisine", "restaurants", ["cuisine"], unique=False)
    op.create_index(
        "ix_restaurants_city_is_open", "restaurants", ["city", "is_open"], unique=False
    )

    op.create_table(
        "dishes",
        sa.Column("id", sa.String(length=16), nullable=False),
        sa.Column("restaurant_id", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("veg_type", sa.String(length=16), nullable=False),
        sa.Column(
            "jain_friendly", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column("spice_level", sa.Integer(), nullable=False),
        sa.Column(
            "allergens",
            postgresql.ARRAY(sa.String()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("prep_minutes", sa.Integer(), nullable=False),
        sa.Column("rating", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "veg_type IN ('veg', 'egg', 'nonveg')",
            name="ck_dishes_veg_type_valid",
        ),
        sa.CheckConstraint(
            "NOT jain_friendly OR veg_type = 'veg'",
            name="ck_dishes_jain_requires_veg",
        ),
        sa.CheckConstraint(
            "spice_level >= 0 AND spice_level <= 5",
            name="ck_dishes_spice_level_range",
        ),
        sa.CheckConstraint("price > 0", name="ck_dishes_price_positive"),
        sa.CheckConstraint(
            "prep_minutes > 0", name="ck_dishes_prep_minutes_positive"
        ),
        sa.CheckConstraint(
            "rating IS NULL OR (rating >= 0 AND rating <= 5)",
            name="ck_dishes_rating_range",
        ),
        sa.ForeignKeyConstraint(
            ["restaurant_id"], ["restaurants.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dishes_restaurant_id", "dishes", ["restaurant_id"], unique=False)
    op.create_index(
        "ix_dishes_restaurant_id_veg_type",
        "dishes",
        ["restaurant_id", "veg_type"],
        unique=False,
    )
    op.create_index("ix_dishes_jain_friendly", "dishes", ["jain_friendly"], unique=False)


def downgrade() -> None:
    """Restore previous UUID-based restaurants and dishes tables if empty."""
    _ensure_tables_empty("downgrade")

    op.drop_index("ix_dishes_jain_friendly", table_name="dishes")
    op.drop_index("ix_dishes_restaurant_id_veg_type", table_name="dishes")
    op.drop_index("ix_dishes_restaurant_id", table_name="dishes")
    op.drop_table("dishes")

    op.drop_index("ix_restaurants_city_is_open", table_name="restaurants")
    op.drop_index("ix_restaurants_cuisine", table_name="restaurants")
    op.drop_index("ix_restaurants_city", table_name="restaurants")
    op.drop_table("restaurants")

    op.create_table(
        "restaurants",
        sa.Column(
            "id",
            sa.UUID(as_uuid=False),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "description",
            sa.String(length=1024),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column("city", sa.String(length=128), nullable=False),
        sa.Column("address", sa.String(length=512), nullable=False),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column(
            "cuisines",
            postgresql.ARRAY(sa.String()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("rating", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column("total_ratings", sa.Integer(), server_default="0", nullable=False),
        sa.Column("average_preparation_time_minutes", sa.Integer(), nullable=False),
        sa.Column("is_open", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "average_preparation_time_minutes > 0",
            name="ck_restaurants_prep_time_positive",
        ),
        sa.CheckConstraint(
            "rating IS NULL OR (rating >= 0 AND rating <= 5)",
            name="ck_restaurants_rating_range",
        ),
        sa.CheckConstraint(
            "total_ratings >= 0",
            name="ck_restaurants_total_ratings_non_negative",
        ),
        sa.CheckConstraint(
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            name="ck_restaurants_latitude_range",
        ),
        sa.CheckConstraint(
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            name="ck_restaurants_longitude_range",
        ),
        sa.CheckConstraint(
            "(latitude IS NULL) = (longitude IS NULL)",
            name="ck_restaurants_coords_paired",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_restaurants_city", "restaurants", ["city"], unique=False)
    op.create_index(
        "ix_restaurants_is_open_is_active",
        "restaurants",
        ["is_open", "is_active"],
        unique=False,
    )

    op.create_table(
        "dishes",
        sa.Column(
            "id",
            sa.UUID(as_uuid=False),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("restaurant_id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column(
            "description",
            sa.String(length=1024),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column(
            "ingredients",
            postgresql.ARRAY(sa.String()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "allergens",
            postgresql.ARRAY(sa.String()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "dietary_tags",
            postgresql.ARRAY(sa.String()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("preparation_time_minutes", sa.Integer(), nullable=False),
        sa.Column("is_available", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "preparation_time_minutes > 0",
            name="ck_dishes_prep_time_positive",
        ),
        sa.CheckConstraint("price > 0", name="ck_dishes_price_positive"),
        sa.ForeignKeyConstraint(
            ["restaurant_id"], ["restaurants.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dishes_restaurant_id", "dishes", ["restaurant_id"], unique=False)
    op.create_index(
        "ix_dishes_restaurant_id_is_available",
        "dishes",
        ["restaurant_id", "is_available"],
        unique=False,
    )

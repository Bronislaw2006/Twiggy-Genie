"""add restaurant and dish tables

Revision ID: 9f02ca1ced17
Revises: f45dd20d30dd
Create Date: 2026-12-22 11:23:17.588629

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '9f02ca1ced17'
down_revision: Union[str, Sequence[str], None] = 'f45dd20d30dd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'restaurants',
        sa.Column('id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        # sa.text("''") produces the SQL fragment '' (empty string literal).
        sa.Column('description', sa.String(length=1024), server_default=sa.text("''"), nullable=False),
        sa.Column('city', sa.String(length=128), nullable=False),
        sa.Column('address', sa.String(length=512), nullable=False),
        sa.Column('latitude', sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column('longitude', sa.Numeric(precision=9, scale=6), nullable=True),
        # '{}' is valid PostgreSQL array literal syntax for an empty array.
        sa.Column('cuisines', postgresql.ARRAY(sa.String()), server_default='{}', nullable=False),
        sa.Column('rating', sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column('total_ratings', sa.Integer(), server_default='0', nullable=False),
        sa.Column('average_preparation_time_minutes', sa.Integer(), nullable=False),
        sa.Column('is_open', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('average_preparation_time_minutes > 0', name='ck_restaurants_prep_time_positive'),
        sa.CheckConstraint('rating IS NULL OR (rating >= 0 AND rating <= 5)', name='ck_restaurants_rating_range'),
        sa.CheckConstraint('total_ratings >= 0', name='ck_restaurants_total_ratings_non_negative'),
        sa.CheckConstraint('latitude IS NULL OR (latitude >= -90 AND latitude <= 90)', name='ck_restaurants_latitude_range'),
        sa.CheckConstraint('longitude IS NULL OR (longitude >= -180 AND longitude <= 180)', name='ck_restaurants_longitude_range'),
        sa.CheckConstraint('(latitude IS NULL) = (longitude IS NULL)', name='ck_restaurants_coords_paired'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_restaurants_city', 'restaurants', ['city'], unique=False)
    op.create_index('ix_restaurants_is_open_is_active', 'restaurants', ['is_open', 'is_active'], unique=False)

    op.create_table(
        'dishes',
        sa.Column('id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('restaurant_id', sa.UUID(as_uuid=False), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('description', sa.String(length=1024), server_default=sa.text("''"), nullable=False),
        sa.Column('price', sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column('ingredients', postgresql.ARRAY(sa.String()), server_default='{}', nullable=False),
        sa.Column('allergens', postgresql.ARRAY(sa.String()), server_default='{}', nullable=False),
        sa.Column('dietary_tags', postgresql.ARRAY(sa.String()), server_default='{}', nullable=False),
        sa.Column('preparation_time_minutes', sa.Integer(), nullable=False),
        sa.Column('is_available', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('preparation_time_minutes > 0', name='ck_dishes_prep_time_positive'),
        sa.CheckConstraint('price > 0', name='ck_dishes_price_positive'),
        sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_dishes_restaurant_id', 'dishes', ['restaurant_id'], unique=False)
    op.create_index('ix_dishes_restaurant_id_is_available', 'dishes', ['restaurant_id', 'is_available'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_dishes_restaurant_id_is_available', table_name='dishes')
    op.drop_index('ix_dishes_restaurant_id', table_name='dishes')
    op.drop_table('dishes')
    op.drop_index('ix_restaurants_is_open_is_active', table_name='restaurants')
    op.drop_index('ix_restaurants_city', table_name='restaurants')
    op.drop_table('restaurants')

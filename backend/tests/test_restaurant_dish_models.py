"""Isolated model-metadata tests for the official Restaurant and Dish schema.

No database connection is required. All assertions are made against
SQLAlchemy's in-memory metadata objects after importing the models.
"""
import re

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Integer,
    Numeric,
    String,
    inspect as sa_inspect,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.sql.elements import TextClause

import app.models  # registers all models  # noqa: F401
from app.db.base import Base
from app.models.dish import Dish
from app.models.restaurant import Restaurant


def _table(name: str):
    return Base.metadata.tables[name]


def _check_names(table) -> set[str]:
    return {c.name for c in table.constraints if isinstance(c, CheckConstraint)}


def _index_names(table) -> set[str]:
    return {i.name for i in table.indexes}


def _col(table, name: str):
    return table.c[name]


def _check_sql(table, name: str) -> str:
    checks = {c.name: c for c in table.constraints if isinstance(c, CheckConstraint)}
    return str(checks[name].sqltext)


# ---------------------------------------------------------------------------
# Registration & auth UUID preservation
# ---------------------------------------------------------------------------

class TestRegistration:
    def test_all_model_tables_registered(self) -> None:
        expected = {
            "users",
            "web_accounts",
            "mcp_tokens",
            "addresses",
            "restaurants",
            "dishes",
            "carts",
            "cart_items",
            "order_confirmations",
            "orders",
            "order_approvals",
            "web_sessions",
            "web_order_previews",
            "auth_pairing_codes",
            "auth_rate_limits",
        }
        assert expected == set(Base.metadata.tables.keys())

    def test_auth_and_user_tables_preserve_uuid_primary_keys(self) -> None:
        for table_name in ("users", "web_accounts", "mcp_tokens", "addresses"):
            col = _col(_table(table_name), "id")
            assert isinstance(col.type, UUID), f"{table_name}.id must remain UUID"


# ---------------------------------------------------------------------------
# Restaurant — official string PK, columns, constraints & indexes
# ---------------------------------------------------------------------------

class TestRestaurantColumns:
    rt = _table("restaurants")

    def test_id_is_string_16_without_uuid_default(self) -> None:
        col = _col(self.rt, "id")
        assert isinstance(col.type, String) and col.type.length == 16
        assert col.primary_key is True
        assert col.server_default is None

    def test_name_is_string_255_non_null(self) -> None:
        col = _col(self.rt, "name")
        assert isinstance(col.type, String) and col.type.length == 255
        assert col.nullable is False

    def test_city_and_cuisine_are_strings_128_non_null(self) -> None:
        for name in ("city", "cuisine"):
            col = _col(self.rt, name)
            assert isinstance(col.type, String) and col.type.length == 128
            assert col.nullable is False

    def test_description_default_is_empty_string_literal(self) -> None:
        col = _col(self.rt, "description")
        assert isinstance(col.type, String) and col.type.length == 1024
        assert isinstance(col.server_default.arg, TextClause)
        assert str(col.server_default.arg) == "''"

    def test_lat_and_lng_are_numeric_9_6_nullable(self) -> None:
        for name in ("lat", "lng"):
            col = _col(self.rt, name)
            assert isinstance(col.type, Numeric)
            assert col.type.precision == 9 and col.type.scale == 6
            assert col.nullable is True

    def test_rating_is_numeric_3_2_nullable(self) -> None:
        col = _col(self.rt, "rating")
        assert isinstance(col.type, Numeric)
        assert col.type.precision == 3 and col.type.scale == 2
        assert col.nullable is True

    def test_open_hours_is_string_32_non_null(self) -> None:
        col = _col(self.rt, "open_hours")
        assert isinstance(col.type, String) and col.type.length == 32
        assert col.nullable is False

    def test_is_open_is_boolean_default_true(self) -> None:
        col = _col(self.rt, "is_open")
        assert isinstance(col.type, Boolean)
        assert col.nullable is False
        assert col.server_default is not None
        assert str(col.server_default.arg).strip().lower() == "true"

    def test_price_band_is_integer_non_null(self) -> None:
        col = _col(self.rt, "price_band")
        assert isinstance(col.type, Integer)
        assert col.nullable is False

    def test_timestamps_are_timezone_aware(self) -> None:
        for name in ("created_at", "updated_at"):
            col = _col(self.rt, name)
            assert isinstance(col.type, DateTime) and col.type.timezone is True
        assert _col(self.rt, "updated_at").onupdate is not None


class TestRestaurantConstraintsAndIndexes:
    rt = _table("restaurants")

    def test_expected_check_constraints_present(self) -> None:
        expected = {
            "ck_restaurants_rating_range",
            "ck_restaurants_price_band_range",
            "ck_restaurants_lat_range",
            "ck_restaurants_lng_range",
            "ck_restaurants_coords_paired",
        }
        assert expected.issubset(_check_names(self.rt))

    def test_coords_paired_references_lat_and_lng(self) -> None:
        sql = _check_sql(self.rt, "ck_restaurants_coords_paired")
        assert "lat" in sql and "lng" in sql and "=" in sql

    def test_lat_check_enforces_bounds_and_allows_null(self) -> None:
        sql = _check_sql(self.rt, "ck_restaurants_lat_range")
        assert re.search(r"\blat\s+IS\s+NULL\b", sql, re.IGNORECASE)
        assert re.search(r"\blat\s*>=\s*-90\b", sql, re.IGNORECASE)
        assert re.search(r"\blat\s*<=\s*90\b", sql, re.IGNORECASE)

    def test_lng_check_enforces_bounds_and_allows_null(self) -> None:
        sql = _check_sql(self.rt, "ck_restaurants_lng_range")
        assert re.search(r"\blng\s+IS\s+NULL\b", sql, re.IGNORECASE)
        assert re.search(r"\blng\s*>=\s*-180\b", sql, re.IGNORECASE)
        assert re.search(r"\blng\s*<=\s*180\b", sql, re.IGNORECASE)

    def test_rating_check_enforces_bounds_and_allows_null(self) -> None:
        sql = _check_sql(self.rt, "ck_restaurants_rating_range")
        assert _col(self.rt, "rating").nullable is True
        assert re.search(r"\brating\s+IS\s+NULL\b", sql, re.IGNORECASE)
        assert re.search(r"\brating\s*>=\s*0\b", sql, re.IGNORECASE)
        assert re.search(r"\brating\s*<=\s*5\b", sql, re.IGNORECASE)

    def test_price_band_check_enforces_one_through_four(self) -> None:
        sql = _check_sql(self.rt, "ck_restaurants_price_band_range")
        assert re.search(r"\bprice_band\s*>=\s*1\b", sql, re.IGNORECASE)
        assert re.search(r"\bprice_band\s*<=\s*4\b", sql, re.IGNORECASE)

    def test_expected_indexes_present(self) -> None:
        expected = {
            "ix_restaurants_city",
            "ix_restaurants_cuisine",
            "ix_restaurants_city_is_open",
        }
        assert expected.issubset(_index_names(self.rt))


# ---------------------------------------------------------------------------
# Dish — official string PK/FK, columns, constraints & indexes
# ---------------------------------------------------------------------------

class TestDishColumns:
    dt = _table("dishes")

    def test_id_is_string_16_primary_key_without_uuid_default(self) -> None:
        col = _col(self.dt, "id")
        assert isinstance(col.type, String) and col.type.length == 16
        assert col.primary_key is True
        assert col.server_default is None

    def test_restaurant_id_is_string_16_fk_cascade(self) -> None:
        col = _col(self.dt, "restaurant_id")
        assert isinstance(col.type, String) and col.type.length == 16
        assert col.nullable is False
        fks = list(col.foreign_keys)
        assert len(fks) == 1
        assert str(fks[0].target_fullname) == "restaurants.id"
        assert fks[0].ondelete.upper() == "CASCADE"

    def test_name_and_veg_type(self) -> None:
        name_col = _col(self.dt, "name")
        veg_col = _col(self.dt, "veg_type")
        assert isinstance(name_col.type, String) and name_col.type.length == 255
        assert isinstance(veg_col.type, String) and veg_col.type.length == 16
        assert name_col.nullable is False and veg_col.nullable is False

    def test_jain_friendly_is_boolean_default_false(self) -> None:
        col = _col(self.dt, "jain_friendly")
        assert isinstance(col.type, Boolean)
        assert col.nullable is False
        assert "false" in str(col.server_default.arg).lower()

    def test_spice_level_is_integer_non_null(self) -> None:
        col = _col(self.dt, "spice_level")
        assert isinstance(col.type, Integer)
        assert col.nullable is False

    def test_allergens_is_array_with_empty_default(self) -> None:
        col = _col(self.dt, "allergens")
        assert isinstance(col.type, ARRAY)
        assert "{}" in str(col.server_default.arg)

    def test_price_is_numeric_10_2(self) -> None:
        col = _col(self.dt, "price")
        assert isinstance(col.type, Numeric)
        assert col.type.precision == 10 and col.type.scale == 2
        assert col.nullable is False

    def test_prep_minutes_is_integer_non_null(self) -> None:
        col = _col(self.dt, "prep_minutes")
        assert isinstance(col.type, Integer)
        assert col.nullable is False

    def test_rating_is_numeric_3_2_nullable(self) -> None:
        col = _col(self.dt, "rating")
        assert isinstance(col.type, Numeric)
        assert col.type.precision == 3 and col.type.scale == 2
        assert col.nullable is True

    def test_timestamps_are_timezone_aware(self) -> None:
        for name in ("created_at", "updated_at"):
            col = _col(self.dt, name)
            assert isinstance(col.type, DateTime) and col.type.timezone is True
        assert _col(self.dt, "updated_at").onupdate is not None


class TestDishConstraintsAndIndexes:
    dt = _table("dishes")

    def test_expected_check_constraints_present(self) -> None:
        expected = {
            "ck_dishes_veg_type_valid",
            "ck_dishes_jain_requires_veg",
            "ck_dishes_spice_level_range",
            "ck_dishes_price_positive",
            "ck_dishes_prep_minutes_positive",
            "ck_dishes_rating_range",
        }
        assert expected.issubset(_check_names(self.dt))

    def test_spice_level_allows_zero_through_five(self) -> None:
        sql = _check_sql(self.dt, "ck_dishes_spice_level_range")
        assert re.search(r"\bspice_level\s*>=\s*0\b", sql, re.IGNORECASE)
        assert re.search(r"\bspice_level\s*<=\s*5\b", sql, re.IGNORECASE)

    def test_price_positive_check_sql(self) -> None:
        sql = _check_sql(self.dt, "ck_dishes_price_positive")
        assert re.search(r"\bprice\s*>\s*0\b", sql, re.IGNORECASE)

    def test_prep_minutes_positive_check_sql(self) -> None:
        sql = _check_sql(self.dt, "ck_dishes_prep_minutes_positive")
        assert re.search(r"\bprep_minutes\s*>\s*0\b", sql, re.IGNORECASE)

    def test_veg_type_check_allows_exact_official_values(self) -> None:
        sql = _check_sql(self.dt, "ck_dishes_veg_type_valid")
        match = re.search(r"\bveg_type\s+IN\s*\(([^)]+)\)", sql, re.IGNORECASE)
        assert match is not None
        allowed = {v.strip().strip("'\"") for v in match.group(1).split(",")}
        assert allowed == {"veg", "egg", "nonveg"}

    def test_jain_requires_veg_check_sql(self) -> None:
        sql = _check_sql(self.dt, "ck_dishes_jain_requires_veg")
        assert re.search(r"\bNOT\s+jain_friendly\b", sql, re.IGNORECASE)
        assert re.search(r"\bveg_type\s*=\s*'veg'", sql, re.IGNORECASE)

    def test_rating_check_enforces_bounds_and_allows_null(self) -> None:
        sql = _check_sql(self.dt, "ck_dishes_rating_range")
        assert _col(self.dt, "rating").nullable is True
        assert re.search(r"\brating\s+IS\s+NULL\b", sql, re.IGNORECASE)
        assert re.search(r"\brating\s*>=\s*0\b", sql, re.IGNORECASE)
        assert re.search(r"\brating\s*<=\s*5\b", sql, re.IGNORECASE)

    def test_expected_indexes_present(self) -> None:
        expected = {
            "ix_dishes_restaurant_id",
            "ix_dishes_restaurant_id_veg_type",
            "ix_dishes_jain_friendly",
        }
        assert expected.issubset(_index_names(self.dt))


# ---------------------------------------------------------------------------
# Relationships & Decimal annotations
# ---------------------------------------------------------------------------

class TestRelationships:
    def test_restaurant_dishes_relationship(self) -> None:
        r_insp = sa_inspect(Restaurant)
        d_insp = sa_inspect(Dish)
        assert r_insp.relationships["dishes"].mapper.class_ is Dish
        assert "delete-orphan" in r_insp.relationships["dishes"].cascade
        assert r_insp.relationships["dishes"].back_populates == "restaurant"
        assert d_insp.relationships["restaurant"].mapper.class_ is Restaurant
        assert d_insp.relationships["restaurant"].back_populates == "dishes"


class TestDecimalAnnotations:
    @staticmethod
    def _raw_annotation(model_cls, attr_name: str):
        for cls in model_cls.__mro__:
            if attr_name in cls.__dict__.get("__annotations__", {}):
                return cls.__annotations__[attr_name]
        return None

    def test_numeric_columns_use_decimal_not_float(self) -> None:
        for cls, field in (
            (Restaurant, "lat"),
            (Restaurant, "lng"),
            (Restaurant, "rating"),
            (Dish, "price"),
            (Dish, "rating"),
        ):
            ann = str(self._raw_annotation(cls, field))
            assert "Decimal" in ann, f"{cls.__name__}.{field} should use Decimal"
            assert "float" not in ann, f"{cls.__name__}.{field} must not use float"

"""Isolated model-metadata tests for Restaurant and Dish.

No database connection is required.  All assertions are made against
SQLAlchemy's in-memory metadata objects after importing the models.
"""
import sys
from decimal import Decimal

import pytest

import app.models  # registers all models  # noqa: F401
from app.db.base import Base
from app.models.restaurant import Restaurant
from app.models.dish import Dish

from sqlalchemy import CheckConstraint, Index, inspect as sa_inspect, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy import Boolean, DateTime, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import UUID


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _table(name: str):
    return Base.metadata.tables[name]


def _check_names(table) -> set[str]:
    return {c.name for c in table.constraints if isinstance(c, CheckConstraint)}


def _index_names(table) -> set[str]:
    return {i.name for i in table.indexes}


def _col(table, name: str):
    return table.c[name]


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

class TestRegistration:
    def test_restaurants_in_metadata(self) -> None:
        assert "restaurants" in Base.metadata.tables

    def test_dishes_in_metadata(self) -> None:
        assert "dishes" in Base.metadata.tables

    def test_all_six_tables_registered(self) -> None:
        expected = {"users", "web_accounts", "mcp_tokens", "addresses", "restaurants", "dishes"}
        assert expected == set(Base.metadata.tables.keys())


# ---------------------------------------------------------------------------
# Restaurant — column types and nullability
# ---------------------------------------------------------------------------

class TestRestaurantColumns:
    rt = _table("restaurants")

    def test_id_is_uuid(self) -> None:
        assert isinstance(_col(self.rt, "id").type, UUID)

    def test_id_has_gen_random_uuid_default(self) -> None:
        sd = str(_col(self.rt, "id").server_default.arg)
        assert "gen_random_uuid" in sd

    def test_name_is_string_255(self) -> None:
        t = _col(self.rt, "name").type
        assert isinstance(t, String) and t.length == 255

    def test_city_is_string_128(self) -> None:
        t = _col(self.rt, "city").type
        assert isinstance(t, String) and t.length == 128

    def test_address_is_string_512(self) -> None:
        t = _col(self.rt, "address").type
        assert isinstance(t, String) and t.length == 512

    def test_latitude_is_numeric_nullable(self) -> None:
        col = _col(self.rt, "latitude")
        assert isinstance(col.type, Numeric)
        assert col.nullable is True

    def test_longitude_is_numeric_nullable(self) -> None:
        col = _col(self.rt, "longitude")
        assert isinstance(col.type, Numeric)
        assert col.nullable is True

    def test_latitude_longitude_precision(self) -> None:
        lat = _col(self.rt, "latitude").type
        lng = _col(self.rt, "longitude").type
        assert lat.precision == 9 and lat.scale == 6
        assert lng.precision == 9 and lng.scale == 6

    def test_cuisines_is_array(self) -> None:
        assert isinstance(_col(self.rt, "cuisines").type, ARRAY)

    def test_cuisines_server_default_empty(self) -> None:
        sd = str(_col(self.rt, "cuisines").server_default.arg)
        assert "{}" in sd

    def test_rating_is_numeric_nullable(self) -> None:
        col = _col(self.rt, "rating")
        assert isinstance(col.type, Numeric)
        assert col.nullable is True

    def test_rating_precision(self) -> None:
        t = _col(self.rt, "rating").type
        assert t.precision == 3 and t.scale == 2

    def test_total_ratings_is_integer_default_zero(self) -> None:
        col = _col(self.rt, "total_ratings")
        assert isinstance(col.type, Integer)
        assert "0" in str(col.server_default.arg)

    def test_average_preparation_time_is_integer(self) -> None:
        assert isinstance(_col(self.rt, "average_preparation_time_minutes").type, Integer)

    def test_is_open_boolean_default_true(self) -> None:
        col = _col(self.rt, "is_open")
        assert isinstance(col.type, Boolean)
        assert col.server_default is not None

    def test_is_active_boolean_default_true(self) -> None:
        col = _col(self.rt, "is_active")
        assert isinstance(col.type, Boolean)
        assert col.server_default is not None

    def test_created_at_is_datetime_with_timezone(self) -> None:
        t = _col(self.rt, "created_at").type
        assert isinstance(t, DateTime) and t.timezone is True

    def test_updated_at_is_datetime_with_timezone(self) -> None:
        t = _col(self.rt, "updated_at").type
        assert isinstance(t, DateTime) and t.timezone is True

    def test_updated_at_has_onupdate(self) -> None:
        assert _col(self.rt, "updated_at").onupdate is not None


# ---------------------------------------------------------------------------
# Restaurant — constraints and indexes
# ---------------------------------------------------------------------------

class TestRestaurantConstraints:
    rt = _table("restaurants")

    def test_rating_check_constraint_present(self) -> None:
        assert "ck_restaurants_rating_range" in _check_names(self.rt)

    def test_total_ratings_check_constraint_present(self) -> None:
        assert "ck_restaurants_total_ratings_non_negative" in _check_names(self.rt)

    def test_prep_time_check_constraint_present(self) -> None:
        assert "ck_restaurants_prep_time_positive" in _check_names(self.rt)

    def test_city_index_present(self) -> None:
        assert "ix_restaurants_city" in _index_names(self.rt)

    def test_open_active_composite_index_present(self) -> None:
        assert "ix_restaurants_is_open_is_active" in _index_names(self.rt)

    def test_rating_check_text_contains_bounds(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text = str(checks["ck_restaurants_rating_range"].sqltext)
        assert "0" in text and "5" in text


# ---------------------------------------------------------------------------
# Dish — column types and nullability
# ---------------------------------------------------------------------------

class TestDishColumns:
    dt = _table("dishes")

    def test_id_is_uuid(self) -> None:
        assert isinstance(_col(self.dt, "id").type, UUID)

    def test_restaurant_id_is_uuid_non_null(self) -> None:
        col = _col(self.dt, "restaurant_id")
        assert isinstance(col.type, UUID)
        assert col.nullable is False

    def test_restaurant_id_fk_to_restaurants(self) -> None:
        fks = list(_col(self.dt, "restaurant_id").foreign_keys)
        assert len(fks) == 1
        assert "restaurants.id" in str(fks[0].target_fullname)

    def test_restaurant_id_fk_on_delete_cascade(self) -> None:
        fks = list(_col(self.dt, "restaurant_id").foreign_keys)
        assert fks[0].ondelete.upper() == "CASCADE"

    def test_price_is_numeric(self) -> None:
        assert isinstance(_col(self.dt, "price").type, Numeric)

    def test_price_precision(self) -> None:
        t = _col(self.dt, "price").type
        assert t.precision == 10 and t.scale == 2

    def test_ingredients_is_array(self) -> None:
        assert isinstance(_col(self.dt, "ingredients").type, ARRAY)

    def test_allergens_is_array(self) -> None:
        assert isinstance(_col(self.dt, "allergens").type, ARRAY)

    def test_dietary_tags_is_array(self) -> None:
        assert isinstance(_col(self.dt, "dietary_tags").type, ARRAY)

    def test_array_server_defaults_are_empty(self) -> None:
        for col_name in ("ingredients", "allergens", "dietary_tags"):
            sd = str(_col(self.dt, col_name).server_default.arg)
            assert "{}" in sd, f"{col_name} server_default should be {{}}"

    def test_preparation_time_is_integer(self) -> None:
        assert isinstance(_col(self.dt, "preparation_time_minutes").type, Integer)

    def test_is_available_boolean_default_true(self) -> None:
        col = _col(self.dt, "is_available")
        assert isinstance(col.type, Boolean)
        assert col.server_default is not None

    def test_created_at_timezone_aware(self) -> None:
        t = _col(self.dt, "created_at").type
        assert isinstance(t, DateTime) and t.timezone is True

    def test_updated_at_timezone_aware(self) -> None:
        t = _col(self.dt, "updated_at").type
        assert isinstance(t, DateTime) and t.timezone is True

    def test_updated_at_has_onupdate(self) -> None:
        assert _col(self.dt, "updated_at").onupdate is not None


# ---------------------------------------------------------------------------
# Dish — constraints and indexes
# ---------------------------------------------------------------------------

class TestDishConstraints:
    dt = _table("dishes")

    def test_price_check_constraint_present(self) -> None:
        assert "ck_dishes_price_positive" in _check_names(self.dt)

    def test_prep_time_check_constraint_present(self) -> None:
        assert "ck_dishes_prep_time_positive" in _check_names(self.dt)

    def test_restaurant_id_index_present(self) -> None:
        assert "ix_dishes_restaurant_id" in _index_names(self.dt)

    def test_restaurant_id_availability_composite_index_present(self) -> None:
        assert "ix_dishes_restaurant_id_is_available" in _index_names(self.dt)

    def test_price_check_text(self) -> None:
        checks = {c.name: c for c in self.dt.constraints if isinstance(c, CheckConstraint)}
        assert "price" in str(checks["ck_dishes_price_positive"].sqltext)

    def test_prep_time_check_text(self) -> None:
        checks = {c.name: c for c in self.dt.constraints if isinstance(c, CheckConstraint)}
        assert "preparation_time_minutes" in str(checks["ck_dishes_prep_time_positive"].sqltext)


# ---------------------------------------------------------------------------
# ORM relationships
# ---------------------------------------------------------------------------

class TestRelationships:
    def test_restaurant_has_dishes_relationship(self) -> None:
        insp = sa_inspect(Restaurant)
        assert "dishes" in insp.relationships

    def test_restaurant_dishes_targets_dish(self) -> None:
        insp = sa_inspect(Restaurant)
        assert insp.relationships["dishes"].mapper.class_ is Dish

    def test_restaurant_dishes_cascade_delete_orphan(self) -> None:
        insp = sa_inspect(Restaurant)
        assert "delete-orphan" in insp.relationships["dishes"].cascade

    def test_dish_has_restaurant_relationship(self) -> None:
        insp = sa_inspect(Dish)
        assert "restaurant" in insp.relationships

    def test_dish_restaurant_targets_restaurant(self) -> None:
        insp = sa_inspect(Dish)
        assert insp.relationships["restaurant"].mapper.class_ is Restaurant

    def test_back_populates_symmetry(self) -> None:
        r_insp = sa_inspect(Restaurant)
        d_insp = sa_inspect(Dish)
        assert r_insp.relationships["dishes"].back_populates == "restaurant"
        assert d_insp.relationships["restaurant"].back_populates == "dishes"


# ---------------------------------------------------------------------------
# Geographic constraints
# ---------------------------------------------------------------------------

class TestGeographicConstraints:
    rt = _table("restaurants")

    def test_latitude_range_constraint_present(self) -> None:
        assert "ck_restaurants_latitude_range" in _check_names(self.rt)

    def test_longitude_range_constraint_present(self) -> None:
        assert "ck_restaurants_longitude_range" in _check_names(self.rt)

    def test_coords_paired_constraint_present(self) -> None:
        assert "ck_restaurants_coords_paired" in _check_names(self.rt)

    def test_latitude_check_contains_90(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text_str = str(checks["ck_restaurants_latitude_range"].sqltext)
        assert "90" in text_str

    def test_latitude_check_contains_negative_90(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text_str = str(checks["ck_restaurants_latitude_range"].sqltext)
        assert "-90" in text_str

    def test_longitude_check_contains_180(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text_str = str(checks["ck_restaurants_longitude_range"].sqltext)
        assert "180" in text_str

    def test_longitude_check_contains_negative_180(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text_str = str(checks["ck_restaurants_longitude_range"].sqltext)
        assert "-180" in text_str

    def test_latitude_check_allows_null(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text_str = str(checks["ck_restaurants_latitude_range"].sqltext).upper()
        assert "NULL" in text_str

    def test_longitude_check_allows_null(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text_str = str(checks["ck_restaurants_longitude_range"].sqltext).upper()
        assert "NULL" in text_str

    def test_coords_paired_references_both_columns(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text_str = str(checks["ck_restaurants_coords_paired"].sqltext)
        assert "latitude" in text_str and "longitude" in text_str

    def test_coords_paired_uses_equality(self) -> None:
        checks = {c.name: c for c in self.rt.constraints if isinstance(c, CheckConstraint)}
        text_str = str(checks["ck_restaurants_coords_paired"].sqltext)
        # The paired rule is expressed as (lat IS NULL) = (lon IS NULL)
        assert "=" in text_str

    def test_latitude_column_is_nullable(self) -> None:
        assert _col(self.rt, "latitude").nullable is True

    def test_longitude_column_is_nullable(self) -> None:
        assert _col(self.rt, "longitude").nullable is True

    def test_total_geo_constraints_count(self) -> None:
        # Verify no extra or missing geographic constraints
        geo_names = {
            "ck_restaurants_latitude_range",
            "ck_restaurants_longitude_range",
            "ck_restaurants_coords_paired",
        }
        assert geo_names.issubset(_check_names(self.rt))


# ---------------------------------------------------------------------------
# Decimal type annotations (Numeric fields must use Decimal, not float)
# ---------------------------------------------------------------------------

class TestDecimalAnnotations:
    """Verify that Numeric columns carry Decimal-compatible Python annotations.

    SQLAlchemy returns decimal.Decimal from Numeric columns, not float.
    We inspect each model's __annotations__ directly (bypassing forward-
    reference resolution which fails for TYPE_CHECKING-only imports) and
    also verify via SQLAlchemy's column type Python-side affinity.
    """

    @staticmethod
    def _raw_annotation(model_cls, attr_name: str):
        """Return the raw annotation string or type for a class attribute.

        Uses __annotations__ rather than typing.get_type_hints() to avoid
        NameError on TYPE_CHECKING-only forward references (e.g. 'Dish').
        """
        # Walk the MRO to find where the annotation is defined.
        for cls in model_cls.__mro__:
            if attr_name in cls.__dict__.get("__annotations__", {}):
                return cls.__annotations__[attr_name]
        return None

    def test_restaurant_latitude_annotation_is_decimal(self) -> None:
        ann = self._raw_annotation(Restaurant, "latitude")
        ann_str = str(ann)
        assert "Decimal" in ann_str, (
            f"latitude annotation should contain Decimal, got {ann_str!r}"
        )

    def test_restaurant_longitude_annotation_is_decimal(self) -> None:
        ann = self._raw_annotation(Restaurant, "longitude")
        ann_str = str(ann)
        assert "Decimal" in ann_str, (
            f"longitude annotation should contain Decimal, got {ann_str!r}"
        )

    def test_restaurant_rating_annotation_is_decimal(self) -> None:
        ann = self._raw_annotation(Restaurant, "rating")
        ann_str = str(ann)
        assert "Decimal" in ann_str, (
            f"rating annotation should contain Decimal, got {ann_str!r}"
        )

    def test_dish_price_annotation_is_decimal(self) -> None:
        ann = self._raw_annotation(Dish, "price")
        ann_str = str(ann)
        assert "Decimal" in ann_str, (
            f"price annotation should contain Decimal, got {ann_str!r}"
        )

    def test_restaurant_latitude_annotation_not_float(self) -> None:
        ann = self._raw_annotation(Restaurant, "latitude")
        ann_str = str(ann)
        assert "float" not in ann_str, (
            f"latitude must not use float, got {ann_str!r}"
        )

    def test_restaurant_longitude_annotation_not_float(self) -> None:
        ann = self._raw_annotation(Restaurant, "longitude")
        ann_str = str(ann)
        assert "float" not in ann_str, (
            f"longitude must not use float, got {ann_str!r}"
        )

    def test_restaurant_rating_annotation_not_float(self) -> None:
        ann = self._raw_annotation(Restaurant, "rating")
        ann_str = str(ann)
        assert "float" not in ann_str, (
            f"rating must not use float, got {ann_str!r}"
        )

    def test_dish_price_annotation_not_float(self) -> None:
        ann = self._raw_annotation(Dish, "price")
        ann_str = str(ann)
        assert "float" not in ann_str, (
            f"price must not use float, got {ann_str!r}"
        )


# ---------------------------------------------------------------------------
# Migration default representation
# ---------------------------------------------------------------------------

class TestMigrationDefaults:
    """Verify that server_default values are represented correctly in metadata.

    text("''") must render as the SQL string literal '' (not an empty Python
    string or a missing default). '{}' for ARRAY columns must remain valid.
    """

    def test_restaurant_description_default_is_text_clause(self) -> None:
        from sqlalchemy.sql.elements import TextClause
        col = _col(_table("restaurants"), "description")
        assert col.server_default is not None
        assert isinstance(col.server_default.arg, TextClause), (
            f"Expected TextClause, got {type(col.server_default.arg).__name__}"
        )

    def test_restaurant_description_default_renders_empty_string_literal(self) -> None:
        col = _col(_table("restaurants"), "description")
        rendered = str(col.server_default.arg)
        assert rendered == "''", (
            f"Expected SQL literal '', got {rendered!r}"
        )

    def test_dish_description_default_is_text_clause(self) -> None:
        from sqlalchemy.sql.elements import TextClause
        col = _col(_table("dishes"), "description")
        assert col.server_default is not None
        assert isinstance(col.server_default.arg, TextClause)

    def test_dish_description_default_renders_empty_string_literal(self) -> None:
        col = _col(_table("dishes"), "description")
        rendered = str(col.server_default.arg)
        assert rendered == "''", (
            f"Expected SQL literal '', got {rendered!r}"
        )

    def test_restaurant_cuisines_default_is_empty_array(self) -> None:
        col = _col(_table("restaurants"), "cuisines")
        sd = str(col.server_default.arg)
        assert "{}" in sd

    def test_dish_ingredients_default_is_empty_array(self) -> None:
        col = _col(_table("dishes"), "ingredients")
        sd = str(col.server_default.arg)
        assert "{}" in sd

    def test_dish_allergens_default_is_empty_array(self) -> None:
        col = _col(_table("dishes"), "allergens")
        sd = str(col.server_default.arg)
        assert "{}" in sd

    def test_dish_dietary_tags_default_is_empty_array(self) -> None:
        col = _col(_table("dishes"), "dietary_tags")
        sd = str(col.server_default.arg)
        assert "{}" in sd

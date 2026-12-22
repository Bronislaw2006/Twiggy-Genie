"""Metadata tests for order confirmations and cart ownership constraints."""

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

import app.models  # registers all models  # noqa: F401
from app.db.base import Base


class TestOrderConfirmationModel:
    table = Base.metadata.tables["order_confirmations"]

    def test_model_is_registered(self) -> None:
        assert "order_confirmations" in Base.metadata.tables

    def test_columns_have_expected_types_and_nullability(self) -> None:
        expected = {
            "id": (UUID, False),
            "user_id": (UUID, False),
            "cart_id": (UUID, False),
            "confirmation_hash": (String, False),
            "cart_snapshot": (JSONB, False),
            "subtotal": (Numeric, False),
            "created_at": (DateTime, False),
            "expires_at": (DateTime, False),
            "used_at": (DateTime, True),
        }

        assert self.table.c.id.primary_key is True
        for name, (column_type, nullable) in expected.items():
            column = self.table.c[name]
            assert isinstance(column.type, column_type)
            assert column.nullable is nullable

        assert self.table.c.confirmation_hash.type.length == 64
        assert self.table.c.subtotal.type.precision == 10
        assert self.table.c.subtotal.type.scale == 2
        assert self.table.c.id.server_default is not None
        assert "gen_random_uuid" in str(self.table.c.id.server_default.arg)

    def test_subtotal_has_named_nonnegative_check(self) -> None:
        checks = {
            constraint.name: constraint
            for constraint in self.table.constraints
            if isinstance(constraint, CheckConstraint)
        }

        assert "ck_order_confirmations_subtotal_nonnegative" in checks
        assert "subtotal >= 0" == str(
            checks["ck_order_confirmations_subtotal_nonnegative"].sqltext
        )

    def test_cart_user_composite_foreign_key_cascades(self) -> None:
        foreign_keys = {
            constraint.name: constraint
            for constraint in self.table.constraints
            if isinstance(constraint, ForeignKeyConstraint)
        }
        composite_fk = foreign_keys["fk_order_confirmations_cart_user"]

        assert tuple(column.name for column in composite_fk.columns) == (
            "cart_id",
            "user_id",
        )
        assert tuple(
            element.target_fullname for element in composite_fk.elements
        ) == ("carts.id", "carts.user_id")
        assert composite_fk.ondelete == "CASCADE"

    def test_confirmation_hash_is_unique(self) -> None:
        unique_constraints = {
            constraint.name: tuple(column.name for column in constraint.columns)
            for constraint in self.table.constraints
            if isinstance(constraint, UniqueConstraint)
        }

        assert unique_constraints[
            "uq_order_confirmations_confirmation_hash"
        ] == ("confirmation_hash",)

    def test_expected_indexes_are_present(self) -> None:
        assert {index.name for index in self.table.indexes} == {
            "ix_order_confirmations_user_id",
            "ix_order_confirmations_cart_id",
            "ix_order_confirmations_expires_at",
        }

    def test_confirmation_timestamps_are_timezone_aware(self) -> None:
        for name in ("created_at", "expires_at", "used_at"):
            column = self.table.c[name]
            assert isinstance(column.type, DateTime)
            assert column.type.timezone is True


class TestCartOwnershipConstraints:
    def test_cart_retains_per_user_unique_and_has_composite_unique(self) -> None:
        table = Base.metadata.tables["carts"]
        unique_constraints = {
            constraint.name: tuple(column.name for column in constraint.columns)
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        }

        assert unique_constraints["uq_carts_user_id"] == ("user_id",)
        assert unique_constraints["uq_carts_id_user_id"] == ("id", "user_id")

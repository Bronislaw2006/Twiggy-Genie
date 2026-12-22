"""Comprehensive isolated tests for M3 Phase 2, Part 2 — Cart Management.

Covers Cart / CartItem model metadata, cart service business logic (diet,
allergens, closed restaurants, Decimal math, replace_cart, rollback), and
authenticated Streamable HTTP MCP JSON-RPC calls for ``add_to_cart`` and
``view_cart``. Uses an in-memory SQLite database (no live Supabase required).
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp.server.auth.provider import AccessToken, TokenVerifier
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    JSON,
    MetaData,
    Numeric,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.mcp.auth import MCP_REQUIRED_SCOPE, hash_bearer_token
from app.mcp.server import create_mcp_app, create_mcp_server
from app.services import cart as cart_service
from app.services import order_preview as preview_service

_INIT_PAYLOAD = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "pytest-client", "version": "1.0.0"},
    },
}

_MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}

USER_VEG = "a1111111-1111-4111-8111-111111111111"
USER_JAIN = "b2222222-2222-4222-8222-222222222222"
USER_EGG = "c3333333-3333-4333-8333-333333333333"
USER_NONVEG = "d4444444-4444-4444-8444-444444444444"


class _SqliteListSession:
    """Thin wrapper decoding SQLite JSON strings read via PG ARRAY columns."""

    def __init__(self, real_session) -> None:
        self._real = real_session

    def _decode_row(self, row):
        data = dict(row)
        alg = data.get("allergens")
        if isinstance(alg, list) and alg and alg[0] == "[" and alg[-1] == "]":
            try:
                parsed = json.loads("".join(alg))
                if isinstance(parsed, list):
                    data["allergens"] = parsed
            except json.JSONDecodeError:
                pass
        return data

    def get_bind(self):
        return self._real.get_bind()

    def execute(self, stmt, *args, **kwargs):
        result = self._real.execute(stmt, *args, **kwargs)
        orig_mappings = result.mappings

        def _fixed_mappings():
            mapping_res = orig_mappings()
            orig_all = mapping_res.all
            orig_first = mapping_res.first

            mapping_res.all = lambda: [self._decode_row(r) for r in orig_all()]
            mapping_res.first = lambda: (
                None if (r := orig_first()) is None else self._decode_row(r)
            )
            return mapping_res

        result.mappings = _fixed_mappings
        return result

    def add(self, obj) -> None:
        self._real.add(obj)

    def flush(self) -> None:
        self._real.flush()

    def commit(self) -> None:
        self._real.commit()

    def rollback(self) -> None:
        self._real.rollback()

    def close(self) -> None:
        self._real.close()


class _StaticTokenVerifier(TokenVerifier):
    def __init__(self, token_to_user: dict[str, str]) -> None:
        self._map = {hash_bearer_token(tok): uid for tok, uid in token_to_user.items()}

    async def verify_token(self, token: str) -> AccessToken | None:
        digest = hash_bearer_token(token)
        uid = self._map.get(digest)
        if uid is None:
            return None
        return AccessToken(
            token=digest,
            client_id=uid,
            subject=uid,
            scopes=[MCP_REQUIRED_SCOPE],
        )


def _make_cart_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    md = MetaData()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    users = Table(
        "users",
        md,
        Column("id", UUID(as_uuid=False), primary_key=True),
        Column("diet", String(16), nullable=False),
        Column("allergens", JSON, nullable=False),
        Column("city", String(128), nullable=True),
        Column("default_budget", Integer, nullable=True),
        Column("created_at", DateTime(timezone=True), nullable=False, default=now),
        Column("updated_at", DateTime(timezone=True), nullable=False, default=now),
    )
    restaurants = Table(
        "restaurants",
        md,
        Column("id", String(16), primary_key=True),
        Column("name", String(255), nullable=False),
        Column("city", String(128), nullable=False),
        Column("cuisine", String(128), nullable=False),
        Column("description", String(1024), nullable=False),
        Column("lat", Numeric(9, 6), nullable=True),
        Column("lng", Numeric(9, 6), nullable=True),
        Column("rating", Numeric(3, 2), nullable=True),
        Column("open_hours", String(32), nullable=False),
        Column("is_open", Boolean, nullable=False),
        Column("price_band", Integer, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, default=now),
        Column("updated_at", DateTime(timezone=True), nullable=False, default=now),
    )
    dishes = Table(
        "dishes",
        md,
        Column("id", String(16), primary_key=True),
        Column("restaurant_id", String(16), ForeignKey("restaurants.id"), nullable=False),
        Column("name", String(255), nullable=False),
        Column("veg_type", String(16), nullable=False),
        Column("jain_friendly", Boolean, nullable=False),
        Column("spice_level", Integer, nullable=False),
        Column("allergens", JSON, nullable=False),
        Column("price", Numeric(10, 2), nullable=False),
        Column("prep_minutes", Integer, nullable=False),
        Column("rating", Numeric(3, 2), nullable=True),
        Column("created_at", DateTime(timezone=True), nullable=False, default=now),
        Column("updated_at", DateTime(timezone=True), nullable=False, default=now),
    )
    carts = Table(
        "carts",
        md,
        Column("id", UUID(as_uuid=False), primary_key=True),
        Column("user_id", UUID(as_uuid=False), ForeignKey("users.id"), unique=True, nullable=False),
        Column("restaurant_id", String(16), ForeignKey("restaurants.id"), nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        UniqueConstraint("id", "user_id", name="uq_carts_id_user_id"),
    )
    cart_items = Table(
        "cart_items",
        md,
        Column("id", UUID(as_uuid=False), primary_key=True),
        Column("cart_id", UUID(as_uuid=False), ForeignKey("carts.id", ondelete="CASCADE"), nullable=False),
        Column("dish_id", String(16), ForeignKey("dishes.id"), nullable=False),
        Column("quantity", Integer, nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        UniqueConstraint("cart_id", "dish_id", name="uq_cart_items_cart_dish"),
    )
    Table(
        "order_confirmations",
        md,
        Column("id", UUID(as_uuid=False), primary_key=True),
        Column("user_id", UUID(as_uuid=False), nullable=False),
        Column("cart_id", UUID(as_uuid=False), nullable=False),
        Column("confirmation_hash", String(64), nullable=False),
        Column("cart_snapshot", JSON, nullable=False),
        Column("subtotal", Numeric(10, 2), nullable=False),
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        Column("used_at", DateTime(timezone=True), nullable=True),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(
            ["cart_id", "user_id"],
            ["carts.id", "carts.user_id"],
            name="fk_order_confirmations_cart_user",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "confirmation_hash",
            name="uq_order_confirmations_confirmation_hash",
        ),
    )
    md.create_all(engine)

    tokens = {
        uid: secrets.token_hex(32)
        for uid in (USER_VEG, USER_JAIN, USER_EGG, USER_NONVEG)
    }
    with engine.begin() as conn:
        conn.execute(
            users.insert(),
            [
                {"id": USER_VEG, "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "default_budget": 500},
                {"id": USER_JAIN, "diet": "jain", "allergens": [], "city": "Bengaluru", "default_budget": 500},
                {"id": USER_EGG, "diet": "eggetarian", "allergens": ["dairy"], "city": "Bengaluru", "default_budget": 500},
                {"id": USER_NONVEG, "diet": "nonveg", "allergens": ["shellfish"], "city": "Bengaluru", "default_budget": 500},
            ],
        )
        conn.execute(
            restaurants.insert(),
            [
                {"id": "R001", "name": "South Spice", "city": "Bengaluru", "cuisine": "South Indian", "description": "Fresh.", "lat": Decimal("12.971600"), "lng": Decimal("77.594600"), "rating": Decimal("4.60"), "open_hours": "10:00-23:00", "is_open": True, "price_band": 2},
                {"id": "R002", "name": "North Feast", "city": "Bengaluru", "cuisine": "North Indian", "description": "Tandoor.", "lat": Decimal("12.972600"), "lng": Decimal("77.595600"), "rating": Decimal("4.40"), "open_hours": "10:00-23:00", "is_open": True, "price_band": 2},
                {"id": "R003", "name": "Closed Diner", "city": "Bengaluru", "cuisine": "South Indian", "description": "Closed.", "lat": Decimal("12.973600"), "lng": Decimal("77.596600"), "rating": Decimal("4.10"), "open_hours": "18:00-02:00", "is_open": False, "price_band": 1},
            ],
        )
        conn.execute(
            dishes.insert(),
            [
                {"id": "D0001", "restaurant_id": "R001", "name": "Idli Sambar", "veg_type": "veg", "jain_friendly": True, "spice_level": 1, "allergens": [], "price": Decimal("120.50"), "prep_minutes": 10, "rating": Decimal("4.80")},
                {"id": "D0002", "restaurant_id": "R001", "name": "Masala Dosa", "veg_type": "veg", "jain_friendly": False, "spice_level": 2, "allergens": ["dairy"], "price": Decimal("180.25"), "prep_minutes": 15, "rating": Decimal("4.50")},
                {"id": "D0003", "restaurant_id": "R001", "name": "Peanut Chutney", "veg_type": "veg", "jain_friendly": False, "spice_level": 2, "allergens": ["peanut"], "price": Decimal("90.00"), "prep_minutes": 8, "rating": Decimal("4.30")},
                {"id": "D0004", "restaurant_id": "R001", "name": "Egg Dosa", "veg_type": "egg", "jain_friendly": False, "spice_level": 3, "allergens": ["egg"], "price": Decimal("210.00"), "prep_minutes": 14, "rating": Decimal("4.40")},
                {"id": "D0005", "restaurant_id": "R001", "name": "Chicken Fry", "veg_type": "nonveg", "jain_friendly": False, "spice_level": 4, "allergens": [], "price": Decimal("320.00"), "prep_minutes": 20, "rating": Decimal("4.60")},
                {"id": "D0006", "restaurant_id": "R001", "name": "Prawn Masala", "veg_type": "nonveg", "jain_friendly": False, "spice_level": 4, "allergens": ["shellfish"], "price": Decimal("420.00"), "prep_minutes": 22, "rating": Decimal("4.70")},
                {"id": "D0007", "restaurant_id": "R002", "name": "Dal Tadka", "veg_type": "veg", "jain_friendly": True, "spice_level": 2, "allergens": [], "price": Decimal("240.00"), "prep_minutes": 18, "rating": Decimal("4.50")},
                {"id": "D0008", "restaurant_id": "R003", "name": "Plain Dosa", "veg_type": "veg", "jain_friendly": True, "spice_level": 1, "allergens": [], "price": Decimal("100.00"), "prep_minutes": 10, "rating": Decimal("4.10")},
            ],
        )

    raw_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    sf = lambda: _SqliteListSession(raw_factory())
    return engine, md, sf, tokens


@pytest.fixture()
def cart_db():
    return _make_cart_db()


def _read_confirmation_rows(md, session_factory):
    db = session_factory()
    try:
        return db.execute(select(md.tables["order_confirmations"])).mappings().all()
    finally:
        db.rollback()
        db.close()


# ---------------------------------------------------------------------------
# 1. Model metadata checks
# ---------------------------------------------------------------------------

class TestCartModelMetadata:
    def test_carts_and_cart_items_registered_with_constraints(self) -> None:
        assert "carts" in Base.metadata.tables
        assert "cart_items" in Base.metadata.tables

        carts = Base.metadata.tables["carts"]
        items = Base.metadata.tables["cart_items"]

        assert isinstance(carts.c.id.type, UUID)
        assert isinstance(carts.c.user_id.type, UUID)
        assert isinstance(carts.c.restaurant_id.type, String)
        assert carts.c.restaurant_id.type.length == 16
        assert any(
            isinstance(c, UniqueConstraint) and c.name == "uq_carts_user_id"
            for c in carts.constraints
        )

        assert isinstance(items.c.id.type, UUID)
        assert isinstance(items.c.cart_id.type, UUID)
        assert isinstance(items.c.dish_id.type, String)
        assert items.c.dish_id.type.length == 16
        assert any(
            isinstance(c, UniqueConstraint) and c.name == "uq_cart_items_cart_dish"
            for c in items.constraints
        )
        assert any(
            isinstance(c, CheckConstraint) and c.name == "ck_cart_items_quantity_positive"
            for c in items.constraints
        )
        cart_fk = list(items.c.cart_id.foreign_keys)[0]
        assert cart_fk.ondelete.upper() == "CASCADE"


# ---------------------------------------------------------------------------
# 2. Cart service behavior
# ---------------------------------------------------------------------------

class TestCartService:
    def test_user_row_lock_precedes_first_cart_quantity_and_replacement_mutations(
        self, cart_db
    ) -> None:
        _, _, sf, _ = cart_db
        statements = []

        class _RecordingSession:
            def __init__(self) -> None:
                self._real_session = sf()

            def execute(self, statement, *args, **kwargs):
                statements.append(statement)
                return self._real_session.execute(statement, *args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._real_session, name)

        def _assert_user_lock_is_first_query() -> None:
            assert statements
            first_sql = str(statements[0].compile(dialect=postgresql.dialect()))
            assert "FROM users" in first_sql
            assert "FOR UPDATE" in first_sql

        first_add = cart_service.add_to_cart(
            user_id=USER_VEG,
            dish_id="D0001",
            session_factory=_RecordingSession,
        )
        _assert_user_lock_is_first_query()
        assert any("carts" in str(statement) for statement in statements[1:])
        assert first_add.total_quantity == 1

        statements.clear()
        incremented = cart_service.add_to_cart(
            user_id=USER_VEG,
            dish_id="D0001",
            quantity=1,
            session_factory=_RecordingSession,
        )
        _assert_user_lock_is_first_query()
        assert incremented.items[0].quantity == 2

        statements.clear()
        replaced = cart_service.add_to_cart(
            user_id=USER_VEG,
            dish_id="D0007",
            replace_cart=True,
            session_factory=_RecordingSession,
        )
        _assert_user_lock_is_first_query()
        assert [item.dish_id for item in replaced.items] == ["D0007"]

    def test_missing_user_is_rejected_before_cart_queries(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        statements = []
        real_session = sf()

        class _RecordingSession:
            def execute(self, statement, *args, **kwargs):
                statements.append(statement)
                return real_session.execute(statement, *args, **kwargs)

            def __getattr__(self, name):
                return getattr(real_session, name)

        with pytest.raises(cart_service.CartUserNotFoundError, match="user was not found"):
            cart_service.add_to_cart(
                user_id="eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                dish_id="D0001",
                session_factory=_RecordingSession,
            )

        assert len(statements) == 1
        assert "users" in str(statements[0])

    def test_empty_cart_response(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        resp = cart_service.view_cart(user_id=USER_VEG, session_factory=sf)
        assert resp.is_empty is True
        assert resp.cart_id is None
        assert resp.items == []
        assert resp.subtotal == Decimal("0.00")

    def test_add_multiple_dishes_increment_quantity_and_decimal_totals(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        r1 = cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0001", quantity=2, session_factory=sf)
        assert r1.is_empty is False
        assert r1.restaurant.id == "R001"
        assert r1.total_quantity == 2
        assert r1.subtotal == Decimal("241.00")

        # Add second dish from same restaurant.
        r2 = cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0002", quantity=1, session_factory=sf)
        assert len(r2.items) == 2
        assert r2.total_quantity == 3
        assert r2.subtotal == Decimal("421.25")

        # Re-add first dish → increments quantity instead of duplicating row.
        r3 = cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0001", quantity=1, session_factory=sf)
        assert len(r3.items) == 2
        d1 = next(i for i in r3.items if i.dish_id == "D0001")
        assert d1.quantity == 3
        assert d1.line_total == Decimal("361.50")
        assert r3.subtotal == Decimal("541.75")

    def test_different_restaurant_rejected_by_default_and_replaced_when_explicit(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0001", quantity=2, session_factory=sf)

        with pytest.raises(cart_service.RestaurantConflictError, match="replace_cart=true"):
            cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0007", quantity=1, session_factory=sf)

        # Previous cart remains intact after rejected switch.
        unchanged = cart_service.view_cart(user_id=USER_VEG, session_factory=sf)
        assert unchanged.restaurant.id == "R001"
        assert unchanged.total_quantity == 2

        # Explicit replace_cart=True clears previous items and switches restaurant.
        replaced = cart_service.add_to_cart(
            user_id=USER_VEG,
            dish_id="D0007",
            quantity=1,
            replace_cart=True,
            session_factory=sf,
        )
        assert replaced.restaurant.id == "R002"
        assert [i.dish_id for i in replaced.items] == ["D0007"]
        assert replaced.subtotal == Decimal("240.00")

    def test_diet_and_allergen_rules_enforced_for_all_four_diets(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        # Veg: rejects peanut, egg, nonveg.
        with pytest.raises(cart_service.AllergenViolationError, match="peanut"):
            cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0003", session_factory=sf)
        with pytest.raises(cart_service.DietaryViolationError):
            cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0004", session_factory=sf)
        with pytest.raises(cart_service.DietaryViolationError):
            cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0005", session_factory=sf)

        # Jain: rejects non-jain veg dish (D0002), accepts jain veg (D0001).
        with pytest.raises(cart_service.DietaryViolationError, match="Jain"):
            cart_service.add_to_cart(user_id=USER_JAIN, dish_id="D0002", session_factory=sf)
        assert cart_service.add_to_cart(user_id=USER_JAIN, dish_id="D0001", session_factory=sf).total_quantity == 1

        # Eggetarian: allows egg (D0004), rejects dairy allergen (D0002) and nonveg (D0005).
        assert cart_service.add_to_cart(user_id=USER_EGG, dish_id="D0004", session_factory=sf).total_quantity == 1
        with pytest.raises(cart_service.AllergenViolationError, match="dairy"):
            cart_service.add_to_cart(user_id=USER_EGG, dish_id="D0002", session_factory=sf)
        with pytest.raises(cart_service.DietaryViolationError):
            cart_service.add_to_cart(user_id=USER_EGG, dish_id="D0005", session_factory=sf)

        # Nonveg: allows chicken (D0005), rejects shellfish allergen (D0006).
        assert cart_service.add_to_cart(user_id=USER_NONVEG, dish_id="D0005", session_factory=sf).total_quantity == 1
        with pytest.raises(cart_service.AllergenViolationError, match="shellfish"):
            cart_service.add_to_cart(user_id=USER_NONVEG, dish_id="D0006", session_factory=sf)

    def test_closed_restaurant_unknown_dish_and_invalid_quantities_rejected(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        with pytest.raises(cart_service.RestaurantClosedError):
            cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0008", session_factory=sf)

        with pytest.raises(cart_service.DishNotFoundError):
            cart_service.add_to_cart(user_id=USER_VEG, dish_id="D9999", session_factory=sf)

        for bad_qty in (0, -2, 21):
            with pytest.raises(cart_service.CartValidationError):
                cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0001", quantity=bad_qty, session_factory=sf)

        # Resulting quantity overflow after increment is also rejected.
        cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0001", quantity=18, session_factory=sf)
        with pytest.raises(cart_service.CartValidationError, match="cannot exceed 20"):
            cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0001", quantity=5, session_factory=sf)

    def test_view_cart_flags_ineligible_items_without_modifying_cart(self, cart_db) -> None:
        engine, md, sf, _ = cart_db
        restaurants = md.tables["restaurants"]
        cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0001", quantity=1, session_factory=sf)

        # Close restaurant after item was added.
        with engine.begin() as conn:
            conn.execute(update(restaurants).where(restaurants.c.id == "R001").values(is_open=False))

        viewed = cart_service.view_cart(user_id=USER_VEG, session_factory=sf)
        assert viewed.is_empty is False
        assert viewed.has_ineligible_items is True
        assert viewed.items[0].is_eligible is False
        assert viewed.restaurant.accepts_orders is False
        assert "No items were modified" in viewed.message

    def test_user_isolation(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        cart_service.add_to_cart(user_id=USER_VEG, dish_id="D0001", quantity=2, session_factory=sf)
        other_cart = cart_service.view_cart(user_id=USER_JAIN, session_factory=sf)
        assert other_cart.is_empty is True

        # Jain user modifying their own cart does not affect Veg user's cart.
        cart_service.add_to_cart(user_id=USER_JAIN, dish_id="D0007", quantity=1, session_factory=sf)
        veg_cart = cart_service.view_cart(user_id=USER_VEG, session_factory=sf)
        assert veg_cart.restaurant.id == "R001"
        assert veg_cart.total_quantity == 2

    def test_transaction_rollback_on_failure(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        # Wrap a real session so flush raises OperationalError after cart.add.
        failing_session = MagicMock(wraps=sf())
        failing_session.flush.side_effect = OperationalError("INSERT", {}, Exception("boom"))

        with pytest.raises(OperationalError):
            cart_service.add_to_cart(
                user_id=USER_VEG,
                dish_id="D0001",
                quantity=1,
                session_factory=lambda: failing_session,
            )

        failing_session.rollback.assert_called_once()
        failing_session.commit.assert_not_called()
        failing_session.close.assert_called_once()
        # No cart row persisted.
        assert cart_service.view_cart(user_id=USER_VEG, session_factory=sf).is_empty is True


class TestOrderPreviewService:
    @staticmethod
    def _add_cart_item(session_factory, user_id=USER_VEG, dish_id="D0001", quantity=1):
        return cart_service.add_to_cart(
            user_id=user_id,
            dish_id=dish_id,
            quantity=quantity,
            session_factory=session_factory,
        )

    def test_user_lock_is_the_first_query(self, cart_db) -> None:
        _, _, sf, _ = cart_db
        statements = []

        class _RecordingSession:
            def __init__(self) -> None:
                self._real_session = sf()

            def execute(self, statement, *args, **kwargs):
                statements.append(statement)
                return self._real_session.execute(statement, *args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._real_session, name)

        self._add_cart_item(sf)
        preview_service.preview_order(
            user_id=USER_VEG,
            session_factory=_RecordingSession,
        )

        first_sql = str(statements[0].compile(dialect=postgresql.dialect()))
        assert "FROM users" in first_sql
        assert "FOR UPDATE" in first_sql
        assert any("carts" in str(statement) for statement in statements[1:])

    def test_missing_user_and_missing_or_empty_cart_are_rejected(self, cart_db) -> None:
        engine, md, sf, _ = cart_db
        with pytest.raises(preview_service.OrderPreviewUserNotFoundError):
            preview_service.preview_order(
                user_id="eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                session_factory=sf,
            )

        with pytest.raises(preview_service.OrderPreviewCartNotFoundError):
            preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

        self._add_cart_item(sf)
        with engine.begin() as conn:
            conn.execute(delete(md.tables["cart_items"]))

        with pytest.raises(preview_service.OrderPreviewEmptyCartError):
            preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

    def test_closed_restaurant_is_rejected(self, cart_db) -> None:
        engine, md, sf, _ = cart_db
        self._add_cart_item(sf)
        with engine.begin() as conn:
            conn.execute(
                update(md.tables["restaurants"])
                .where(md.tables["restaurants"].c.id == "R001")
                .values(is_open=False)
            )
        with pytest.raises(preview_service.OrderPreviewInvalidCartError, match="closed"):
            preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

    def test_missing_dish_is_rejected(self, cart_db) -> None:
        engine, md, sf, _ = cart_db
        self._add_cart_item(sf)
        with engine.begin() as conn:
            conn.execute(
                update(md.tables["cart_items"])
                .values(dish_id="D9999")
            )
        with pytest.raises(
            preview_service.OrderPreviewInvalidCartError,
            match="no longer available",
        ):
            preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

    def test_diet_violation_is_rejected(self, cart_db) -> None:
        engine, md, sf, _ = cart_db
        self._add_cart_item(sf)
        with engine.begin() as conn:
            conn.execute(
                update(md.tables["dishes"])
                .where(md.tables["dishes"].c.id == "D0001")
                .values(veg_type="egg")
            )
        with pytest.raises(preview_service.OrderPreviewInvalidCartError):
            preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

    def test_jain_violation_is_rejected(self, cart_db) -> None:
        engine, md, sf, _ = cart_db
        self._add_cart_item(sf, user_id=USER_JAIN)
        with engine.begin() as conn:
            conn.execute(
                update(md.tables["dishes"])
                .where(md.tables["dishes"].c.id == "D0001")
                .values(jain_friendly=False)
            )
        with pytest.raises(preview_service.OrderPreviewInvalidCartError):
            preview_service.preview_order(user_id=USER_JAIN, session_factory=sf)

    def test_allergen_violation_is_rejected(self, cart_db) -> None:
        engine, md, sf, _ = cart_db
        self._add_cart_item(sf)
        with engine.begin() as conn:
            conn.execute(
                update(md.tables["dishes"])
                .where(md.tables["dishes"].c.id == "D0001")
                .values(allergens=["peanut"])
            )
        with pytest.raises(preview_service.OrderPreviewInvalidCartError):
            preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

    def test_decimal_preview_snapshot_expiry_and_cart_immutability(self, cart_db) -> None:
        _, md, sf, _ = cart_db
        self._add_cart_item(sf, quantity=2)
        cart_rows_before = _read_confirmation_rows(md, sf)

        preview = preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

        assert preview.subtotal == Decimal("241.00")
        assert preview.items[0].unit_price == Decimal("120.50")
        assert preview.items[0].line_total == Decimal("241.00")
        assert preview.items[0].quantity == 2
        assert preview.requires_additional_confirmation is False
        assert preview.expires_at - preview.created_at == timedelta(minutes=10)
        assert cart_rows_before == []

        db = sf()
        try:
            cart_items = db.execute(select(md.tables["cart_items"])).mappings().all()
            confirmations = (
                db.execute(select(md.tables["order_confirmations"]))
                .mappings()
                .all()
            )
        finally:
            db.rollback()
            db.close()
        assert cart_items[0]["quantity"] == 2
        assert len(confirmations) == 1
        snapshot = confirmations[0]["cart_snapshot"]
        assert snapshot["restaurant"]["id"] == "R001"
        assert snapshot["restaurant"]["name"] == "South Spice"
        assert snapshot["items"] == [
            {
                "dish_id": "D0001",
                "quantity": 2,
                "unit_price": "120.50",
                "line_total": "241.00",
                "validation": {
                    "veg_type": "veg",
                    "jain_friendly": True,
                    "dish_allergens": [],
                    "eligible_for_profile": True,
                },
            }
        ]
        assert snapshot["validation"] == {
            "diet": "veg",
            "excluded_allergens": ["peanut"],
            "restaurant_is_open": True,
        }
        assert confirmations[0]["expires_at"] - confirmations[0]["created_at"] == timedelta(
            minutes=10
        )

    def test_only_confirmation_hash_is_persisted(self, cart_db) -> None:
        _, md, sf, _ = cart_db
        self._add_cart_item(sf)
        preview = preview_service.preview_order(user_id=USER_VEG, session_factory=sf)
        confirmations = _read_confirmation_rows(md, sf)

        assert len(confirmations) == 1
        assert confirmations[0]["confirmation_hash"] == hashlib.sha256(
            preview.confirmation_id.encode("utf-8")
        ).hexdigest()
        assert confirmations[0]["confirmation_hash"] != preview.confirmation_id

    @pytest.mark.parametrize(
        ("price", "requires_confirmation"),
        [("2000.00", False), ("2000.01", True)],
    )
    def test_two_thousand_boundary_and_high_value_requirement(
        self, cart_db, price: str, requires_confirmation: bool
    ) -> None:
        engine, md, sf, _ = cart_db
        with engine.begin() as conn:
            conn.execute(
                update(md.tables["dishes"])
                .where(md.tables["dishes"].c.id == "D0001")
                .values(price=Decimal(price))
            )
        self._add_cart_item(sf)

        preview = preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

        assert preview.subtotal == Decimal(price)
        assert preview.requires_additional_confirmation is requires_confirmation
        if requires_confirmation:
            assert "separate explicit human approval" in preview.message

    def test_new_preview_invalidates_older_unused_confirmation(self, cart_db) -> None:
        _, md, sf, _ = cart_db
        self._add_cart_item(sf)
        first = preview_service.preview_order(user_id=USER_VEG, session_factory=sf)
        second = preview_service.preview_order(user_id=USER_VEG, session_factory=sf)
        confirmations = _read_confirmation_rows(md, sf)

        assert first.confirmation_id != second.confirmation_id
        assert len(confirmations) == 1
        assert confirmations[0]["confirmation_hash"] == hashlib.sha256(
            second.confirmation_id.encode("utf-8")
        ).hexdigest()

    def test_cart_mutation_invalidates_unused_confirmation(self, cart_db) -> None:
        _, md, sf, _ = cart_db
        self._add_cart_item(sf)
        preview_service.preview_order(user_id=USER_VEG, session_factory=sf)
        assert len(_read_confirmation_rows(md, sf)) == 1

        self._add_cart_item(sf, quantity=1)

        assert _read_confirmation_rows(md, sf) == []

    def test_previous_confirmation_is_restored_when_new_preview_rolls_back(
        self, cart_db
    ) -> None:
        _, md, sf, _ = cart_db
        self._add_cart_item(sf)
        first = preview_service.preview_order(user_id=USER_VEG, session_factory=sf)
        failing_session = MagicMock(wraps=sf())
        failing_session.flush.side_effect = OperationalError(
            "INSERT",
            {},
            Exception("private database detail"),
        )

        with pytest.raises(preview_service.OrderPreviewUnavailableError) as error:
            preview_service.preview_order(
                user_id=USER_VEG,
                session_factory=lambda: failing_session,
            )

        assert "private database detail" not in str(error.value)
        failing_session.rollback.assert_called_once()
        failing_session.commit.assert_not_called()
        rows = _read_confirmation_rows(md, sf)
        assert len(rows) == 1
        assert rows[0]["confirmation_hash"] == hashlib.sha256(
            first.confirmation_id.encode("utf-8")
        ).hexdigest()

    def test_confirmations_are_isolated_by_authenticated_user(self, cart_db) -> None:
        _, md, sf, _ = cart_db
        self._add_cart_item(sf, user_id=USER_VEG)
        preview = preview_service.preview_order(user_id=USER_VEG, session_factory=sf)

        with pytest.raises(preview_service.OrderPreviewCartNotFoundError):
            preview_service.preview_order(user_id=USER_JAIN, session_factory=sf)

        rows = _read_confirmation_rows(md, sf)
        assert len(rows) == 1
        assert rows[0]["user_id"] == USER_VEG
        assert rows[0]["confirmation_hash"] == hashlib.sha256(
            preview.confirmation_id.encode("utf-8")
        ).hexdigest()


# ---------------------------------------------------------------------------
# 3. Authenticated Streamable HTTP MCP JSON-RPC integration
# ---------------------------------------------------------------------------

class TestMCPCartEndpoints:
    def test_five_tools_registered_and_cart_flow_over_mcp(self, cart_db) -> None:
        _, _, sf, tokens = cart_db
        token_to_user = {tok: uid for uid, tok in tokens.items()}
        server = create_mcp_server(
            token_verifier=_StaticTokenVerifier(token_to_user),
            session_factory=sf,
            public_url="http://testserver",
            allowed_hosts=["testserver", "localhost", "127.0.0.1"],
            json_response=True,
        )
        sub_app = create_mcp_app(server)

        @asynccontextmanager
        async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
            async with server.session_manager.run():
                yield

        app = FastAPI(lifespan=_lifespan)
        app.mount("/", sub_app)

        def _call(client: TestClient, user_id: str, method: str, params: dict, req_id: int):
            headers = {**_MCP_HEADERS, "Authorization": f"Bearer {tokens[user_id]}"}
            init_resp = client.post("/mcp", json=_INIT_PAYLOAD, headers=headers)
            assert init_resp.status_code == 200
            headers["mcp-session-id"] = init_resp.headers["mcp-session-id"]
            return client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
                headers=headers,
            )

        with TestClient(app) as client:
            # Unauthenticated call rejected with 401.
            assert client.post("/mcp", json=_INIT_PAYLOAD, headers=_MCP_HEADERS).status_code == 401

            # Exactly five tools registered.
            tools_resp = _call(client, USER_VEG, "tools/list", {}, 2)
            assert tools_resp.status_code == 200
            tool_names = {t["name"] for t in tools_resp.json()["result"]["tools"]}
            assert tool_names == {
                "search_restaurants",
                "get_menu",
                "add_to_cart",
                "view_cart",
                "preview_order",
            }
            tools_by_name = {
                tool["name"]: tool
                for tool in tools_resp.json()["result"]["tools"]
            }
            assert tools_by_name["preview_order"]["inputSchema"]["properties"] == {}

            # add_to_cart over MCP JSON-RPC.
            add_resp = _call(
                client,
                USER_VEG,
                "tools/call",
                {"name": "add_to_cart", "arguments": {"dish_id": "D0001", "quantity": 2}},
                3,
            )
            assert add_resp.status_code == 200
            add_payload = json.loads(add_resp.json()["result"]["content"][0]["text"])
            assert add_payload["subtotal"] == "241.00"
            assert add_payload["total_quantity"] == 2
            assert isinstance(add_payload["items"][0]["unit_price"], str)

            # view_cart returns USER_VEG's cart.
            view_resp = _call(
                client, USER_VEG, "tools/call", {"name": "view_cart", "arguments": {}}, 4
            )
            assert view_resp.status_code == 200
            view_payload = json.loads(view_resp.json()["result"]["content"][0]["text"])
            assert view_payload["is_empty"] is False
            assert view_payload["subtotal"] == "241.00"

            preview_resp = _call(
                client,
                USER_VEG,
                "tools/call",
                {"name": "preview_order", "arguments": {}},
                5,
            )
            assert preview_resp.status_code == 200
            preview_payload = json.loads(
                preview_resp.json()["result"]["content"][0]["text"]
            )
            assert preview_payload["subtotal"] == "241.00"
            assert preview_payload["requires_additional_confirmation"] is False
            assert len(preview_payload["confirmation_id"]) > 0

            # USER_JAIN sees empty cart (strict isolation).
            jain_view = _call(
                client, USER_JAIN, "tools/call", {"name": "view_cart", "arguments": {}}, 6
            )
            assert jain_view.status_code == 200
            jain_payload = json.loads(jain_view.json()["result"]["content"][0]["text"])
            assert jain_payload["is_empty"] is True

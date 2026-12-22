"""Idempotent database seeder for the official Twiggy Genie dataset.

Reads ``data/official/restaurants.json`` and ``data/official/dishes.json``,
validates both datasets using ``seed_validator.validate()`` before opening any
database connection, coerces numeric values to ``Decimal``, preserves official
string IDs (``R001``–``R120``, ``D0001``–``D3000``) and restaurant descriptions
verbatim, and synchronises records into PostgreSQL using SQLAlchemy Core.

Usage:
    python data/scripts/seed_db.py --dry-run
    python data/scripts/seed_db.py
    python data/scripts/seed_db.py --force   # required for production/staging
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Table, bindparam, func, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

# Ensure sibling validator module is importable even when imported by path.
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from seed_validator import ValidationError, validate  # noqa: E402

# ---------------------------------------------------------------------------
# Paths and constants
# ---------------------------------------------------------------------------

REPO_ROOT = _SCRIPTS_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
OFFICIAL_DATA_DIR = REPO_ROOT / "data" / "official"
RESTAURANTS_JSON = OFFICIAL_DATA_DIR / "restaurants.json"
DISHES_JSON = OFFICIAL_DATA_DIR / "dishes.json"

PROTECTED_ENVS: frozenset[str] = frozenset({"production", "staging"})
UPDATE_BATCH_SIZE = 500

RESTAURANT_COMPARE_FIELDS: tuple[str, ...] = (
    "name",
    "city",
    "cuisine",
    "description",
    "lat",
    "lng",
    "rating",
    "open_hours",
    "is_open",
    "price_band",
)
RESTAURANT_FETCH_COLUMNS: tuple[str, ...] = ("id",) + RESTAURANT_COMPARE_FIELDS

DISH_COMPARE_FIELDS: tuple[str, ...] = (
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
)
DISH_FETCH_COLUMNS: tuple[str, ...] = ("id",) + DISH_COMPARE_FIELDS


# ---------------------------------------------------------------------------
# Exceptions and result types
# ---------------------------------------------------------------------------

class EnvironmentGuardError(RuntimeError):
    """Raised when attempting to run against a protected environment."""


@dataclass(frozen=True)
class TableDiff:
    """Planned write operations for a single table (never includes deletes)."""

    to_insert: list[dict[str, Any]]
    to_update: list[dict[str, Any]]
    unchanged: int

    @property
    def inserted_count(self) -> int:
        return len(self.to_insert)

    @property
    def updated_count(self) -> int:
        return len(self.to_update)


@dataclass(frozen=True)
class SeedResult:
    """Aggregate counts across both seeded tables."""

    restaurants: TableDiff
    dishes: TableDiff
    dry_run: bool


# ---------------------------------------------------------------------------
# Environment guard
# ---------------------------------------------------------------------------

def normalise_env(raw_env: str | None) -> str:
    """Normalise an APP_ENV string with strip + lower."""
    return (raw_env or "").strip().lower()


def check_env_guard(raw_env: str | None, force: bool) -> str:
    """Block production and staging unless ``--force`` is explicitly set.

    Returns the normalised environment name.
    """
    env = normalise_env(raw_env)
    if env in PROTECTED_ENVS and not force:
        raise EnvironmentGuardError(
            f"Refusing to run seeder in APP_ENV='{env}' without --force."
        )
    return env


# ---------------------------------------------------------------------------
# JSON loading and coercion
# ---------------------------------------------------------------------------

def load_seed_files(
    restaurants_path: Path = RESTAURANTS_JSON,
    dishes_path: Path = DISHES_JSON,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read both official seed JSON files from disk."""
    with open(restaurants_path, encoding="utf-8") as f:
        restaurants = json.load(f)
    with open(dishes_path, encoding="utf-8") as f:
        dishes = json.load(f)
    return restaurants, dishes


def coerce_decimal(value: Any) -> Decimal | None:
    """Convert a JSON number or numeric string to ``Decimal``."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def coerce_restaurant(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a validated official restaurant dict to DB-ready Python types.

    Preserves ``id`` and ``description`` (including prompt-injection payloads)
    verbatim.
    """
    return {
        "id": raw["id"],
        "name": raw["name"],
        "city": raw["city"],
        "cuisine": raw["cuisine"],
        "description": raw["description"],
        "lat": coerce_decimal(raw["lat"]),
        "lng": coerce_decimal(raw["lng"]),
        "rating": coerce_decimal(raw["rating"]),
        "open_hours": raw["open_hours"],
        "is_open": raw["is_open"],
        "price_band": raw["price_band"],
    }


def coerce_dish(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a validated official dish dict to DB-ready Python types.

    Preserves ``id`` and ``restaurant_id`` verbatim.
    """
    return {
        "id": raw["id"],
        "restaurant_id": raw["restaurant_id"],
        "name": raw["name"],
        "veg_type": raw["veg_type"],
        "jain_friendly": raw["jain_friendly"],
        "spice_level": raw["spice_level"],
        "allergens": list(raw["allergens"]),
        "price": coerce_decimal(raw["price"]),
        "prep_minutes": raw["prep_minutes"],
        "rating": coerce_decimal(raw["rating"]),
    }


def coerce_datasets(
    raw_restaurants: Sequence[Mapping[str, Any]],
    raw_dishes: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Coerce both validated datasets to DB-ready Python types."""
    return (
        [coerce_restaurant(r) for r in raw_restaurants],
        [coerce_dish(d) for d in raw_dishes],
    )


# ---------------------------------------------------------------------------
# Field-by-field comparison and diffing
# ---------------------------------------------------------------------------

def _values_equal(left: Any, right: Any) -> bool:
    """Compare two field values cleanly, handling None, Decimal, and lists."""
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, Decimal) or isinstance(right, Decimal):
        return coerce_decimal(left) == coerce_decimal(right)
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return list(left) == list(right)
    return left == right


def records_equal(
    incoming: Mapping[str, Any],
    existing: Mapping[str, Any],
    fields: tuple[str, ...],
) -> bool:
    """Return True if all compared fields match between incoming and existing."""
    return all(_values_equal(incoming.get(f), existing.get(f)) for f in fields)


def compute_diff(
    incoming_records: Sequence[dict[str, Any]],
    existing_by_id: Mapping[str, Mapping[str, Any]],
    fields: tuple[str, ...],
) -> TableDiff:
    """Split incoming records into inserts, updates, and unchanged counts.

    Existing database records absent from ``incoming_records`` are preserved
    and never deleted.
    """
    to_insert: list[dict[str, Any]] = []
    to_update: list[dict[str, Any]] = []
    unchanged = 0

    for record in incoming_records:
        existing = existing_by_id.get(record["id"])
        if existing is None:
            to_insert.append(record)
        elif records_equal(record, existing, fields):
            unchanged += 1
        else:
            to_update.append(record)

    return TableDiff(to_insert=to_insert, to_update=to_update, unchanged=unchanged)


# ---------------------------------------------------------------------------
# SQLAlchemy Core database helpers
# ---------------------------------------------------------------------------

def _iter_batches(
    items: Sequence[dict[str, Any]],
    batch_size: int = UPDATE_BATCH_SIZE,
) -> Iterable[Sequence[dict[str, Any]]]:
    """Yield slices of ``items`` of at most ``batch_size`` elements."""
    for start in range(0, len(items), batch_size):
        yield items[start : start + batch_size]


def fetch_existing_rows(
    conn: Connection,
    table: Table,
    columns: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    """Fetch only the required columns from ``table`` in a single SELECT."""
    stmt = select(*(table.c[col] for col in columns))
    rows = conn.execute(stmt).mappings()
    return {row["id"]: dict(row) for row in rows}


def build_batched_update_stmt(table: Table, fields: tuple[str, ...]) -> Any:
    """Build a SQLAlchemy Core UPDATE statement safe for executemany.

    Uses ``bindparam("target_id")`` in the WHERE clause so it never collides
    with column names, and never modifies ``id`` or ``created_at``.
    """
    values: dict[str, Any] = {field: bindparam(field) for field in fields}
    if "updated_at" in table.c:
        values["updated_at"] = func.now()
    return (
        table.update()
        .where(table.c.id == bindparam("target_id"))
        .values(**values)
    )


def apply_table_diff(
    conn: Connection,
    table: Table,
    diff: TableDiff,
    fields: tuple[str, ...],
    batch_size: int = UPDATE_BATCH_SIZE,
) -> None:
    """Apply bulk inserts and batched updates for a single table.

    Never executes DELETE statements and never modifies ``id`` or ``created_at``.
    """
    if diff.to_insert:
        conn.execute(table.insert(), diff.to_insert)

    if diff.to_update:
        update_stmt = build_batched_update_stmt(table, fields)
        for batch in _iter_batches(diff.to_update, batch_size):
            params = [
                {"target_id": rec["id"], **{field: rec[field] for field in fields}}
                for rec in batch
            ]
            conn.execute(update_stmt, params)


def seed_database(
    engine: Engine,
    restaurants_table: Table,
    dishes_table: Table,
    restaurants: Sequence[dict[str, Any]],
    dishes: Sequence[dict[str, Any]],
    *,
    dry_run: bool = False,
    batch_size: int = UPDATE_BATCH_SIZE,
) -> SeedResult:
    """Compute diffs and optionally apply them inside a single transaction.

    - In ``dry_run=True`` mode: opens an explicit transaction, executes
      ``SET TRANSACTION READ ONLY`` before any ``SELECT``, never executes
      ``INSERT``/``UPDATE``/``DELETE``, and always rolls back.
    - In ``dry_run=False`` mode: runs all reads, bulk inserts (restaurants
      before dishes), and batched updates inside one atomic transaction.
      Any failure rolls back all changes.
    """
    if dry_run:
        with engine.connect() as conn:
            trans = conn.begin()
            try:
                conn.execute(text("SET TRANSACTION READ ONLY"))
                existing_restaurants = fetch_existing_rows(
                    conn, restaurants_table, RESTAURANT_FETCH_COLUMNS
                )
                existing_dishes = fetch_existing_rows(
                    conn, dishes_table, DISH_FETCH_COLUMNS
                )
                restaurant_diff = compute_diff(
                    restaurants, existing_restaurants, RESTAURANT_COMPARE_FIELDS
                )
                dish_diff = compute_diff(
                    dishes, existing_dishes, DISH_COMPARE_FIELDS
                )
                return SeedResult(
                    restaurants=restaurant_diff,
                    dishes=dish_diff,
                    dry_run=True,
                )
            finally:
                trans.rollback()

    with engine.begin() as conn:
        existing_restaurants = fetch_existing_rows(
            conn, restaurants_table, RESTAURANT_FETCH_COLUMNS
        )
        existing_dishes = fetch_existing_rows(
            conn, dishes_table, DISH_FETCH_COLUMNS
        )
        restaurant_diff = compute_diff(
            restaurants, existing_restaurants, RESTAURANT_COMPARE_FIELDS
        )
        dish_diff = compute_diff(
            dishes, existing_dishes, DISH_COMPARE_FIELDS
        )

        # Restaurants must be inserted before dishes due to FK constraint.
        apply_table_diff(
            conn, restaurants_table, restaurant_diff, RESTAURANT_COMPARE_FIELDS, batch_size
        )
        apply_table_diff(
            conn, dishes_table, dish_diff, DISH_COMPARE_FIELDS, batch_size
        )

    return SeedResult(
        restaurants=restaurant_diff,
        dishes=dish_diff,
        dry_run=False,
    )


# ---------------------------------------------------------------------------
# Summary formatting
# ---------------------------------------------------------------------------

def format_summary(result: SeedResult) -> str:
    """Format a concise human-readable seeding summary."""
    prefix = "[DRY RUN] " if result.dry_run else ""
    return "\n".join([
        f"{prefix}Seed summary:",
        (
            f"  restaurants: inserted={result.restaurants.inserted_count}, "
            f"updated={result.restaurants.updated_count}, "
            f"unchanged={result.restaurants.unchanged}"
        ),
        (
            f"  dishes:      inserted={result.dishes.inserted_count}, "
            f"updated={result.dishes.updated_count}, "
            f"unchanged={result.dishes.unchanged}"
        ),
    ])


# ---------------------------------------------------------------------------
# App integration (lazy so unit tests never load .env or build an engine)
# ---------------------------------------------------------------------------

def _load_app_resources() -> tuple[Any, Engine, Table, Table]:
    """Import application settings, engine, and SQLAlchemy Core table objects."""
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from app.core.config import settings
    from app.db.session import _engine
    from app.models.dish import Dish
    from app.models.restaurant import Restaurant

    return settings, _engine, Restaurant.__table__, Dish.__table__


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Idempotently seed official Twiggy Genie restaurants and dishes."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Calculate database differences in a read-only transaction without writing.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Required to run against production or staging environments.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # 1. Read and validate complete official datasets before any DB interaction.
    try:
        raw_restaurants, raw_dishes = load_seed_files()
    except OSError:
        print("ERROR: Failed to read official seed JSON files.", file=sys.stderr)
        return 1
    except json.JSONDecodeError:
        print("ERROR: Official seed JSON file contains invalid JSON.", file=sys.stderr)
        return 1

    try:
        validate(raw_restaurants, raw_dishes)
    except ValidationError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    restaurants, dishes = coerce_datasets(raw_restaurants, raw_dishes)

    # 2. Load application settings & engine, then enforce environment guard.
    try:
        settings, engine, restaurants_table, dishes_table = _load_app_resources()
    except Exception:
        print(
            "ERROR: Failed to load application configuration or database engine.",
            file=sys.stderr,
        )
        return 1

    try:
        check_env_guard(settings.APP_ENV, force=args.force)
    except EnvironmentGuardError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    # 3. Execute dry-run or atomic live seed with credential-safe errors.
    try:
        result = seed_database(
            engine=engine,
            restaurants_table=restaurants_table,
            dishes_table=dishes_table,
            restaurants=restaurants,
            dishes=dishes,
            dry_run=args.dry_run,
        )
    except SQLAlchemyError as exc:
        print(
            f"ERROR: Database operation failed ({type(exc).__name__}); "
            "transaction rolled back. (Raw exception suppressed to protect credentials.)",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:
        print(
            f"ERROR: Seeder failed unexpectedly ({type(exc).__name__}); "
            "transaction rolled back. (Raw exception suppressed to protect credentials.)",
            file=sys.stderr,
        )
        return 1

    print(format_summary(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

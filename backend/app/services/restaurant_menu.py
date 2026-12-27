"""Reusable restaurant discovery and menu query services.

All queries:
- Run inside read-only transactions (``SET TRANSACTION READ ONLY`` on PostgreSQL).
- Reuse the application's shared SQLAlchemy session factory.
- Enforce strict authenticated-user diet and allergen rules server-side.
- Keep ``Decimal`` precision intact for prices and ratings (never float).
- Avoid N+1 queries by loading qualifying dishes in a single batched query.
- Preserve restaurant descriptions verbatim as untrusted data.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Generator
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import and_, func, select, text
from sqlalchemy.orm import Session

from app.db.session import _SessionLocal
from app.models.dish import Dish
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.menu import (
    DishSummary,
    MenuResponse,
    RestaurantSummary,
    SearchRestaurantsResponse,
)

logger = logging.getLogger(__name__)

MAX_RESTAURANT_LIMIT = 50
DEFAULT_RESTAURANT_LIMIT = 20
MAX_MENU_LIMIT = 100
DEFAULT_MENU_LIMIT = 25

_DIET_ALLOWED_VEG_TYPES: dict[str, tuple[str, ...]] = {
    "veg": ("veg",),
    "jain": ("veg",),
    "eggetarian": ("veg", "egg"),
    "nonveg": ("veg", "egg", "nonveg"),
}

_ETA_MISSING_COORDS_NOTE = (
    "ETA cannot yet be estimated because delivery destination coordinates "
    "(lat/lng) are not available on the user's saved addresses. "
    "Dish preparation times are available via get_menu."
)


class DiscoveryError(Exception):
    """Base error for restaurant discovery and menu operations."""


class UserNotFoundError(DiscoveryError):
    """Raised when the authenticated user UUID does not exist in ``users``."""


class RestaurantNotFoundError(DiscoveryError):
    """Raised when a requested restaurant ID does not exist."""


class ValidationInputError(DiscoveryError):
    """Raised when caller-supplied filter inputs fail validation."""


def _normalise_allergens(raw_allergens: Any) -> list[str]:
    if not raw_allergens:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_allergens:
        if isinstance(item, str):
            norm = item.strip().lower()
            if norm and norm not in seen:
                seen.add(norm)
                result.append(norm)
    return result


def _allergen_metadata_is_complete(raw_allergens: Any) -> bool:
    return isinstance(raw_allergens, list) and all(
        isinstance(item, str) and bool(item.strip())
        for item in raw_allergens
    )


def _parse_decimal(
    value: Decimal | str | int | None,
    *,
    field_name: str,
    min_value: Decimal | None = None,
    max_value: Decimal | None = None,
    strictly_positive: bool = False,
) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValidationInputError(f"{field_name} must be a valid decimal number.")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationInputError(
            f"{field_name} must be a valid decimal number."
        ) from exc
    if not dec.is_finite():
        raise ValidationInputError(f"{field_name} must be a finite number.")
    if strictly_positive and dec <= 0:
        raise ValidationInputError(f"{field_name} must be greater than 0.")
    if min_value is not None and dec < min_value:
        raise ValidationInputError(f"{field_name} must be >= {min_value}.")
    if max_value is not None and dec > max_value:
        raise ValidationInputError(f"{field_name} must be <= {max_value}.")
    return dec


def _validate_int_bounds(
    value: int,
    *,
    field_name: str,
    min_value: int,
    max_value: int,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationInputError(f"{field_name} must be an integer.")
    if value < min_value or value > max_value:
        raise ValidationInputError(
            f"{field_name} must be between {min_value} and {max_value}."
        )
    return value


@contextmanager
def _read_only_session(
    session_factory: Callable[[], Session],
) -> Generator[Session, None, None]:
    """Open a read-only SQLAlchemy session and always roll back & close it."""
    db = session_factory()
    try:
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            db.execute(text("SET TRANSACTION READ ONLY"))
        yield db
    finally:
        try:
            db.rollback()
        except Exception as exc:
            logger.warning("Read-only session rollback failed (%s)", type(exc).__name__)
        try:
            db.close()
        except Exception as exc:
            logger.warning("Read-only session close failed (%s)", type(exc).__name__)


def _diet_clause(diet: str):
    if diet not in _DIET_ALLOWED_VEG_TYPES:
        raise ValidationInputError(f"Unsupported diet profile: {diet!r}.")
    allowed = _DIET_ALLOWED_VEG_TYPES[diet]
    if diet == "jain":
        return and_(Dish.veg_type == "veg", Dish.jain_friendly.is_(True))
    return Dish.veg_type.in_(allowed)


def _has_forbidden_allergen(
    dish_allergens: list[str] | None,
    forbidden_set: set[str],
) -> bool:
    if not _allergen_metadata_is_complete(dish_allergens):
        return True
    if not forbidden_set:
        return False
    return any(
        isinstance(item, str) and item.strip().lower() in forbidden_set
        for item in dish_allergens
    )


def _profile_conflicts(
    *,
    diet: str,
    forbidden_allergens: set[str],
    veg_type: str,
    jain_friendly: bool,
    dish_allergens: Any,
) -> list[str]:
    conflicts: list[str] = []
    if diet == "jain":
        if veg_type != "veg" or not jain_friendly:
            conflicts.append("Does not satisfy the saved Jain diet preference.")
    elif veg_type not in _DIET_ALLOWED_VEG_TYPES[diet]:
        conflicts.append(
            f"Dish type '{veg_type}' does not satisfy the saved "
            f"'{diet}' diet preference."
        )

    if not _allergen_metadata_is_complete(dish_allergens):
        conflicts.append("Allergen metadata is incomplete; safety is unverified.")
    else:
        matched = sorted(
            {
                item.strip().lower()
                for item in dish_allergens
                if item.strip().lower() in forbidden_allergens
            }
        )
        if matched:
            conflicts.append(
                f"Contains saved excluded allergen(s): {', '.join(matched)}."
            )
    return conflicts


def _get_user_profile(db: Session, user_id: str) -> tuple[str, list[str], str | None, int | None]:
    row = db.execute(
        select(User.diet, User.allergens, User.city, User.default_budget).where(
            User.id == user_id
        )
    ).first()
    if row is None:
        raise UserNotFoundError("Authenticated user profile was not found.")
    diet, raw_allergens, city, default_budget = row
    return str(diet), _normalise_allergens(raw_allergens), city, default_budget


def _apply_allergen_sql_filter(db: Session, stmt, excluded_allergens: list[str]):
    """Push allergen exclusion into SQL on PostgreSQL.

    On non-PostgreSQL backends (such as SQLite in unit tests), filtering is
    enforced immediately after fetch by ``_has_forbidden_allergen()``.
    """
    if not excluded_allergens:
        return stmt
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        return stmt.where(~Dish.allergens.overlap(excluded_allergens))
    return stmt


def _open_status_fields(is_open: bool) -> tuple[str, bool]:
    if is_open:
        return "open", True
    return "closed", False


def _normalise_dish_filter(value: str) -> str:
    return " ".join(value.split()).casefold()


def _dish_name_matches_filter(dish_name: str, requested_name: str) -> bool:
    normalised_name = _normalise_dish_filter(dish_name)
    normalised_request = _normalise_dish_filter(requested_name)
    base_name = re.sub(r"\s*\([^)]*\)\s*$", "", normalised_name).strip()
    variant_name = " ".join(
        re.sub(r"[()]", " ", normalised_name).split()
    )
    return normalised_request in {
        normalised_name,
        base_name,
        variant_name,
    }


def search_restaurants(
    *,
    user_id: str,
    city: str | None = None,
    cuisine: str | None = None,
    restaurant_name: str | None = None,
    dish_name: str | None = None,
    minimum_rating: Decimal | str | int | None = None,
    maximum_price_band: int | None = None,
    open_now: bool = True,
    limit: int = DEFAULT_RESTAURANT_LIMIT,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> SearchRestaurantsResponse:
    """Search restaurants with at least one dish safe for the user."""
    validated_limit = _validate_int_bounds(
        limit,
        field_name="limit",
        min_value=1,
        max_value=MAX_RESTAURANT_LIMIT,
    )
    min_rating = _parse_decimal(
        minimum_rating,
        field_name="minimum_rating",
        min_value=Decimal("0"),
        max_value=Decimal("5"),
    )
    if maximum_price_band is not None:
        _validate_int_bounds(
            maximum_price_band,
            field_name="maximum_price_band",
            min_value=1,
            max_value=4,
        )
    if not isinstance(open_now, bool):
        raise ValidationInputError("open_now must be a boolean.")

    cleaned_cuisine = cuisine.strip() if isinstance(cuisine, str) and cuisine.strip() else None
    if restaurant_name is not None and not isinstance(restaurant_name, str):
        raise ValidationInputError("restaurant_name must be a string.")
    cleaned_restaurant_name = (
        " ".join(restaurant_name.split())
        if isinstance(restaurant_name, str) and restaurant_name.strip()
        else None
    )
    if dish_name is not None and not isinstance(dish_name, str):
        raise ValidationInputError("dish_name must be a string.")
    cleaned_dish_name = (
        " ".join(dish_name.split())
        if isinstance(dish_name, str) and dish_name.strip()
        else None
    )
    if cleaned_dish_name is not None and len(cleaned_dish_name) > 128:
        raise ValidationInputError("dish_name must be at most 128 characters.")

    with _read_only_session(session_factory) as db:
        diet, excluded_allergens, user_city, _ = _get_user_profile(db, user_id)
        forbidden_set = set(excluded_allergens)
        effective_cuisine = None if cleaned_restaurant_name else cleaned_cuisine
        if (
            diet == "jain"
            and effective_cuisine is not None
            and effective_cuisine.casefold()
            in {"jain", "jain cuisine", "jain food"}
        ):
            effective_cuisine = None

        effective_city: str | None
        if city is not None:
            effective_city = city.strip() or None
        else:
            effective_city = user_city.strip() if isinstance(user_city, str) and user_city.strip() else None

        rest_stmt = select(
            Restaurant.id,
            Restaurant.name,
            Restaurant.city,
            Restaurant.cuisine,
            Restaurant.description,
            Restaurant.rating,
            Restaurant.open_hours,
            Restaurant.is_open,
            Restaurant.price_band,
        )
        if effective_city is not None:
            rest_stmt = rest_stmt.where(
                func.lower(Restaurant.city) == effective_city.lower()
            )
        if cleaned_restaurant_name is not None:
            rest_stmt = rest_stmt.where(
                func.lower(func.trim(Restaurant.name))
                == cleaned_restaurant_name.casefold()
            )
        if effective_cuisine is not None:
            rest_stmt = rest_stmt.where(
                func.lower(Restaurant.cuisine) == effective_cuisine.lower()
            )
        if min_rating is not None:
            rest_stmt = rest_stmt.where(Restaurant.rating >= min_rating)
        if maximum_price_band is not None:
            rest_stmt = rest_stmt.where(Restaurant.price_band <= maximum_price_band)
        if open_now:
            rest_stmt = rest_stmt.where(Restaurant.is_open.is_(True))

        rest_stmt = rest_stmt.order_by(
            Restaurant.rating.desc().nulls_last(),
            Restaurant.id.asc(),
        )
        restaurant_rows = db.execute(rest_stmt).mappings().all()

        if not restaurant_rows:
            return SearchRestaurantsResponse(
                city_filter=effective_city,
                open_now=open_now,
                restaurants=[],
                total_returned=0,
                eta_status=_ETA_MISSING_COORDS_NOTE,
                message=(
                    f"No restaurants found serving {cleaned_dish_name!r}."
                    if cleaned_dish_name is not None
                    else "No matching restaurants found for the requested filters."
                ),
                dish_name_filter=cleaned_dish_name,
            )

        candidate_ids = [row["id"] for row in restaurant_rows]
        dish_stmt = select(
            Dish.restaurant_id,
            Dish.name,
            Dish.allergens,
            Dish.prep_minutes,
        ).where(
            Dish.restaurant_id.in_(candidate_ids),
            _diet_clause(diet),
        )
        dish_stmt = _apply_allergen_sql_filter(db, dish_stmt, excluded_allergens)
        dish_rows = db.execute(dish_stmt).mappings().all()

        counts: dict[str, int] = defaultdict(int)
        min_preps: dict[str, int] = {}
        for drow in dish_rows:
            if _has_forbidden_allergen(drow["allergens"], forbidden_set):
                continue
            if (
                cleaned_dish_name is not None
                and not _dish_name_matches_filter(
                    drow["name"],
                    cleaned_dish_name,
                )
            ):
                continue
            rid = drow["restaurant_id"]
            counts[rid] += 1
            prep = drow["prep_minutes"]
            if rid not in min_preps or prep < min_preps[rid]:
                min_preps[rid] = prep

        summaries: list[RestaurantSummary] = []
        for row in restaurant_rows:
            rid = row["id"]
            qualifying_count = counts.get(rid, 0)
            if qualifying_count == 0:
                continue

            is_open = bool(row["is_open"])
            open_status, accepts_orders = _open_status_fields(is_open)
            summaries.append(
                RestaurantSummary(
                    id=rid,
                    name=row["name"],
                    city=row["city"],
                    cuisine=row["cuisine"],
                    rating=row["rating"],
                    price_band=row["price_band"],
                    is_open=is_open,
                    open_status=open_status,
                    accepts_orders=accepts_orders,
                    open_hours=row["open_hours"],
                    description=row["description"],
                    description_is_untrusted=True,
                    qualifying_dish_count=qualifying_count,
                    min_prep_minutes=min_preps[rid],
                    eta_available=False,
                    eta_note=_ETA_MISSING_COORDS_NOTE,
                )
            )
            if len(summaries) >= validated_limit:
                break

    if not summaries:
        if cleaned_dish_name is not None:
            message = (
                f"No restaurants found serving {cleaned_dish_name!r} with "
                "dishes matching your dietary and allergen restrictions."
            )
        else:
            message = (
                "No restaurants found with dishes matching your dietary and "
                "allergen restrictions."
            )
    elif not open_now and any(not r.is_open for r in summaries):
        message = (
            f"Found {len(summaries)} restaurant(s). Restaurants marked "
            "'closed' do not accept orders. Status reflects the dataset "
            "is_open flag, not real-time hours."
        )
    else:
        message = (
            f"Found {len(summaries)} restaurant(s) with dishes matching your "
            "dietary and allergen restrictions. Open status reflects the "
            "dataset is_open flag, not real-time hours."
        )

    return SearchRestaurantsResponse(
        city_filter=effective_city,
        open_now=open_now,
        restaurants=summaries,
        total_returned=len(summaries),
        eta_status=_ETA_MISSING_COORDS_NOTE,
        message=message,
        dish_name_filter=cleaned_dish_name,
    )


def get_menu(
    *,
    user_id: str,
    restaurant_id: str,
    maximum_price: Decimal | str | int | None = None,
    minimum_rating: Decimal | str | int | None = None,
    spice_level: int | None = None,
    limit: int = DEFAULT_MENU_LIMIT,
    catalogue_browse: bool = False,
    session_factory: Callable[[], Session] = _SessionLocal,
) -> MenuResponse:
    """Return personalized menu items or an explicitly labeled catalogue."""
    if not isinstance(restaurant_id, str) or not restaurant_id.strip():
        raise ValidationInputError("restaurant_id must be a non-empty string.")
    cleaned_rid = restaurant_id.strip()

    validated_limit = _validate_int_bounds(
        limit,
        field_name="limit",
        min_value=1,
        max_value=MAX_MENU_LIMIT,
    )
    explicit_max_price = _parse_decimal(
        maximum_price,
        field_name="maximum_price",
        strictly_positive=True,
    )
    min_rating = _parse_decimal(
        minimum_rating,
        field_name="minimum_rating",
        min_value=Decimal("0"),
        max_value=Decimal("5"),
    )
    if spice_level is not None:
        _validate_int_bounds(
            spice_level,
            field_name="spice_level",
            min_value=0,
            max_value=5,
        )
    if not isinstance(catalogue_browse, bool):
        raise ValidationInputError("catalogue_browse must be a boolean.")

    with _read_only_session(session_factory) as db:
        diet, excluded_allergens, _, default_budget = _get_user_profile(db, user_id)
        if diet not in _DIET_ALLOWED_VEG_TYPES:
            raise ValidationInputError(f"Unsupported diet profile: {diet!r}.")
        forbidden_set = set(excluded_allergens)

        rest_row = db.execute(
            select(
                Restaurant.id,
                Restaurant.name,
                Restaurant.city,
                Restaurant.is_open,
            ).where(Restaurant.id == cleaned_rid)
        ).mappings().first()

        if rest_row is None:
            raise RestaurantNotFoundError(
                f"Restaurant '{cleaned_rid}' was not found."
            )

        if explicit_max_price is not None:
            applied_max_price = explicit_max_price
            budget_source = "request"
        elif (
            not catalogue_browse
            and default_budget is not None
            and default_budget > 0
        ):
            applied_max_price = Decimal(default_budget)
            budget_source = "user_default_budget"
        else:
            applied_max_price = None
            budget_source = "none"

        total_catalogue = db.execute(
            select(func.count())
            .select_from(Dish)
            .where(Dish.restaurant_id == cleaned_rid)
        ).scalar_one()

        dish_stmt = select(
            Dish.id,
            Dish.restaurant_id,
            Dish.name,
            Dish.veg_type,
            Dish.jain_friendly,
            Dish.spice_level,
            Dish.allergens,
            Dish.price,
            Dish.prep_minutes,
            Dish.rating,
        ).where(Dish.restaurant_id == cleaned_rid)
        if not catalogue_browse:
            dish_stmt = dish_stmt.where(_diet_clause(diet))
            dish_stmt = _apply_allergen_sql_filter(
                db,
                dish_stmt,
                excluded_allergens,
            )

        if applied_max_price is not None:
            dish_stmt = dish_stmt.where(Dish.price <= applied_max_price)
        if min_rating is not None:
            dish_stmt = dish_stmt.where(Dish.rating >= min_rating)
        if spice_level is not None:
            dish_stmt = dish_stmt.where(Dish.spice_level == spice_level)

        dish_stmt = dish_stmt.order_by(
            Dish.rating.desc().nulls_last(),
            Dish.price.asc(),
            Dish.id.asc(),
        )
        raw_dishes = db.execute(dish_stmt).mappings().all()

        dishes: list[DishSummary] = []
        total_eligible = 0
        for row in raw_dishes:
            raw_allergens = row["allergens"]
            conflicts = _profile_conflicts(
                diet=diet,
                forbidden_allergens=forbidden_set,
                veg_type=row["veg_type"],
                jain_friendly=bool(row["jain_friendly"]),
                dish_allergens=raw_allergens,
            )
            profile_eligible = not conflicts
            if profile_eligible:
                total_eligible += 1
            elif not catalogue_browse:
                continue
            if len(dishes) >= validated_limit:
                continue
            allergens = (
                [item for item in raw_allergens if isinstance(item, str)]
                if isinstance(raw_allergens, list)
                else []
            )
            dishes.append(
                DishSummary(
                    id=row["id"],
                    restaurant_id=row["restaurant_id"],
                    name=row["name"],
                    veg_type=row["veg_type"],
                    jain_friendly=bool(row["jain_friendly"]),
                    spice_level=row["spice_level"],
                    allergens=allergens,
                    allergen_metadata_complete=_allergen_metadata_is_complete(
                        raw_allergens
                    ),
                    profile_eligible=profile_eligible,
                    profile_conflicts=conflicts,
                    price=row["price"],
                    prep_minutes=row["prep_minutes"],
                    rating=row["rating"],
                )
            )

    is_open = bool(rest_row["is_open"])
    open_status, accepts_orders = _open_status_fields(is_open)

    if catalogue_browse:
        message = (
            f"Showing {len(dishes)} catalogue dish(es) from a menu of "
            f"{total_catalogue}. {total_eligible} dish(es) in this result "
            "match your saved diet and allergen preferences; incompatible "
            "or unverified dishes are marked."
        )
        if len(dishes) < total_catalogue:
            message += " Some catalogue dishes were omitted by the requested filters or limit."
    elif not dishes:
        message = (
            "No dishes match your dietary, allergen, and filter constraints "
            "at this restaurant."
        )
    elif len(dishes) < total_eligible:
        message = (
            f"Returned {len(dishes)} of {total_eligible} qualifying dish(es); "
            "more matching dishes were omitted by the requested limit."
        )
    else:
        message = (
            f"Returned all {total_eligible} dish(es) matching the applied "
            f"filters; the catalogue contains {total_catalogue} dish(es)."
        )
    if dishes and not is_open:
        message += " This restaurant is currently marked closed and does not accept orders."

    return MenuResponse(
        restaurant_id=rest_row["id"],
        restaurant_name=rest_row["name"],
        city=rest_row["city"],
        is_open=is_open,
        accepts_orders=accepts_orders,
        open_status=open_status,
        applied_diet=diet,
        excluded_allergens=excluded_allergens,
        applied_maximum_price=applied_max_price,
        budget_source=budget_source,
        catalogue_browse=catalogue_browse,
        dishes=dishes,
        total_returned=len(dishes),
        total_eligible=total_eligible,
        total_catalogue=total_catalogue,
        message=message,
    )


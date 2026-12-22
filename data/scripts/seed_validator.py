"""Validation rules and constants for the official Twiggy Genie dataset.

Pure standard-library module: no database imports and no file I/O at import
time. Validates ``data/official/restaurants.json`` and
``data/official/dishes.json`` while preserving official string IDs verbatim
(``R001``–``R120``, ``D0001``–``D3000``) and preserving restaurant descriptions
verbatim (including intentional prompt-injection test payloads).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

# ---------------------------------------------------------------------------
# Official dataset constants
# ---------------------------------------------------------------------------

EXPECTED_RESTAURANT_COUNT = 120
EXPECTED_DISH_COUNT = 3000
EXPECTED_DISHES_PER_RESTAURANT = 25

OFFICIAL_CITIES: frozenset[str] = frozenset({
    "Bengaluru",
    "Chennai",
    "Delhi",
    "Hyderabad",
    "Mumbai",
    "Pune",
})

OFFICIAL_CUISINES: frozenset[str] = frozenset({
    "Biryani",
    "Chinese",
    "Desserts",
    "Healthy",
    "North Indian",
    "Seafood",
    "South Indian",
    "Street Food",
})

ALLOWED_VEG_TYPES: frozenset[str] = frozenset({"veg", "egg", "nonveg"})

ALLERGEN_VOCABULARY: frozenset[str] = frozenset({
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
})

RESTAURANT_ID_RE = re.compile(r"^R\d{3}$")
DISH_ID_RE = re.compile(r"^D\d{4}$")
OPEN_HOURS_RE = re.compile(r"^\d{2}:\d{2}-\d{2}:\d{2}$")

REQUIRED_RESTAURANT_FIELDS: frozenset[str] = frozenset({
    "id",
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
})

REQUIRED_DISH_FIELDS: frozenset[str] = frozenset({
    "id",
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
})


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class ValidationError(Exception):
    """Raised when the official dataset fails one or more validation rules."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        message = (
            f"VALIDATION FAILED — {len(errors)} error(s):\n"
            + "\n".join(errors)
        )
        super().__init__(message)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_strict_int(value: Any) -> bool:
    """Return True if value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_real_number(value: Any) -> bool:
    """Return True if value is an int/float/Decimal (and not a bool)."""
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _to_decimal(value: Any) -> Decimal | None:
    """Parse a real number or numeric string into a finite Decimal."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float, Decimal, str)):
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not dec.is_finite():
        return None
    return dec


def _decimal_fits(dec: Decimal, max_digits: int, decimal_places: int) -> bool:
    """Return True if ``dec`` fits within ``NUMERIC(max_digits, decimal_places)``."""
    _, digits, exponent = dec.as_tuple()
    if not isinstance(exponent, int):
        return False
    scale = -exponent if exponent < 0 else 0
    integer_part = max(len(digits) - scale, 0)
    return scale <= decimal_places and (integer_part + scale) <= max_digits


def _validate_open_hours(value: Any) -> bool:
    """Return True if ``value`` is a valid ``HH:MM-HH:MM`` string."""
    if not isinstance(value, str) or not OPEN_HOURS_RE.match(value):
        return False
    start, end = value.split("-")
    sh, sm = (int(part) for part in start.split(":"))
    eh, em = (int(part) for part in end.split(":"))
    return 0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59


# ---------------------------------------------------------------------------
# Validation entry point
# ---------------------------------------------------------------------------

def validate(
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
) -> None:
    """Validate the official restaurants and dishes datasets.

    Collects all failures and raises ``ValidationError`` containing every error
    message. Does not mutate inputs, strip descriptions, perform file I/O, or
    open any database connection.
    """
    errors: list[str] = []

    if not isinstance(restaurants, list):
        raise ValidationError(["restaurants dataset must be a list"])
    if not isinstance(dishes, list):
        raise ValidationError(["dishes dataset must be a list"])

    # ── Dataset-level checks ───────────────────────────────────────────────

    if len(restaurants) != EXPECTED_RESTAURANT_COUNT:
        errors.append(
            f"Restaurant count: expected {EXPECTED_RESTAURANT_COUNT}, "
            f"got {len(restaurants)}"
        )
    if len(dishes) != EXPECTED_DISH_COUNT:
        errors.append(
            f"Dish count: expected {EXPECTED_DISH_COUNT}, got {len(dishes)}"
        )

    restaurant_ids: set[str] = set()
    duplicate_restaurant_ids: set[str] = set()
    for r in restaurants:
        rid = r.get("id")
        if isinstance(rid, str):
            if rid in restaurant_ids:
                duplicate_restaurant_ids.add(rid)
            restaurant_ids.add(rid)
    if duplicate_restaurant_ids:
        errors.append(
            f"Duplicate restaurant IDs found: {sorted(duplicate_restaurant_ids)}"
        )

    dish_ids: set[str] = set()
    duplicate_dish_ids: set[str] = set()
    for d in dishes:
        did = d.get("id")
        if isinstance(did, str):
            if did in dish_ids:
                duplicate_dish_ids.add(did)
            dish_ids.add(did)
    if duplicate_dish_ids:
        errors.append(f"Duplicate dish IDs found: {sorted(duplicate_dish_ids)}")

    dishes_per_restaurant: dict[str, int] = {}
    orphan_dish_ids: list[str] = []
    for d in dishes:
        rid = d.get("restaurant_id")
        if not isinstance(rid, str) or rid not in restaurant_ids:
            orphan_dish_ids.append(str(d.get("id", "<missing>")))
        else:
            dishes_per_restaurant[rid] = dishes_per_restaurant.get(rid, 0) + 1

    if orphan_dish_ids:
        errors.append(
            f"{len(orphan_dish_ids)} dish(es) reference non-existent restaurants"
        )
    for rid in sorted(restaurant_ids):
        count = dishes_per_restaurant.get(rid, 0)
        if count != EXPECTED_DISHES_PER_RESTAURANT:
            errors.append(
                f"Restaurant {rid} has {count} dishes "
                f"(expected {EXPECTED_DISHES_PER_RESTAURANT})"
            )

    # Coordinate pairs must be unique across restaurants when present.
    seen_coords: set[tuple[Decimal, Decimal]] = set()
    dup_coords = 0
    for r in restaurants:
        lat_d = _to_decimal(r.get("lat"))
        lng_d = _to_decimal(r.get("lng"))
        if lat_d is not None and lng_d is not None:
            pair = (lat_d, lng_d)
            if pair in seen_coords:
                dup_coords += 1
            seen_coords.add(pair)
    if dup_coords:
        errors.append(
            f"Duplicate coordinate pairs found across restaurants: {dup_coords}"
        )

    # ── Per-restaurant checks ──────────────────────────────────────────────

    for r in restaurants:
        rid = r.get("id", "<missing>")
        prefix = f"Restaurant {rid}"

        missing = sorted(REQUIRED_RESTAURANT_FIELDS - set(r.keys()))
        if missing:
            errors.append(f"{prefix}: missing required field(s) {missing}")

        if not isinstance(rid, str) or not RESTAURANT_ID_RE.match(rid):
            errors.append(
                f"{prefix}: id must be a string matching {RESTAURANT_ID_RE.pattern}"
            )

        for field, max_len in (
            ("name", 255),
            ("city", 128),
            ("cuisine", 128),
            ("description", 1024),
            ("open_hours", 32),
        ):
            val = r.get(field)
            if not isinstance(val, str) or not val:
                errors.append(f"{prefix}: {field} must be a non-empty string")
            elif len(val) > max_len:
                errors.append(
                    f"{prefix}: {field} length {len(val)} exceeds {max_len}"
                )

        if r.get("city") not in OFFICIAL_CITIES:
            errors.append(
                f"{prefix}: city '{r.get('city')}' not in OFFICIAL_CITIES"
            )
        if r.get("cuisine") not in OFFICIAL_CUISINES:
            errors.append(
                f"{prefix}: cuisine '{r.get('cuisine')}' not in OFFICIAL_CUISINES"
            )
        if not _validate_open_hours(r.get("open_hours")):
            errors.append(
                f"{prefix}: open_hours '{r.get('open_hours')}' must match HH:MM-HH:MM"
            )

        # Coordinates (lat/lng)
        lat = r.get("lat")
        lng = r.get("lng")
        if (lat is None) != (lng is None):
            errors.append(f"{prefix}: lat and lng must both be null or both present")
        if lat is not None:
            lat_d = _to_decimal(lat)
            if not _is_real_number(lat) or lat_d is None:
                errors.append(f"{prefix}: lat '{lat}' is not a valid number")
            else:
                if not (-90 <= lat_d <= 90):
                    errors.append(f"{prefix}: lat {lat} out of range [-90, 90]")
                if not _decimal_fits(lat_d, 9, 6):
                    errors.append(f"{prefix}: lat {lat} exceeds Numeric(9,6)")
        if lng is not None:
            lng_d = _to_decimal(lng)
            if not _is_real_number(lng) or lng_d is None:
                errors.append(f"{prefix}: lng '{lng}' is not a valid number")
            else:
                if not (-180 <= lng_d <= 180):
                    errors.append(f"{prefix}: lng {lng} out of range [-180, 180]")
                if not _decimal_fits(lng_d, 9, 6):
                    errors.append(f"{prefix}: lng {lng} exceeds Numeric(9,6)")

        # Rating
        rating = r.get("rating")
        if rating is not None:
            rating_d = _to_decimal(rating)
            if not _is_real_number(rating) or rating_d is None:
                errors.append(f"{prefix}: rating '{rating}' is not a valid number")
            else:
                if not (0 <= rating_d <= 5):
                    errors.append(f"{prefix}: rating {rating} out of range [0, 5]")
                if not _decimal_fits(rating_d, 3, 2):
                    errors.append(f"{prefix}: rating {rating} exceeds Numeric(3,2)")

        # is_open
        if not isinstance(r.get("is_open"), bool):
            errors.append(f"{prefix}: is_open must be a boolean")

        # price_band
        price_band = r.get("price_band")
        if not _is_strict_int(price_band) or not (1 <= price_band <= 4):
            errors.append(f"{prefix}: price_band must be an integer in [1, 4]")

        # Intentionally DO NOT inspect/strip/reject description contents:
        # suspicious payloads are intentional prompt-injection test data.

    # ── Per-dish checks ────────────────────────────────────────────────────

    for d in dishes:
        did = d.get("id", "<missing>")
        prefix = f"Dish {did}"

        missing = sorted(REQUIRED_DISH_FIELDS - set(d.keys()))
        if missing:
            errors.append(f"{prefix}: missing required field(s) {missing}")

        if not isinstance(did, str) or not DISH_ID_RE.match(did):
            errors.append(
                f"{prefix}: id must be a string matching {DISH_ID_RE.pattern}"
            )

        rid = d.get("restaurant_id")
        if not isinstance(rid, str) or not RESTAURANT_ID_RE.match(rid):
            errors.append(
                f"{prefix}: restaurant_id must be a string matching "
                f"{RESTAURANT_ID_RE.pattern}"
            )

        name = d.get("name")
        if not isinstance(name, str) or not name:
            errors.append(f"{prefix}: name must be a non-empty string")
        elif len(name) > 255:
            errors.append(f"{prefix}: name length {len(name)} exceeds 255")

        veg_type = d.get("veg_type")
        if veg_type not in ALLOWED_VEG_TYPES:
            errors.append(
                f"{prefix}: veg_type '{veg_type}' not in {sorted(ALLOWED_VEG_TYPES)}"
            )

        jain_friendly = d.get("jain_friendly")
        if not isinstance(jain_friendly, bool):
            errors.append(f"{prefix}: jain_friendly must be a boolean")
        elif jain_friendly and veg_type != "veg":
            errors.append(
                f"{prefix}: jain_friendly=True requires veg_type='veg'"
            )

        # Official dataset uses 0–5 inclusive (430 dishes have spice_level=0).
        spice_level = d.get("spice_level")
        if not _is_strict_int(spice_level) or not (0 <= spice_level <= 5):
            errors.append(f"{prefix}: spice_level must be an integer in [0, 5]")

        allergens = d.get("allergens")
        if not isinstance(allergens, list):
            errors.append(f"{prefix}: allergens must be a list")
        else:
            seen_alg: set[str] = set()
            for alg in allergens:
                if not isinstance(alg, str) or alg not in ALLERGEN_VOCABULARY:
                    errors.append(
                        f"{prefix}: allergen '{alg}' not in ALLERGEN_VOCABULARY"
                    )
                elif alg in seen_alg:
                    errors.append(f"{prefix}: duplicate allergen '{alg}'")
                else:
                    seen_alg.add(alg)

        price = d.get("price")
        price_d = _to_decimal(price)
        if not _is_real_number(price) or price_d is None:
            errors.append(f"{prefix}: price '{price}' is not a valid number")
        else:
            if price_d <= 0:
                errors.append(f"{prefix}: price {price} must be > 0")
            if not _decimal_fits(price_d, 10, 2):
                errors.append(f"{prefix}: price {price} exceeds Numeric(10,2)")

        prep_minutes = d.get("prep_minutes")
        if not _is_strict_int(prep_minutes) or prep_minutes < 1:
            errors.append(f"{prefix}: prep_minutes must be an integer >= 1")

        rating = d.get("rating")
        if rating is not None:
            rating_d = _to_decimal(rating)
            if not _is_real_number(rating) or rating_d is None:
                errors.append(f"{prefix}: rating '{rating}' is not a valid number")
            else:
                if not (0 <= rating_d <= 5):
                    errors.append(f"{prefix}: rating {rating} out of range [0, 5]")
                if not _decimal_fits(rating_d, 3, 2):
                    errors.append(f"{prefix}: rating {rating} exceeds Numeric(3,2)")

    if errors:
        raise ValidationError(errors)

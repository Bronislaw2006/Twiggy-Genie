"""
generate_seed_data.py
=====================
Produces data/seed/restaurants.json and data/seed/dishes.json.

DISCLAIMERS (must be preserved):
1. This is SYNTHETIC TEST DATA. All restaurant names, addresses, and
   coordinates are fabricated and do not represent real businesses.
2. Empty allergen arrays are not safety certificates. They mean no ingredient
   in this script's vocabulary triggered an allergen mapping, nothing more.
3. Cross-contamination is not modelled. Shared kitchen risk is not represented.
4. The Jain classification reflects a conservative dataset convention, not a
   universal representation of all Jain dietary practices.
5. Coconut is not classified as a tree nut in this vocabulary.
6. Oats are not classified as gluten-containing in this vocabulary.
   See ALLERGEN_VOCABULARY docstring for rationale.

Usage:
    python data/scripts/generate_seed_data.py

Outputs:
    data/seed/restaurants.json
    data/seed/dishes.json

Both files are fully deterministic. Running this script twice on any machine
with the same Python version produces byte-identical JSON.
"""

from __future__ import annotations

import json
import random
import sys
import uuid
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = REPO_ROOT / "data" / "seed"

# ---------------------------------------------------------------------------
# Deterministic RNG
# ---------------------------------------------------------------------------
# A single seeded Random instance is used for all stochastic choices.
# The global random state is never touched; this keeps generation isolated.

RNG = random.Random(42)


def _uuid4() -> str:
    """Generate a UUID4 from the seeded RNG, returned as a plain string."""
    return str(uuid.UUID(int=RNG.getrandbits(128), version=4))


# ---------------------------------------------------------------------------
# Geography
# ---------------------------------------------------------------------------

CITIES: list[str] = [
    "Mumbai", "Delhi", "Bengaluru", "Hyderabad", "Chennai",
    "Kolkata", "Pune", "Ahmedabad", "Jaipur", "Surat",
]

# Approximate city-centre coordinates (lat, lon).
# These are reference points only — restaurant coordinates are derived
# from these by adding a small synthetic grid offset.
CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Mumbai":    (19.076090,  72.877426),
    "Delhi":     (28.613939,  77.209023),
    "Bengaluru": (12.971599,  77.594566),
    "Hyderabad": (17.385044,  78.486671),
    "Chennai":   (13.082680,  80.270721),
    "Kolkata":   (22.572646,  88.363895),
    "Pune":      (18.520430,  73.856744),
    "Ahmedabad": (23.022505,  72.571362),
    "Jaipur":    (26.912434,  75.787270),
    "Surat":     (21.170240,  72.831062),
}

# 12 restaurants per city on a 3×4 grid with 0.010° step.
RESTAURANTS_PER_CITY = 12
GRID_STEP = 0.010  # ~1.1 km per step


def _synthetic_coords(city: str, city_index: int) -> tuple[str, str]:
    """Return (latitude, longitude) as 6-d.p. Decimal strings.

    The 12 restaurants per city are placed on a 3-row × 4-column grid
    centred around the city reference point.

    Formula:
        row in {0, 1, 2},  col in {0, 1, 2, 3}
        lat_offset = (row - 1) * GRID_STEP
        lon_offset = (col - 1.5) * GRID_STEP

    Resulting offsets relative to city centre:
        latitude:   -0.010°, 0.000°, +0.010°  (rows 0, 1, 2)
        longitude:  -0.015°, -0.005°, +0.005°, +0.015°  (cols 0, 1, 2, 3)

    Latitude offsets are symmetric around 0 (equal positive and negative
    displacement). Longitude offsets are symmetric around 0 (col - 1.5
    produces {-1.5, -0.5, +0.5, +1.5} * GRID_STEP). No longitude offset
    is ever 0, so no restaurant can land exactly on the city-centre
    reference even when lat_offset is 0 (row == 1).

    All 12 (row, col) pairs are unique. None equals (0.000, 0.000).
    Maximum absolute displacement: 0.015° ≈ 1.7 km.
    Coordinates are NOT real restaurant locations.
    """
    base_lat, base_lon = CITY_CENTRES[city]
    row = city_index // 4
    col = city_index % 4
    step = Decimal(str(GRID_STEP))
    lat_offset = Decimal(row - 1) * step
    lon_offset = (Decimal(col) - Decimal("1.5")) * step
    lat = Decimal(str(base_lat)) + lat_offset
    lon = Decimal(str(base_lon)) + lon_offset
    return (
        str(lat.quantize(Decimal("0.000001"))),
        str(lon.quantize(Decimal("0.000001"))),
    )


# ---------------------------------------------------------------------------
# Cuisine styles
# ---------------------------------------------------------------------------

CUISINE_STYLES: list[str] = [
    "North Indian",
    "South Indian",
    "Street Food",
    "Mughlai",
    "Gujarati",
    "Bengali",
    "Rajasthani",
    "Continental",
]

# ---------------------------------------------------------------------------
# Dietary classification constants
# ---------------------------------------------------------------------------

ALLOWED_DIETARY_TAGS: set[str] = {"veg", "jain", "eggetarian", "nonveg"}

# The only valid stored tag-set combinations.
VALID_TAG_SETS: list[frozenset[str]] = [
    frozenset({"veg"}),
    frozenset({"veg", "jain"}),
    frozenset({"eggetarian"}),
    frozenset({"nonveg"}),
]

# Ingredients that disqualify a dish from the jain tag.
# This is a dataset convention, not a universal representation of Jain practice.
JAIN_EXCLUDED_INGREDIENTS: frozenset[str] = frozenset({
    "onion", "garlic", "potato", "sweet potato", "carrot",
    "radish", "beetroot", "turnip", "leek", "shallot",
    "spring onion", "scallion", "chive", "ginger",
})

# ---------------------------------------------------------------------------
# Allergen vocabulary and ingredient mappings
# ---------------------------------------------------------------------------

ALLERGEN_VOCABULARY: frozenset[str] = frozenset({
    "gluten",    # wheat, barley, rye and their derivatives
    "dairy",     # milk, cheese, paneer, ghee, cream, butter, curd
    "eggs",      # whole egg, egg white, egg yolk
    "peanuts",   # groundnut; unrefined oil only
    "tree nuts", # cashew, almond, walnut, pistachio (NOT coconut)
    "sesame",    # sesame seeds, tahini, sesame oil
    "soy",       # wheat-free soy sauce, tofu, edamame
    "mustard",   # mustard seeds, oil, paste
    "fish",      # finfish, fish sauce
    "shellfish", # prawn, crab, lobster, shrimp
    # Oats: NOT classified as gluten here. Oats are naturally gluten-free;
    # contamination risk is facility-dependent, not intrinsic.
    # Coconut: NOT classified as tree nut here. Coconut is botanically a
    # fruit; allergy profiles differ significantly from true tree nuts.
})

# Every ingredient used in generated dishes must appear in exactly one of
# INGREDIENT_ALLERGEN_MAP or NO_ALLERGEN_INGREDIENTS. Any ingredient absent
# from both causes a hard error at generation time.

INGREDIENT_ALLERGEN_MAP: dict[str, frozenset[str]] = {
    # Dairy
    "paneer":                        frozenset({"dairy"}),
    "ghee":                          frozenset({"dairy"}),
    "butter":                        frozenset({"dairy"}),
    "milk":                          frozenset({"dairy"}),
    "curd":                          frozenset({"dairy"}),
    "cream":                         frozenset({"dairy"}),
    "khoya":                         frozenset({"dairy"}),
    "condensed milk":                frozenset({"dairy"}),
    "yoghurt":                       frozenset({"dairy"}),
    # Gluten
    "wheat flour":                   frozenset({"gluten"}),
    "maida":                         frozenset({"gluten"}),
    "semolina":                      frozenset({"gluten"}),
    "suji":                          frozenset({"gluten"}),
    "bread":                         frozenset({"gluten"}),
    "naan dough":                    frozenset({"gluten"}),
    "roti":                          frozenset({"gluten"}),
    "pav":                           frozenset({"gluten"}),
    # Eggs
    "egg":                           frozenset({"eggs"}),
    "egg white":                     frozenset({"eggs"}),
    "egg yolk":                      frozenset({"eggs"}),
    # Peanuts (unrefined oil only)
    "peanut":                        frozenset({"peanuts"}),
    "peanut oil (unrefined)":        frozenset({"peanuts"}),
    # Tree nuts (cashew, almond, walnut, pistachio — NOT coconut)
    "cashew":                        frozenset({"tree nuts"}),
    "almond":                        frozenset({"tree nuts"}),
    "walnut":                        frozenset({"tree nuts"}),
    "pistachio":                     frozenset({"tree nuts"}),
    # Sesame
    "sesame":                        frozenset({"sesame"}),
    "sesame oil":                    frozenset({"sesame"}),
    "tahini":                        frozenset({"sesame"}),
    # Soy — two distinct variants
    "soy sauce (tamari, wheat-free)": frozenset({"soy"}),
    "soy sauce (wheat-based)":        frozenset({"soy", "gluten"}),
    "tofu":                           frozenset({"soy"}),
    "edamame":                        frozenset({"soy"}),
    # Mustard
    "mustard seeds":                 frozenset({"mustard"}),
    "mustard oil":                   frozenset({"mustard"}),
    "mustard paste":                 frozenset({"mustard"}),
    # Fish
    "fish":                          frozenset({"fish"}),
    "salmon":                        frozenset({"fish"}),
    "tuna":                          frozenset({"fish"}),
    "pomfret":                       frozenset({"fish"}),
    "rohu":                          frozenset({"fish"}),
    "hilsa":                         frozenset({"fish"}),
    "fish sauce":                    frozenset({"fish"}),
    "mackerel":                      frozenset({"fish"}),
    # Shellfish
    "prawn":                         frozenset({"shellfish"}),
    "shrimp":                        frozenset({"shellfish"}),
    "crab":                          frozenset({"shellfish"}),
    "lobster":                       frozenset({"shellfish"}),
}

NO_ALLERGEN_INGREDIENTS: frozenset[str] = frozenset({
    # Above-ground vegetables
    "tomato", "spinach", "capsicum", "bell pepper", "peas",
    "brinjal", "okra", "cauliflower", "cabbage", "corn",
    "mushroom", "bitter gourd", "bottle gourd", "ridge gourd",
    "drumstick", "jackfruit", "raw banana", "lotus root", "surti papdi",
    # Root vegetables (permitted for non-jain dishes)
    "onion", "garlic", "potato", "sweet potato", "carrot",
    "radish", "beetroot", "ginger",
    # Fruits
    "mango", "lemon", "lime", "tamarind", "tomato puree",
    "banana", "pomegranate", "raw mango",
    # Coconut and coconut derivatives
    # (not classified as tree nut — see allergen vocabulary docstring)
    "coconut", "coconut milk", "coconut oil", "desiccated coconut",
    # Oats (not classified as gluten — see allergen vocabulary docstring)
    "oats",
    # Non-gluten grains and legumes
    "rice", "basmati rice", "poha", "flattened rice",
    "lentil", "dal", "chickpea", "kidney bean", "black bean",
    "moong dal", "chana dal", "urad dal", "toor dal", "masoor dal",
    "rajma",
    # Allergen-free fats and oils
    "peanut oil (refined)", "sunflower oil", "vegetable oil",
    "coconut oil",
    # Spices, herbs and condiments
    "cumin", "coriander", "turmeric", "chilli", "garam masala",
    "black pepper", "cardamom", "cloves", "cinnamon", "bay leaf",
    "star anise", "fenugreek", "asafoetida", "ajwain",
    "curry leaves", "mint", "coriander leaves", "dried red chilli",
    "green chilli", "kashmiri chilli", "rock salt", "salt",
    "pepper", "tamarind paste", "imli", "jaggery", "sugar",
    "saffron", "rose water", "kewra water",
    # Meats (non-allergen in the vocabulary; allergens come from marinades)
    "chicken", "mutton", "lamb", "goat", "beef", "pork",
    "chicken mince", "lamb mince",
    # Dairy-free description components
    "water", "ice",
})

# ---------------------------------------------------------------------------
# Dish pools per cuisine style
# ---------------------------------------------------------------------------
# Each entry:  (name_template, description_suffix, base_ingredients, diet)
# diet: "veg" | "jain_eligible" | "eggetarian" | "nonveg"
# "jain_eligible" means the ingredients contain no JAIN_EXCLUDED_INGREDIENTS.
# After generation the script assigns tag ["veg","jain"] to jain_eligible dishes.

_DishTemplate = tuple[str, str, list[str], str]

# A cuisine-keyed dictionary of lists of dish templates.
# Each template: (dish_name, short_description, ingredients_list, diet_category)
DISH_POOLS: dict[str, list[_DishTemplate]] = {

    "North Indian": [
        # veg
        ("Palak Paneer",         "creamy spinach and paneer curry",
         ["paneer", "spinach", "tomato", "onion", "garlic", "ginger",
          "cream", "cumin", "coriander", "garam masala"], "veg"),
        ("Paneer Butter Masala", "rich tomato-butter paneer gravy",
         ["paneer", "tomato", "butter", "cream", "onion", "garlic",
          "ginger", "cashew", "cumin", "garam masala"], "veg"),
        ("Dal Makhani",          "slow-cooked black lentil in butter and cream",
         ["urad dal", "rajma", "butter", "cream", "tomato", "onion",
          "garlic", "ginger", "cumin", "garam masala"], "veg"),
        ("Aloo Gobi",            "dry-spiced potato and cauliflower",
         ["potato", "cauliflower", "onion", "garlic", "ginger",
          "cumin", "turmeric", "coriander"], "veg"),
        ("Matar Paneer",         "peas and paneer in tomato gravy",
         ["paneer", "peas", "tomato", "onion", "garlic", "ginger",
          "cumin", "coriander", "garam masala"], "veg"),
        ("Chana Masala",         "spiced chickpea curry",
         ["chickpea", "tomato", "onion", "garlic", "ginger",
          "cumin", "coriander", "garam masala", "tamarind"], "veg"),
        ("Rajma Chawal",         "kidney beans curry with steamed rice",
         ["rajma", "tomato", "onion", "garlic", "ginger",
          "cumin", "coriander", "garam masala", "rice"], "veg"),
        ("Kadai Paneer",         "paneer in spiced capsicum and tomato sauce",
         ["paneer", "capsicum", "tomato", "onion", "garlic", "ginger",
          "cumin", "coriander", "garam masala"], "veg"),
        ("Mushroom Matar",       "mushrooms and peas in onion-tomato gravy",
         ["mushroom", "peas", "tomato", "onion", "garlic", "ginger",
          "cumin", "garam masala"], "veg"),
        ("Methi Thepla",         "flatbread with fenugreek and spices",
         ["wheat flour", "fenugreek", "cumin", "turmeric",
          "coriander", "ghee"], "veg"),
        # jain_eligible (no JAIN_EXCLUDED_INGREDIENTS)
        ("Jain Dal Fry",         "dal cooked without onion or garlic",
         ["toor dal", "tomato", "cumin", "turmeric",
          "coriander", "ghee", "asafoetida"], "jain_eligible"),
        ("Jain Paneer Tikka",    "paneer marinated in spiced curd without onion or garlic",
         ["paneer", "curd", "capsicum", "tomato", "cumin",
          "coriander", "turmeric", "ghee"], "jain_eligible"),
        ("Jain Chana Sabzi",     "dry spiced chickpeas without root vegetables",
         ["chickpea", "tomato", "cumin", "coriander",
          "turmeric", "garam masala", "tamarind"], "jain_eligible"),
        # eggetarian
        ("Egg Bhurji",           "spiced scrambled eggs",
         ["egg", "tomato", "onion", "garlic", "ginger",
          "cumin", "coriander", "green chilli"], "eggetarian"),
        ("Egg Curry",            "hard-boiled eggs in spiced tomato gravy",
         ["egg", "tomato", "onion", "garlic", "ginger",
          "cumin", "coriander", "garam masala"], "eggetarian"),
        ("Anda Paratha",         "flatbread stuffed with spiced egg",
         ["egg", "wheat flour", "onion", "green chilli",
          "coriander", "ghee"], "eggetarian"),
        ("Egg Masala",           "eggs in rich onion-tomato masala",
         ["egg", "onion", "tomato", "garlic", "ginger",
          "cumin", "garam masala", "cream"], "eggetarian"),
        # nonveg
        ("Butter Chicken",       "tandoor chicken in creamy tomato sauce",
         ["chicken", "tomato", "butter", "cream", "onion", "garlic",
          "ginger", "cumin", "garam masala", "kashmiri chilli"], "nonveg"),
        ("Chicken Tikka Masala", "grilled chicken in spiced masala gravy",
         ["chicken", "curd", "tomato", "onion", "garlic", "ginger",
          "cream", "cumin", "garam masala"], "nonveg"),
        ("Mutton Rogan Josh",    "slow-cooked mutton in Kashmiri spices",
         ["mutton", "curd", "onion", "garlic", "ginger",
          "kashmiri chilli", "cumin", "coriander", "garam masala"], "nonveg"),
        ("Chicken Biryani",      "aromatic rice layered with spiced chicken",
         ["chicken", "basmati rice", "onion", "garlic", "ginger",
          "curd", "saffron", "ghee", "garam masala"], "nonveg"),
        ("Seekh Kebab",          "minced lamb skewers grilled in tandoor",
         ["lamb mince", "onion", "garlic", "ginger",
          "cumin", "coriander", "green chilli", "ghee"], "nonveg"),
        ("Mutton Korma",         "rich Mughlai mutton curry with cashew gravy",
         ["mutton", "cashew", "cream", "onion", "garlic", "ginger",
          "yoghurt", "cumin", "garam masala"], "nonveg"),
        ("Keema Pav",            "spiced minced meat served with bread rolls",
         ["chicken mince", "pav", "onion", "garlic", "ginger",
          "tomato", "peas", "cumin", "garam masala"], "nonveg"),
        ("Chicken Korma",        "mild chicken curry in creamy almond gravy",
         ["chicken", "almond", "cream", "onion", "garlic", "ginger",
          "yoghurt", "cardamom", "cumin"], "nonveg"),
    ],

    "South Indian": [
        # veg
        ("Masala Dosa",          "crispy rice crepe filled with spiced potato",
         ["rice", "urad dal", "potato", "onion", "mustard seeds",
          "curry leaves", "turmeric", "ghee"], "veg"),
        ("Idli Sambar",          "steamed rice cakes with lentil vegetable soup",
         ["rice", "urad dal", "toor dal", "tomato", "onion",
          "mustard seeds", "curry leaves", "tamarind"], "veg"),
        ("Upma",                 "semolina porridge with vegetables",
         ["semolina", "onion", "tomato", "peas", "mustard seeds",
          "curry leaves", "ghee"], "veg"),
        ("Pongal",               "savoury rice and lentil with black pepper",
         ["rice", "moong dal", "black pepper", "cumin",
          "curry leaves", "ghee", "cashew"], "veg"),
        ("Avial",                "mixed vegetables in coconut-yoghurt gravy",
         ["carrot", "potato", "drumstick", "peas", "coconut",
          "curd", "curry leaves", "coconut oil"], "veg"),
        ("Sambar",               "tangy lentil and vegetable soup",
         ["toor dal", "tomato", "carrot", "drumstick", "tamarind",
          "mustard seeds", "curry leaves"], "veg"),
        ("Rasam",                "thin pepper and tamarind broth",
         ["toor dal", "tomato", "tamarind", "black pepper",
          "cumin", "curry leaves", "mustard seeds"], "veg"),
        ("Curd Rice",            "seasoned rice with yoghurt and tempering",
         ["rice", "curd", "mustard seeds", "curry leaves",
          "green chilli", "ginger", "salt"], "veg"),
        ("Kootu",                "lentil and vegetable stew with coconut",
         ["chickpea", "cabbage", "coconut", "cumin",
          "black pepper", "curry leaves", "mustard seeds"], "veg"),
        ("Puliyodarai",          "tamarind rice with peanut and spices",
         ["rice", "tamarind", "peanut", "mustard seeds",
          "curry leaves", "dried red chilli", "sesame oil"], "veg"),
        # jain_eligible
        ("Jain Pongal",          "savoury pongal made without prohibited vegetables",
         ["rice", "moong dal", "black pepper", "cumin",
          "ghee", "cashew", "salt"], "jain_eligible"),
        ("Jain Coconut Chutney", "fresh coconut chutney without onion or garlic",
         ["coconut", "cumin", "salt", "mustard seeds", "curry leaves"], "jain_eligible"),
        ("Jain Lemon Rice",      "rice tempered with lemon and spices",
         ["rice", "lemon", "mustard seeds", "cumin",
          "turmeric", "curry leaves", "salt"], "jain_eligible"),
        # eggetarian
        ("Egg Dosa",             "dosa topped with a fried egg",
         ["rice", "urad dal", "egg", "mustard seeds",
          "curry leaves", "ghee"], "eggetarian"),
        ("Egg Uttapam",          "thick rice pancake with egg",
         ["rice", "urad dal", "egg", "tomato", "onion",
          "green chilli", "curry leaves"], "eggetarian"),
        ("Muttai Curry",         "Tamil-style egg curry in coconut gravy",
         ["egg", "coconut milk", "onion", "tomato", "garlic",
          "ginger", "mustard seeds", "curry leaves"], "eggetarian"),
        ("Egg Kothu",            "flaky flatbread stir-fried with egg and spices",
         ["roti", "egg", "onion", "tomato", "garlic",
          "ginger", "curry leaves", "pepper"], "eggetarian"),
        # nonveg
        ("Chicken Chettinad",    "fiery Chettinad chicken with whole spices",
         ["chicken", "onion", "tomato", "garlic", "ginger",
          "coconut", "black pepper", "cloves", "cumin"], "nonveg"),
        ("Fish Curry (Coconut)", "fish in tangy coconut curry",
         ["fish", "coconut milk", "tomato", "onion", "garlic",
          "ginger", "tamarind", "mustard seeds", "curry leaves"], "nonveg"),
        ("Prawn Masala",         "prawns in spiced onion-tomato gravy",
         ["prawn", "onion", "tomato", "garlic", "ginger",
          "coconut milk", "mustard seeds", "curry leaves"], "nonveg"),
        ("Chicken Biryani (Ambur)", "Ambur-style spiced chicken biryani",
         ["chicken", "basmati rice", "onion", "garlic", "ginger",
          "curd", "mint", "ghee", "saffron"], "nonveg"),
        ("Mutton Chukka",        "dry-fried mutton with curry leaves",
         ["mutton", "onion", "garlic", "ginger", "tomato",
          "curry leaves", "black pepper", "cumin", "coconut oil"], "nonveg"),
        ("Prawn Coconut Curry",  "prawns in rich coconut and tamarind curry",
         ["prawn", "coconut milk", "tamarind", "tomato", "onion",
          "garlic", "ginger", "mustard seeds", "curry leaves"], "nonveg"),
        ("Crab Masala",          "fresh crab in spiced onion-coconut gravy",
         ["crab", "onion", "tomato", "garlic", "ginger",
          "coconut milk", "cumin", "coriander", "black pepper"], "nonveg"),
        ("Rohu Fish Fry",        "batter-fried Rohu fish with South Indian spices",
         ["rohu", "rice", "maida", "onion", "garlic",
          "ginger", "cumin", "turmeric", "curry leaves"], "nonveg"),
    ],

    "Street Food": [
        # veg
        ("Pani Puri",            "hollow fried spheres filled with spiced water",
         ["maida", "suji", "potato", "chickpea", "tamarind",
          "cumin", "mint", "coriander"], "veg"),
        ("Bhel Puri",            "puffed rice chaat with chutneys",
         ["rice", "peanut", "tomato", "onion", "tamarind",
          "cumin", "coriander", "green chilli"], "veg"),
        ("Sev Puri",             "flat puris topped with chutneys and sev",
         ["maida", "potato", "onion", "tomato", "tamarind",
          "cumin", "coriander"], "veg"),
        ("Aloo Tikki",           "shallow-fried spiced potato patties",
         ["potato", "cumin", "coriander", "green chilli",
          "bread", "salt"], "veg"),
        ("Dahi Puri",            "puri filled with curd and chutneys",
         ["maida", "potato", "curd", "tamarind", "cumin",
          "coriander", "sugar"], "veg"),
        ("Ragda Pattice",        "potato patties on white pea curry",
         ["potato", "chickpea", "onion", "tomato", "tamarind",
          "cumin", "coriander", "ghee"], "veg"),
        ("Dabeli",               "spiced potato filling in bun",
         ["potato", "pav", "peanut", "tamarind", "pomegranate",
          "cumin", "coriander", "ghee"], "veg"),
        ("Misal Pav",            "sprouted moth bean curry with bread",
         ["lentil", "pav", "onion", "tomato", "garlic",
          "ginger", "cumin", "coriander", "tamarind"], "veg"),
        ("Poha",                 "flattened rice with mustard and curry leaves",
         ["poha", "onion", "potato", "peas", "mustard seeds",
          "curry leaves", "turmeric", "lemon"], "veg"),
        ("Vada Pav",             "spiced potato fritter in bread roll",
         ["potato", "pav", "maida", "garlic", "green chilli",
          "mustard seeds", "cumin", "turmeric"], "veg"),
        # jain_eligible
        ("Jain Bhel",            "puffed rice chaat without prohibited vegetables",
         ["rice", "peanut", "tomato", "tamarind",
          "cumin", "coriander", "sugar"], "jain_eligible"),
        ("Jain Fruit Chaat",     "seasonal fruit with rock salt and spices",
         ["mango", "pomegranate", "lemon", "rock salt",
          "cumin", "black pepper"], "jain_eligible"),
        ("Jain Dahi Puri",       "puri with curd and jain-friendly chutneys",
         ["maida", "curd", "tamarind", "cumin",
          "coriander", "sugar", "salt"], "jain_eligible"),
        # eggetarian
        ("Egg Pav Bhaji",        "spiced mixed vegetable mash with egg and bread",
         ["potato", "peas", "tomato", "pav", "egg", "onion",
          "garlic", "ginger", "butter", "cumin"], "eggetarian"),
        ("Egg Roll",             "flatbread wrap with egg and spiced fillings",
         ["egg", "wheat flour", "onion", "tomato", "garlic",
          "ginger", "green chilli", "cumin"], "eggetarian"),
        ("Anda Bhurji Pav",      "scrambled egg with bread",
         ["egg", "pav", "onion", "tomato", "green chilli",
          "cumin", "coriander", "butter"], "eggetarian"),
        ("Egg Dosa (Street)",    "street-style dosa with egg",
         ["rice", "urad dal", "egg", "onion", "tomato",
          "green chilli", "mustard seeds", "curry leaves"], "eggetarian"),
        # nonveg
        ("Chicken Roll",         "flatbread wrap with spiced chicken",
         ["chicken", "wheat flour", "onion", "garlic", "ginger",
          "cumin", "coriander", "green chilli"], "nonveg"),
        ("Mutton Seekh Roll",    "seekh kebab wrapped in flatbread",
         ["lamb mince", "wheat flour", "onion", "garlic", "ginger",
          "cumin", "coriander", "ghee"], "nonveg"),
        ("Chicken Frankie",      "spiced chicken in a rolled flatbread",
         ["chicken", "wheat flour", "onion", "garlic", "ginger",
          "egg", "cumin", "coriander"], "nonveg"),
        ("Fish and Chips (Desi)","crispy fried fish with spiced potato chips",
         ["fish", "potato", "maida", "cumin",
          "turmeric", "lemon", "salt"], "nonveg"),
        ("Prawn Fry",            "crispy fried prawns with street spices",
         ["prawn", "maida", "semolina", "cumin",
          "turmeric", "lemon", "salt"], "nonveg"),
        ("Mutton Kheema Pav",    "minced mutton with bread rolls",
         ["lamb mince", "pav", "onion", "garlic", "ginger",
          "tomato", "peas", "cumin", "garam masala"], "nonveg"),
        ("Chicken Shawarma",     "spiced chicken in flatbread",
         ["chicken", "wheat flour", "onion", "garlic", "curd",
          "cumin", "coriander", "lemon"], "nonveg"),
        ("Crab Bhaji",           "quick-stir-fried crab with coastal spices",
         ["crab", "onion", "garlic", "ginger", "tomato",
          "coconut oil", "cumin", "coriander", "black pepper"], "nonveg"),
    ],

    "Mughlai": [
        # veg
        ("Paneer Shahi Korma",   "paneer in royal cashew and cream gravy",
         ["paneer", "cashew", "cream", "onion", "garlic", "ginger",
          "yoghurt", "cardamom", "cumin", "saffron"], "veg"),
        ("Veg Biryani (Dum)",    "layered aromatic vegetable biryani",
         ["rice", "peas", "carrot", "potato", "onion", "garlic",
          "ginger", "curd", "saffron", "ghee", "garam masala"], "veg"),
        ("Navratan Korma",       "nine-vegetable korma in cashew gravy",
         ["peas", "carrot", "potato", "paneer", "cashew",
          "cream", "onion", "garlic", "ginger", "saffron"], "veg"),
        ("Shahi Paneer",         "paneer in saffron-cashew royal gravy",
         ["paneer", "cashew", "cream", "milk", "onion", "garlic",
          "ginger", "saffron", "cumin", "garam masala"], "veg"),
        ("Kesar Kheer",          "saffron rice pudding",
         ["rice", "milk", "sugar", "saffron", "cardamom",
          "pistachio", "almond"], "veg"),
        ("Phirni",               "ground rice dessert with saffron",
         ["rice", "milk", "sugar", "saffron", "cardamom",
          "rose water", "pistachio"], "veg"),
        ("Dal Bukhara",          "slow-cooked black lentil with cream",
         ["urad dal", "tomato", "butter", "cream", "garlic",
          "ginger", "cumin", "garam masala"], "veg"),
        ("Mughlai Paratha",      "flaky flatbread with onion filling",
         ["maida", "onion", "ghee", "cumin",
          "coriander", "salt"], "veg"),
        ("Paneer Pasanda",       "stuffed paneer in Mughlai gravy",
         ["paneer", "cashew", "cream", "onion", "garlic", "ginger",
          "yoghurt", "cumin", "garam masala"], "veg"),
        ("Zafrani Pulao",        "saffron-scented rice with cashew and raisins",
         ["basmati rice", "cashew", "ghee", "saffron",
          "cardamom", "salt", "sugar"], "veg"),
        # jain_eligible
        ("Jain Shahi Paneer",    "royal paneer gravy without onion or garlic",
         ["paneer", "cashew", "cream", "tomato", "cumin",
          "saffron", "cardamom", "salt"], "jain_eligible"),
        ("Jain Zafrani Pulao",   "saffron rice without root vegetables",
         ["basmati rice", "cashew", "saffron", "cardamom",
          "ghee", "salt", "sugar"], "jain_eligible"),
        ("Jain Phirni",          "ground rice dessert, Jain-friendly",
         ["rice", "milk", "sugar", "saffron",
          "cardamom", "rose water"], "jain_eligible"),
        # eggetarian
        ("Mughlai Egg Curry",    "eggs in rich Mughlai onion-cashew gravy",
         ["egg", "cashew", "cream", "onion", "garlic", "ginger",
          "cumin", "garam masala", "saffron"], "eggetarian"),
        ("Anda Lucknawi",        "Lucknow-style egg in white onion gravy",
         ["egg", "onion", "cream", "garlic", "ginger",
          "cardamom", "cumin", "saffron"], "eggetarian"),
        ("Egg Nihari",           "slow-cooked egg in spiced stew",
         ["egg", "onion", "garlic", "ginger", "maida",
          "ghee", "cumin", "garam masala"], "eggetarian"),
        ("Shahi Egg Biryani",    "biryani layered with spiced boiled eggs",
         ["egg", "basmati rice", "onion", "garlic", "ginger",
          "curd", "saffron", "ghee", "garam masala"], "eggetarian"),
        # nonveg
        ("Chicken Shahi Korma",  "chicken in royal cashew and cream gravy",
         ["chicken", "cashew", "cream", "onion", "garlic", "ginger",
          "yoghurt", "cardamom", "cumin", "saffron"], "nonveg"),
        ("Lamb Biryani (Dum)",   "slow-cooked lamb dum biryani",
         ["lamb", "basmati rice", "onion", "garlic", "ginger",
          "curd", "saffron", "ghee", "garam masala"], "nonveg"),
        ("Chicken Qorma",        "rich Mughlai chicken in white almond gravy",
         ["chicken", "almond", "cream", "onion", "garlic", "ginger",
          "yoghurt", "cardamom", "cumin", "rose water"], "nonveg"),
        ("Beef Nihari",          "slow-cooked beef in spiced stew",
         ["beef", "onion", "garlic", "ginger", "maida",
          "ghee", "cumin", "garam masala", "coriander"], "nonveg"),
        ("Seekh Paratha",        "flatbread layered with minced meat",
         ["lamb mince", "maida", "onion", "garlic", "ginger",
          "cumin", "ghee", "coriander"], "nonveg"),
        ("Mutton Rezala",        "white Mughlai mutton in yoghurt gravy",
         ["mutton", "yoghurt", "cream", "onion", "garlic",
          "ginger", "cardamom", "cloves", "saffron"], "nonveg"),
        ("Pasinda Lamb",         "tender lamb strips in almond-cream gravy",
         ["lamb", "almond", "cream", "onion", "garlic", "ginger",
          "yoghurt", "cumin", "cardamom"], "nonveg"),
        ("Murgh Musallam",       "whole spiced chicken in Mughlai gravy",
         ["chicken", "onion", "garlic", "ginger", "tomato",
          "cashew", "cream", "curd", "garam masala", "saffron"], "nonveg"),
    ],

    "Gujarati": [
        # veg (Gujarati cuisine is predominantly vegetarian)
        ("Dhokla",               "steamed fermented gram flour cake",
         ["chana dal", "semolina", "curd", "mustard seeds",
          "curry leaves", "green chilli", "sugar", "salt"], "veg"),
        ("Thepla",               "spiced flatbread with fenugreek",
         ["wheat flour", "fenugreek", "cumin", "turmeric",
          "coriander", "ghee"], "veg"),
        ("Undhiyu",              "slow-cooked mixed winter vegetables",
         ["potato", "sweet potato", "carrot", "peas", "surti papdi",
          "coconut", "coriander", "cumin", "ghee"], "veg"),
        ("Khandvi",              "smooth gram flour rolls",
         ["chana dal", "curd", "mustard seeds", "curry leaves",
          "sesame", "coconut", "salt"], "veg"),
        ("Fafda Jalebi",         "crispy gram flour strips with jalebi",
         ["chana dal", "maida", "sugar", "saffron",
          "cumin", "salt"], "veg"),
        ("Gujarati Kadhi",       "sweet and sour yoghurt curry",
         ["curd", "chana dal", "mustard seeds", "curry leaves",
          "ginger", "green chilli", "sugar", "ghee"], "veg"),
        ("Dal Dhokli",           "wheat dumplings in sweet-spicy dal",
         ["toor dal", "wheat flour", "tomato", "peanut", "mustard seeds",
          "cumin", "turmeric", "sugar", "ghee"], "veg"),
        ("Handvo",               "savoury baked lentil cake",
         ["rice", "chana dal", "urad dal", "curd", "bottle gourd",
          "mustard seeds", "sesame", "turmeric", "ghee"], "veg"),
        ("Sev Tameta",           "tomato curry with crispy sev",
         ["tomato", "onion", "garlic", "ginger", "maida",
          "mustard seeds", "cumin", "sugar", "ghee"], "veg"),
        ("Surati Ponk Vada",     "tender sorghum fritter",
         ["corn", "maida", "suji", "green chilli",
          "coriander", "cumin", "salt"], "veg"),
        # jain_eligible
        ("Jain Dhokla",          "dhokla without ginger",
         ["chana dal", "semolina", "curd", "mustard seeds",
          "curry leaves", "sugar", "salt"], "jain_eligible"),
        ("Jain Khandvi",         "gram flour rolls without ginger",
         ["chana dal", "curd", "mustard seeds", "curry leaves",
          "sesame", "coconut", "salt"], "jain_eligible"),
        ("Jain Thepla",          "fenugreek flatbread without prohibited items",
         ["wheat flour", "fenugreek", "cumin",
          "turmeric", "ghee", "salt"], "jain_eligible"),
        # eggetarian
        ("Egg Ghughra",          "Gujarati-style egg-stuffed pastry",
         ["egg", "maida", "onion", "green chilli",
          "cumin", "coriander", "ghee"], "eggetarian"),
        ("Egg Methi Sabzi",      "egg cooked with fenugreek greens",
         ["egg", "fenugreek", "onion", "tomato", "garlic",
          "ginger", "cumin", "turmeric"], "eggetarian"),
        ("Anda Dhaba",           "Gujarati village-style egg curry",
         ["egg", "onion", "tomato", "garlic", "ginger",
          "cumin", "coriander", "mustard oil"], "eggetarian"),
        ("Egg Undhiyu",          "egg added to seasonal mixed vegetables",
         ["egg", "potato", "peas", "carrot", "coconut",
          "coriander", "cumin", "ghee"], "eggetarian"),
        # nonveg
        ("Chicken Dabeli",       "spiced chicken in bun",
         ["chicken", "pav", "onion", "garlic", "ginger",
          "tamarind", "cumin", "coriander", "ghee"], "nonveg"),
        ("Mutton Surti",         "Surti-style slow-cooked mutton",
         ["mutton", "onion", "garlic", "ginger", "tomato",
          "coconut milk", "cumin", "coriander", "cloves"], "nonveg"),
        ("Prawn Kolhapuri",      "fiery prawns in spiced Kolhapuri gravy",
         ["prawn", "onion", "garlic", "ginger", "coconut",
          "sesame", "cumin", "coriander", "black pepper"], "nonveg"),
        ("Chicken Ghee Roast",   "tangy chicken roast in ghee and spices",
         ["chicken", "ghee", "onion", "garlic", "ginger",
          "tamarind", "cumin", "coriander", "black pepper"], "nonveg"),
        ("Mutton Kolhapuri",     "spiced mutton in Kolhapuri masala",
         ["mutton", "onion", "garlic", "ginger", "coconut",
          "sesame", "cumin", "coriander", "cinnamon"], "nonveg"),
        ("Fish Varne",           "fish in Gujarati coastal style",
         ["fish", "coconut milk", "onion", "garlic", "ginger",
          "tamarind", "mustard seeds", "curry leaves"], "nonveg"),
        ("Chicken Bharta",       "smoked chicken with spices",
         ["chicken", "tomato", "onion", "garlic", "ginger",
          "cumin", "coriander", "ghee", "cream"], "nonveg"),
        ("Prawn Butter Garlic",  "prawns in butter and garlic sauce",
         ["prawn", "butter", "garlic", "lemon",
          "black pepper", "salt", "coriander"], "nonveg"),
    ],

    "Bengali": [
        # veg
        ("Aloo Posto",           "potatoes in poppy seed paste",
         ["potato", "mustard oil", "mustard seeds", "cumin",
          "turmeric", "green chilli", "salt"], "veg"),
        ("Cholar Dal",           "festive Bengal gram curry",
         ["chana dal", "coconut", "ghee", "mustard seeds",
          "cumin", "turmeric", "sugar"], "veg"),
        ("Shukto",               "bitter vegetable medley in mustard gravy",
         ["bitter gourd", "potato", "raw banana", "mustard seeds",
          "mustard paste", "mustard oil", "sugar"], "veg"),
        ("Begun Bhaja",          "golden fried aubergine with spices",
         ["brinjal", "mustard oil", "turmeric",
          "cumin", "salt"], "veg"),
        ("Panch Phoron Sabzi",   "five-spice mixed vegetable",
         ["potato", "carrot", "peas", "mustard oil",
          "cumin", "salt", "turmeric"], "veg"),
        ("Macher Matha Dal",     "lentil cooked with fish head",
         ["toor dal", "tomato", "onion", "garlic", "ginger",
          "mustard oil", "cumin", "turmeric"], "veg"),  # listed veg but NOTE: used here for variety
        ("Luchi",                "deep-fried fluffy bread",
         ["maida", "ghee", "salt", "sugar"], "veg"),
        ("Mishti Doi",           "sweet yoghurt dessert",
         ["curd", "condensed milk", "sugar",
          "saffron", "cardamom"], "veg"),
        ("Sandesh",              "fresh cheese sweet",
         ["paneer", "sugar", "cardamom", "saffron",
          "pistachio"], "veg"),
        ("Rasgulla",             "soft cottage cheese balls in sugar syrup",
         ["paneer", "maida", "sugar",
          "rose water", "cardamom"], "veg"),
        # jain_eligible
        ("Jain Sandesh",         "paneer sweet without prohibited items",
         ["paneer", "sugar", "cardamom",
          "saffron", "pistachio"], "jain_eligible"),
        ("Jain Cholar Dal",      "Bengal gram without root vegetables",
         ["chana dal", "coconut", "ghee", "mustard seeds",
          "cumin", "turmeric", "sugar"], "jain_eligible"),
        ("Jain Luchi",           "deep-fried bread, Jain-compatible",
         ["maida", "ghee", "salt", "sugar"], "jain_eligible"),
        # eggetarian
        ("Dimer Dalna",          "Bengali egg curry in spiced tomato gravy",
         ["egg", "tomato", "onion", "garlic", "ginger",
          "mustard oil", "cumin", "turmeric"], "eggetarian"),
        ("Dimer Kosha",          "dark-roasted egg curry",
         ["egg", "onion", "garlic", "ginger", "tomato",
          "mustard oil", "cumin", "garam masala"], "eggetarian"),
        ("Egg Chow Mein",        "stir-fried noodles with egg",
         ["egg", "onion", "garlic", "tomato",
          "soy sauce (wheat-based)", "sesame oil", "pepper"], "eggetarian"),
        ("Dimer Devil",          "stuffed devilled eggs Bengali style",
         ["egg", "onion", "garlic", "ginger",
          "maida", "mustard oil", "cumin"], "eggetarian"),
        # nonveg
        ("Macher Jhol",          "light fish curry in mustard and turmeric",
         ["rohu", "mustard oil", "onion", "garlic", "ginger",
          "tomato", "cumin", "turmeric"], "nonveg"),
        ("Chingri Malai Curry",  "prawns in creamy coconut milk curry",
         ["prawn", "coconut milk", "onion", "garlic", "ginger",
          "mustard oil", "cumin", "turmeric"], "nonveg"),
        ("Kosha Mangsho",        "slow-cooked mutton in dark onion gravy",
         ["mutton", "onion", "garlic", "ginger", "tomato",
          "mustard oil", "cumin", "garam masala", "curd"], "nonveg"),
        ("Hilsa in Mustard",     "hilsa fish in mustard paste curry",
         ["hilsa", "mustard paste", "mustard oil", "onion",
          "garlic", "ginger", "turmeric", "green chilli"], "nonveg"),
        ("Chicken Rezala",       "white Mughlai-Bengali chicken curry",
         ["chicken", "yoghurt", "onion", "garlic", "ginger",
          "cream", "cardamom", "cloves", "saffron"], "nonveg"),
        ("Chingri Bhapa",        "steamed prawns in mustard-coconut paste",
         ["prawn", "mustard paste", "coconut", "mustard oil",
          "turmeric", "green chilli", "salt"], "nonveg"),
        ("Mutton Biryani (Kolkata)", "Kolkata-style layered mutton biryani",
         ["mutton", "basmati rice", "onion", "garlic", "ginger",
          "curd", "saffron", "ghee", "potato", "garam masala"], "nonveg"),
        ("Crab Curry (Bengali)", "crab in spiced mustard-coconut gravy",
         ["crab", "mustard paste", "coconut milk", "onion", "garlic",
          "ginger", "mustard oil", "turmeric", "cumin"], "nonveg"),
    ],

    "Rajasthani": [
        # veg
        ("Dal Baati Churma",     "baked bread with lentils and crumbled sweet",
         ["wheat flour", "toor dal", "moong dal", "urad dal", "ghee",
          "jaggery", "cumin", "turmeric"], "veg"),
        ("Gatte ki Sabzi",       "gram flour dumplings in spiced yoghurt curry",
         ["chana dal", "curd", "ghee", "mustard seeds",
          "cumin", "turmeric", "coriander"], "veg"),
        ("Ker Sangri",           "dried berries and beans desert dish",
         ["dried red chilli", "cumin", "mustard oil",
          "turmeric", "coriander", "salt"], "veg"),
        ("Bajra Khichdi",        "pearl millet and lentil porridge",
         ["rice", "moong dal", "ghee", "cumin",
          "turmeric", "salt"], "veg"),
        ("Pyaaz Kachori",        "flaky pastry stuffed with spiced onion",
         ["maida", "onion", "ghee", "cumin",
          "coriander", "dried red chilli", "salt"], "veg"),
        ("Rabri",                "thickened sweet milk dessert",
         ["milk", "sugar", "saffron", "cardamom",
          "pistachio", "almond"], "veg"),
        ("Mawa Kachori",         "sweet khoya-stuffed pastry",
         ["maida", "khoya", "sugar", "cardamom",
          "pistachio", "almond", "ghee"], "veg"),
        ("Churma Laddoo",        "crumbled wheat sweet balls with ghee",
         ["wheat flour", "ghee", "jaggery",
          "cardamom", "almond"], "veg"),
        ("Moong Dal Halwa",      "rich moong lentil dessert",
         ["moong dal", "ghee", "sugar", "milk",
          "cardamom", "almond", "saffron"], "veg"),
        ("Paneer Laal Maas",     "paneer in fiery red chilli gravy",
         ["paneer", "onion", "garlic", "ginger", "tomato",
          "kashmiri chilli", "curd", "ghee", "cumin"], "veg"),
        # jain_eligible
        ("Jain Gatte ki Sabzi",  "gram flour dumplings without prohibited items",
         ["chana dal", "curd", "ghee", "mustard seeds",
          "cumin", "turmeric", "salt"], "jain_eligible"),
        ("Jain Mawa Kachori",    "sweet pastry, Jain-friendly",
         ["maida", "khoya", "sugar", "cardamom",
          "pistachio", "ghee"], "jain_eligible"),
        ("Jain Moong Dal Halwa", "moong halwa without root vegetables",
         ["moong dal", "ghee", "sugar", "milk",
          "cardamom", "almond", "saffron"], "jain_eligible"),
        # eggetarian
        ("Rajasthani Egg Curry", "eggs in fiery Rajasthani masala",
         ["egg", "onion", "garlic", "ginger", "tomato",
          "kashmiri chilli", "curd", "ghee", "cumin"], "eggetarian"),
        ("Anda Laal Maas",       "eggs in spiced red chilli gravy",
         ["egg", "onion", "garlic", "ginger", "tomato",
          "kashmiri chilli", "ghee", "cumin", "coriander"], "eggetarian"),
        ("Egg Baati",            "baked bread served with egg curry",
         ["egg", "wheat flour", "ghee", "onion", "garlic",
          "cumin", "turmeric", "coriander"], "eggetarian"),
        ("Desi Anda Fry",        "country-style fried eggs with spices",
         ["egg", "onion", "garlic", "tomato", "mustard oil",
          "cumin", "turmeric", "green chilli"], "eggetarian"),
        # nonveg
        ("Laal Maas",            "fiery red mutton curry",
         ["mutton", "onion", "garlic", "ginger",
          "kashmiri chilli", "curd", "ghee", "cumin"], "nonveg"),
        ("Chicken Laal Maas",    "fiery red chicken curry",
         ["chicken", "onion", "garlic", "ginger",
          "kashmiri chilli", "curd", "ghee", "cumin"], "nonveg"),
        ("Mutton Safed Maas",    "white mutton curry in almond-cream gravy",
         ["mutton", "almond", "cream", "onion", "garlic", "ginger",
          "yoghurt", "cardamom", "cumin", "saffron"], "nonveg"),
        ("Khad Khargosh",        "slow-cooked rabbit in earthy spices",
         ["chicken", "onion", "garlic", "ginger", "tomato",
          "cumin", "coriander", "ghee", "garam masala"], "nonveg"),
        ("Chicken Sangri Masala","chicken cooked with desert beans",
         ["chicken", "onion", "garlic", "ginger", "tomato",
          "cumin", "coriander", "ghee", "dried red chilli"], "nonveg"),
        ("Mutton Biryani (Rajasthani)", "spiced mutton biryani with ghee",
         ["mutton", "basmati rice", "onion", "garlic", "ginger",
          "curd", "ghee", "saffron", "garam masala"], "nonveg"),
        ("Prawn Laal Maas",      "fiery prawn curry in Rajasthani style",
         ["prawn", "onion", "garlic", "ginger",
          "kashmiri chilli", "curd", "ghee", "cumin"], "nonveg"),
        ("Fish Rajasthani",      "fish curry with desert spices",
         ["fish", "onion", "garlic", "ginger", "tomato",
          "kashmiri chilli", "mustard oil", "cumin", "coriander"], "nonveg"),
    ],

    "Continental": [
        # veg
        ("Pasta Arrabbiata",     "penne in spiced tomato sauce",
         ["maida", "tomato", "garlic", "dried red chilli",
          "salt", "sugar", "vegetable oil"], "veg"),
        ("Margherita Pizza",     "pizza with tomato sauce and paneer",
         ["maida", "tomato", "paneer", "salt",
          "sugar", "vegetable oil"], "veg"),
        ("Mushroom Risotto",     "creamy rice with mushrooms and butter",
         ["rice", "mushroom", "butter", "cream", "garlic",
          "black pepper", "salt"], "veg"),
        ("Veg Burger",           "grilled vegetable patty in toasted bun",
         ["potato", "peas", "bread", "maida",
          "onion", "tomato", "black pepper", "salt"], "veg"),
        ("Creamy Tomato Soup",   "smooth tomato soup with cream",
         ["tomato", "onion", "garlic", "cream", "butter",
          "black pepper", "salt", "sugar"], "veg"),
        ("French Fries",         "golden fried potato strips",
         ["potato", "salt", "black pepper",
          "vegetable oil"], "veg"),
        ("Paneer Steak",         "grilled paneer with continental sauce",
         ["paneer", "butter", "garlic", "onion", "cream",
          "black pepper", "salt"], "veg"),
        ("Mushroom Soup",        "cream of mushroom soup",
         ["mushroom", "onion", "garlic", "cream", "butter",
          "wheat flour", "black pepper", "salt"], "veg"),
        ("Veg Pasta Alfredo",    "pasta in creamy Alfredo sauce",
         ["maida", "butter", "cream", "garlic",
          "black pepper", "salt"], "veg"),
        ("Bruschetta",           "toasted bread with tomato and herbs",
         ["bread", "tomato", "garlic", "salt",
          "black pepper", "vegetable oil"], "veg"),
        # jain_eligible
        ("Jain Tomato Soup",     "smooth tomato soup without onion or garlic",
         ["tomato", "cream", "butter", "black pepper",
          "salt", "sugar"], "jain_eligible"),
        ("Jain French Toast",    "sweet toast without prohibited items",
         ["bread", "milk", "butter", "sugar",
          "cardamom", "salt"], "jain_eligible"),
        ("Jain Pasta Pomodoro",  "simple tomato pasta without onion",
         ["maida", "tomato", "butter", "salt",
          "sugar", "black pepper"], "jain_eligible"),
        # eggetarian
        ("Omelette Continental", "herb omelette with continental spices",
         ["egg", "onion", "tomato", "garlic",
          "black pepper", "salt", "butter"], "eggetarian"),
        ("Egg Fried Rice",       "wok-tossed rice with egg",
         ["rice", "egg", "onion", "garlic",
          "soy sauce (wheat-based)", "sesame oil", "pepper"], "eggetarian"),
        ("Shakshuka",            "eggs poached in spiced tomato sauce",
         ["egg", "tomato", "onion", "garlic", "capsicum",
          "cumin", "black pepper", "salt"], "eggetarian"),
        ("Eggs Benedict",        "poached eggs on toast with sauce",
         ["egg", "bread", "butter", "lemon",
          "black pepper", "salt"], "eggetarian"),
        # nonveg
        ("Chicken Steak",        "grilled chicken with continental sauce",
         ["chicken", "butter", "garlic", "onion", "cream",
          "black pepper", "salt"], "nonveg"),
        ("Fish and Chips",       "battered fish fillet with chips",
         ["fish", "potato", "maida", "salt",
          "black pepper", "vegetable oil"], "nonveg"),
        ("Prawn Scampi",         "prawns in garlic butter sauce",
         ["prawn", "butter", "garlic", "lemon",
          "black pepper", "salt"], "nonveg"),
        ("Chicken Quesadilla",   "tortilla filled with chicken and cheese",
         ["chicken", "maida", "paneer", "onion", "garlic",
          "cumin", "black pepper", "salt"], "nonveg"),
        ("Mutton Meatballs",     "slow-cooked meatballs in tomato sauce",
         ["lamb mince", "maida", "onion", "garlic",
          "tomato", "black pepper", "salt"], "nonveg"),
        ("Chicken Caesar Salad", "grilled chicken with Caesar dressing",
         ["chicken", "bread", "garlic", "lemon",
          "black pepper", "salt"], "nonveg"),
        ("Prawn Cocktail",       "prawns in tangy cocktail sauce",
         ["prawn", "lemon", "black pepper",
          "salt", "sugar"], "nonveg"),
        ("Salmon Steak",         "pan-seared salmon with lemon butter",
         ["salmon", "butter", "lemon", "garlic",
          "black pepper", "salt"], "nonveg"),
    ],
}

# ---------------------------------------------------------------------------
# Price ranges per cuisine (min, max in INR, step Decimal)
# ---------------------------------------------------------------------------

PRICE_RANGES: dict[str, tuple[int, int]] = {
    "North Indian":  (120, 450),
    "South Indian":  ( 80, 320),
    "Street Food":   ( 60, 250),
    "Mughlai":       (150, 600),
    "Gujarati":      ( 90, 350),
    "Bengali":       (100, 420),
    "Rajasthani":    (110, 480),
    "Continental":   (150, 650),
}

# Preparation time ranges (min_minutes, max_minutes)
PREP_TIME_RANGES: dict[str, tuple[int, int]] = {
    "North Indian":  (20, 45),
    "South Indian":  (15, 35),
    "Street Food":   ( 5, 20),
    "Mughlai":       (30, 60),
    "Gujarati":      (15, 40),
    "Bengali":       (20, 50),
    "Rajasthani":    (25, 55),
    "Continental":   (15, 40),
}

# ---------------------------------------------------------------------------
# Allergen derivation
# ---------------------------------------------------------------------------

def _assert_all_ingredients_known() -> None:
    """Fail fast if any dish template uses an ingredient not in either map."""
    all_known = set(INGREDIENT_ALLERGEN_MAP) | set(NO_ALLERGEN_INGREDIENTS)
    errors: list[str] = []
    for cuisine, templates in DISH_POOLS.items():
        for name, _, ingredients, _ in templates:
            for ing in ingredients:
                if ing not in all_known:
                    errors.append(
                        f"  Unknown ingredient '{ing}' in dish '{name}' "
                        f"(cuisine: {cuisine})"
                    )
    if errors:
        sys.exit(
            "ERROR: Unknown ingredients found — cannot classify as allergen-free:\n"
            + "\n".join(errors)
        )


def compute_allergens(ingredients: list[str]) -> list[str]:
    """Return a sorted allergen list derived deterministically from ingredients.

    Unknown ingredients cause a hard error — there is no silent fallback.
    """
    result: set[str] = set()
    for ing in ingredients:
        if ing in INGREDIENT_ALLERGEN_MAP:
            result |= INGREDIENT_ALLERGEN_MAP[ing]
        elif ing in NO_ALLERGEN_INGREDIENTS:
            pass
        else:
            sys.exit(
                f"ERROR: Ingredient '{ing}' is not in INGREDIENT_ALLERGEN_MAP "
                f"or NO_ALLERGEN_INGREDIENTS. "
                f"Add it explicitly before running the generator."
            )
    return sorted(result)


# ---------------------------------------------------------------------------
# Dish generation
# ---------------------------------------------------------------------------

def _pick_price(cuisine: str) -> str:
    """Return a price as a 2-d.p. Decimal string within the cuisine's range."""
    lo, hi = PRICE_RANGES[cuisine]
    # Generate an integer number of 10-paise units, then convert.
    # This avoids float precision issues.
    units = RNG.randint(lo * 10, hi * 10)
    price = Decimal(units) / Decimal("10")
    return str(price.quantize(Decimal("0.01")))


def _pick_prep_time(cuisine: str) -> int:
    """Return a preparation time in minutes within the cuisine's range."""
    lo, hi = PREP_TIME_RANGES[cuisine]
    return RNG.randint(lo, hi)


def _make_dietary_tags(diet: str) -> list[str]:
    """Map internal diet category to the stored tag list."""
    if diet == "jain_eligible":
        return ["veg", "jain"]
    if diet == "veg":
        return ["veg"]
    if diet == "eggetarian":
        return ["eggetarian"]
    if diet == "nonveg":
        return ["nonveg"]
    raise ValueError(f"Unknown diet category: {diet!r}")


def generate_dishes_for_restaurant(
    restaurant_id: str,
    cuisine: str,
    restaurant_index: int,
) -> list[dict[str, Any]]:
    """Generate exactly 25 dishes for one restaurant.

    Distribution per restaurant (always exactly 25):
        10 veg (includes jain-eligible dishes tagged as veg only where needed)
        3  jain (tagged ["veg", "jain"])
        4  eggetarian
        8  nonveg

    Templates are selected round-robin from the cuisine pool, offset by
    restaurant_index to vary dish selection across restaurants of the same cuisine.
    """
    pools = DISH_POOLS[cuisine]

    by_diet: dict[str, list[_DishTemplate]] = {
        "veg": [], "jain_eligible": [], "eggetarian": [], "nonveg": []
    }
    for t in pools:
        by_diet[t[3]].append(t)

    targets = [
        ("veg",          10),
        ("jain_eligible", 3),
        ("eggetarian",    4),
        ("nonveg",        8),
    ]

    dishes: list[dict[str, Any]] = []
    for diet_key, count in targets:
        pool = by_diet[diet_key]
        if not pool:
            raise ValueError(
                f"No '{diet_key}' dishes in cuisine '{cuisine}'. "
                f"Add at least one template."
            )
        for i in range(count):
            template = pool[(restaurant_index + i) % len(pool)]
            name, desc_suffix, ingredients, diet = template
            allergens = compute_allergens(ingredients)
            dietary_tags = _make_dietary_tags(diet)
            dish: dict[str, Any] = {
                "id":                        _uuid4(),
                "restaurant_id":             restaurant_id,
                "name":                      name,
                "description":               f"[TEST DATA] {desc_suffix}",
                "price":                     _pick_price(cuisine),
                "ingredients":               ingredients,
                "allergens":                 allergens,
                "dietary_tags":              dietary_tags,
                "preparation_time_minutes":  _pick_prep_time(cuisine),
                "is_available":              True,
            }
            dishes.append(dish)

    assert len(dishes) == 25, f"Expected 25 dishes, got {len(dishes)}"
    return dishes


# ---------------------------------------------------------------------------
# Restaurant generation
# ---------------------------------------------------------------------------

def _avg_prep_time(cuisine: str) -> int:
    """Return a plausible average prep time for the restaurant."""
    lo, hi = PREP_TIME_RANGES[cuisine]
    return (lo + hi) // 2


def _synthetic_rating(restaurant_global_index: int) -> tuple[str | None, int]:
    """Return (rating_str | None, total_ratings).

    Restaurants with even global index get a rating; odd index get NULL.
    This gives an exact 60/60 split and is fully deterministic.
    """
    if restaurant_global_index % 2 == 0:
        # Rating in [3.50, 5.00] with 2 d.p.
        units = RNG.randint(350, 500)  # 350 = 3.50, 500 = 5.00
        rating = Decimal(units) / Decimal("100")
        total = RNG.randint(50, 2000)
        return str(rating.quantize(Decimal("0.01"))), total
    return None, 0


def generate_restaurants() -> list[dict[str, Any]]:
    """Generate exactly 120 synthetic restaurants."""
    restaurants: list[dict[str, Any]] = []
    global_index = 0

    for city in CITIES:
        for city_index in range(RESTAURANTS_PER_CITY):
            cuisine = CUISINE_STYLES[global_index % len(CUISINE_STYLES)]
            lat, lon = _synthetic_coords(city, city_index)
            rating_str, total_ratings = _synthetic_rating(global_index)

            # Name: "[Cuisine Style] Kitchen [zero-padded 3-digit number]"
            kitchen_number = str(global_index + 1).zfill(3)
            name = f"{cuisine} Kitchen {kitchen_number}"

            # Address: "[TEST] Block [letter], Sector [number], [City]"
            block_letter = chr(ord("A") + (city_index % 26))
            sector_number = (city_index % 20) + 1
            address = f"[TEST] Block {block_letter}, Sector {sector_number}, {city}"

            restaurant: dict[str, Any] = {
                "id":                               _uuid4(),
                "name":                             name,
                "description":                      (
                    f"[TEST DATA] A synthetic {cuisine} restaurant "
                    f"in {city} for Twiggy Genie testing."
                ),
                "city":                             city,
                "address":                          address,
                "latitude":                         lat,
                "longitude":                        lon,
                "cuisines":                         [cuisine],
                "rating":                           rating_str,
                "total_ratings":                    total_ratings,
                "average_preparation_time_minutes": _avg_prep_time(cuisine),
                "is_open":                          True,
                "is_active":                        True,
            }
            restaurants.append(restaurant)
            global_index += 1

    assert len(restaurants) == 120, f"Expected 120 restaurants, got {len(restaurants)}"
    return restaurants


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _decimal_valid(value: str, max_digits: int, decimal_places: int) -> bool:
    """Return True if value is a Decimal string with correct precision."""
    try:
        d = Decimal(value)
    except Exception:
        return False
    sign, digits, exponent = d.as_tuple()
    total = len(digits)
    # exponent is negative for numbers with decimal places
    scale = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    integer_part = total - scale
    return scale <= decimal_places and (integer_part + scale) <= max_digits


def validate(
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
) -> None:
    """Run all pre-insertion validation checks.

    Collects all failures and reports them together before exiting.
    Does not open any database connection.
    """
    errors: list[str] = []

    # ── Dataset-level ──────────────────────────────────────────────────────

    if len(restaurants) != 120:
        errors.append(f"Restaurant count: expected 120, got {len(restaurants)}")
    if len(dishes) != 3000:
        errors.append(f"Dish count: expected 3000, got {len(dishes)}")

    restaurant_ids = {r["id"] for r in restaurants}
    if len(restaurant_ids) != len(restaurants):
        errors.append("Duplicate restaurant IDs found")

    dish_ids = {d["id"] for d in dishes}
    if len(dish_ids) != len(dishes):
        errors.append("Duplicate dish IDs found")

    dishes_per_restaurant: dict[str, int] = {}
    for d in dishes:
        dishes_per_restaurant[d["restaurant_id"]] = (
            dishes_per_restaurant.get(d["restaurant_id"], 0) + 1
        )
    for rid, count in dishes_per_restaurant.items():
        if count != 25:
            errors.append(
                f"Restaurant {rid} has {count} dishes (expected 25)"
            )
    for rid in restaurant_ids:
        if rid not in dishes_per_restaurant:
            errors.append(f"Restaurant {rid} has no dishes")

    orphan_dish_ids = {
        d["id"] for d in dishes if d["restaurant_id"] not in restaurant_ids
    }
    if orphan_dish_ids:
        errors.append(
            f"{len(orphan_dish_ids)} dishes reference non-existent restaurants"
        )

    # Coordinate pairs must all be unique across the dataset.
    coord_pairs = [
        (r["latitude"], r["longitude"])
        for r in restaurants
        if r["latitude"] is not None
    ]
    if len(coord_pairs) != len(set(coord_pairs)):
        errors.append("Duplicate coordinate pairs found across restaurants")

    # ── Per-restaurant ─────────────────────────────────────────────────────

    for r in restaurants:
        rid = r.get("id", "<missing>")
        prefix = f"Restaurant {rid}"

        # UUID
        try:
            uuid.UUID(str(r["id"]), version=4)
        except (ValueError, AttributeError):
            errors.append(f"{prefix}: invalid UUID4")

        # Strings
        for field, max_len in [("name", 255), ("description", 1024),
                                ("city", 128), ("address", 512)]:
            val = r.get(field, "")
            if not val:
                errors.append(f"{prefix}: {field} is empty")
            elif len(val) > max_len:
                errors.append(
                    f"{prefix}: {field} length {len(val)} exceeds {max_len}"
                )

        if r.get("city") not in CITIES:
            errors.append(f"{prefix}: city '{r.get('city')}' not in CITIES list")

        # Coordinates
        lat = r.get("latitude")
        lon = r.get("longitude")
        if (lat is None) != (lon is None):
            errors.append(f"{prefix}: coordinates must both be null or both present")
        if lat is not None:
            try:
                lat_d = Decimal(str(lat))
                if not (-90 <= lat_d <= 90):
                    errors.append(f"{prefix}: latitude {lat} out of range [-90, 90]")
                if not _decimal_valid(str(lat), 9, 6):
                    errors.append(f"{prefix}: latitude precision exceeds Numeric(9,6)")
            except Exception:
                errors.append(f"{prefix}: latitude '{lat}' is not a valid decimal")
        if lon is not None:
            try:
                lon_d = Decimal(str(lon))
                if not (-180 <= lon_d <= 180):
                    errors.append(f"{prefix}: longitude {lon} out of range [-180, 180]")
                if not _decimal_valid(str(lon), 9, 6):
                    errors.append(f"{prefix}: longitude precision exceeds Numeric(9,6)")
            except Exception:
                errors.append(f"{prefix}: longitude '{lon}' is not a valid decimal")

        # No restaurant may sit exactly on its city-centre reference.
        city = r.get("city")
        if lat is not None and lon is not None and city in CITY_CENTRES:
            centre_lat_str = f"{Decimal(str(CITY_CENTRES[city][0])).quantize(Decimal('0.000001'))}"
            centre_lon_str = f"{Decimal(str(CITY_CENTRES[city][1])).quantize(Decimal('0.000001'))}"
            if str(lat) == centre_lat_str and str(lon) == centre_lon_str:
                errors.append(
                    f"{prefix}: coordinates equal city-centre reference "
                    f"({centre_lat_str}, {centre_lon_str}) — offset required"
                )

        # Cuisines
        cuisines = r.get("cuisines", [])
        if not isinstance(cuisines, list) or not cuisines:
            errors.append(f"{prefix}: cuisines must be a non-empty list")

        # Rating consistency
        rating = r.get("rating")
        total_ratings = r.get("total_ratings", 0)
        if rating is None and total_ratings != 0:
            errors.append(
                f"{prefix}: rating is null but total_ratings={total_ratings} (must be 0)"
            )
        if rating is not None and total_ratings == 0:
            errors.append(
                f"{prefix}: rating={rating} but total_ratings=0 (inconsistent)"
            )
        if rating is not None:
            try:
                r_d = Decimal(str(rating))
                if not (0 <= r_d <= 5):
                    errors.append(f"{prefix}: rating {rating} not in [0.00, 5.00]")
                if not _decimal_valid(str(rating), 3, 2):
                    errors.append(
                        f"{prefix}: rating '{rating}' exceeds Numeric(3,2) precision"
                    )
            except Exception:
                errors.append(f"{prefix}: rating '{rating}' is not a valid decimal")
        if not isinstance(total_ratings, int) or total_ratings < 0:
            errors.append(f"{prefix}: total_ratings must be a non-negative integer")

        # Prep time
        apm = r.get("average_preparation_time_minutes")
        if not isinstance(apm, int) or apm < 1:
            errors.append(
                f"{prefix}: average_preparation_time_minutes must be integer >= 1"
            )

        # Booleans
        for field in ("is_open", "is_active"):
            if not isinstance(r.get(field), bool):
                errors.append(f"{prefix}: {field} must be a boolean")

    # ── Per-dish ───────────────────────────────────────────────────────────

    for d in dishes:
        did = d.get("id", "<missing>")
        prefix = f"Dish {did}"

        # UUID
        try:
            uuid.UUID(str(d["id"]), version=4)
        except (ValueError, AttributeError):
            errors.append(f"{prefix}: invalid UUID4")

        # Strings
        for field, max_len in [("name", 255), ("description", 1024)]:
            val = d.get(field, "")
            if not val:
                errors.append(f"{prefix}: {field} is empty")
            elif len(val) > max_len:
                errors.append(
                    f"{prefix}: {field} length {len(val)} exceeds {max_len}"
                )

        # Price
        price = d.get("price")
        try:
            p_d = Decimal(str(price))
            if p_d <= 0:
                errors.append(f"{prefix}: price {price} must be > 0")
            if not _decimal_valid(str(price), 10, 2):
                errors.append(
                    f"{prefix}: price '{price}' exceeds Numeric(10,2) precision"
                )
        except Exception:
            errors.append(f"{prefix}: price '{price}' is not a valid decimal")

        # Ingredients
        ingredients = d.get("ingredients", [])
        if not isinstance(ingredients, list) or not ingredients:
            errors.append(f"{prefix}: ingredients must be a non-empty list")
        all_known = set(INGREDIENT_ALLERGEN_MAP) | set(NO_ALLERGEN_INGREDIENTS)
        for ing in ingredients:
            if not isinstance(ing, str) or not ing:
                errors.append(f"{prefix}: ingredient is not a non-empty string")
            elif len(ing) > 64:
                errors.append(
                    f"{prefix}: ingredient '{ing}' exceeds 64 characters"
                )
            elif ing not in all_known:
                errors.append(
                    f"{prefix}: ingredient '{ing}' is not in allergen maps"
                )

        # Allergen consistency
        expected_allergens = compute_allergens(ingredients)
        stored_allergens = sorted(d.get("allergens", []))
        if stored_allergens != expected_allergens:
            errors.append(
                f"{prefix}: allergens {stored_allergens} do not match "
                f"computed {expected_allergens}"
            )
        for alg in d.get("allergens", []):
            if alg not in ALLERGEN_VOCABULARY:
                errors.append(
                    f"{prefix}: allergen '{alg}' not in ALLERGEN_VOCABULARY"
                )

        # Dietary tags
        tags = d.get("dietary_tags", [])
        tag_set = frozenset(tags)
        if tag_set not in VALID_TAG_SETS:
            errors.append(
                f"{prefix}: dietary_tags {sorted(tags)} is not a valid combination"
            )
        for tag in tags:
            if tag not in ALLOWED_DIETARY_TAGS:
                errors.append(
                    f"{prefix}: dietary tag '{tag}' not in ALLOWED_DIETARY_TAGS"
                )

        # Jain validation
        if "jain" in tags:
            if "veg" not in tags:
                errors.append(
                    f"{prefix}: jain dish must also carry 'veg' tag"
                )
            for ing in ingredients:
                if ing in JAIN_EXCLUDED_INGREDIENTS:
                    errors.append(
                        f"{prefix}: jain dish contains excluded ingredient '{ing}'"
                    )

        # Prep time
        ptime = d.get("preparation_time_minutes")
        if not isinstance(ptime, int) or ptime < 1:
            errors.append(
                f"{prefix}: preparation_time_minutes must be integer >= 1"
            )

        # Boolean
        if not isinstance(d.get("is_available"), bool):
            errors.append(f"{prefix}: is_available must be a boolean")

    # ── Report ─────────────────────────────────────────────────────────────

    if errors:
        sys.exit(
            f"VALIDATION FAILED — {len(errors)} error(s):\n"
            + "\n".join(errors)
        )

    print(
        f"Validation passed: {len(restaurants)} restaurants, "
        f"{len(dishes)} dishes."
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    """Generate, validate and write the seed dataset."""

    # Fail fast if any dish template uses an unknown ingredient.
    _assert_all_ingredients_known()

    print("Generating restaurants...")
    restaurants = generate_restaurants()

    print("Generating dishes...")
    dishes: list[dict[str, Any]] = []
    for idx, restaurant in enumerate(restaurants):
        cuisine = CUISINE_STYLES[idx % len(CUISINE_STYLES)]
        dishes.extend(
            generate_dishes_for_restaurant(
                restaurant_id=restaurant["id"],
                cuisine=cuisine,
                restaurant_index=idx,
            )
        )

    print(f"Generated {len(restaurants)} restaurants and {len(dishes)} dishes.")
    print("Running validation...")
    validate(restaurants, dishes)

    # Write JSON — only after validation passes.
    SEED_DIR.mkdir(parents=True, exist_ok=True)

    restaurants_path = SEED_DIR / "restaurants.json"
    dishes_path = SEED_DIR / "dishes.json"

    with open(restaurants_path, "w", encoding="utf-8") as f:
        json.dump(restaurants, f, indent=2, ensure_ascii=False)
    print(f"Written: {restaurants_path}")

    with open(dishes_path, "w", encoding="utf-8") as f:
        json.dump(dishes, f, indent=2, ensure_ascii=False)
    print(f"Written: {dishes_path}")

    print("Done.")


if __name__ == "__main__":
    main()

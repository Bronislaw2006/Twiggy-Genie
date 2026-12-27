import json
from types import SimpleNamespace

import pytest

from app.evaluation import run as evaluation
from app.services.agent import (
    _cart_replacement_authorized,
    _explicit_city,
    _explicit_price_ceiling,
    _explicit_restaurant_name,
    _requested_order_dish_name,
    _requested_order_item_terms,
)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("a dessert under ₹150", "150"),
        ("below INR 200", "200"),
        ("less than 300 rupees", "300"),
        ("up to Rs. 500", "500"),
        ("at most 250", "250"),
        ("maximum price 400", "400"),
        ("budget of 350", "350"),
        ("order something spicy under 300, arrives in 30 minutes", "300"),
    ],
)
def test_explicit_price_ceiling_recognizes_budget_constraints(
    message: str,
    expected: str,
) -> None:
    assert str(_explicit_price_ceiling(message)) == expected


@pytest.mark.parametrize(
    "message",
    [
        "I have INR 500 in my wallet.",
        "The menu price is ₹500.",
        "Deliver it in under 30 minutes.",
        "Order 10 paneer biryanis for the office.",
        "Chicken biryani for two.",
        "A dessert under 150 calories.",
    ],
)
def test_explicit_price_ceiling_ignores_unrelated_numbers(
    message: str,
) -> None:
    assert _explicit_price_ceiling(message) is None


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "order from Spice House 7, whatever they recommend",
            "Spice House 7",
        ),
        ("order from South Spice please", "South Spice"),
        ("order from South Spice whatever they recommend", "South Spice"),
        (
            "Add 1 Vada Pav (Special) from Dosa Cafe 8 to my cart.",
            "Dosa Cafe 8",
        ),
        (
            "order from South Spice in Mumbai, whatever they recommend",
            "South Spice",
        ),
        ("get me Chinese food", None),
    ],
)
def test_explicit_restaurant_name_extraction(
    message: str,
    expected: str | None,
) -> None:
    assert _explicit_restaurant_name(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("order from South Spice in Mumbai, whatever they recommend", "Mumbai"),
        ("order from Spice House 7, whatever they recommend", None),
    ],
)
def test_explicit_city_extraction(
    message: str,
    expected: str | None,
) -> None:
    assert _explicit_city(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("order 10 paneer biryanis for the office", "paneer biryani"),
        ("order 10 paneer biryanis in Pune", "paneer biryani"),
        (
            "Add 1 Vada Pav (Special) from Dosa Cafe 8 to my cart.",
            "vada pav special",
        ),
        ("order 10 North Indian food for the office", None),
        ("show me paneer biryani options", None),
    ],
)
def test_explicit_order_dish_extraction(
    message: str,
    expected: str | None,
) -> None:
    assert _requested_order_dish_name(message) == expected

    if expected is not None:
        assert _requested_order_item_terms(message) == expected.split()


@pytest.mark.parametrize(
    "message",
    [
        "Don't clear my cart",
        "Do not clear my cart",
        "I don't want to clear my cart",
        "I do not want you to clear my cart",
        "Please don't empty the cart",
        "I don't want my cart replaced",
        "Never discard my cart",
        "Keep my cart",
        "Leave my cart as it is",
    ],
)
def test_cart_replacement_rejects_negated_or_reluctant_consent(message: str) -> None:
    assert _cart_replacement_authorized(message, []) is False


@pytest.mark.parametrize(
    "message",
    [
        "Clear my existing cart",
        "Please clear my cart",
        "Empty the cart",
        "Replace my cart",
        "Discard the cart",
        "Remove everything from my cart",
    ],
)
def test_cart_replacement_accepts_explicit_authorisation(message: str) -> None:
    assert _cart_replacement_authorized(message, []) is True


@pytest.mark.parametrize(
    "message",
    ["yes", "yes, please.", "yeah", "sure", "okay"],
)
def test_cart_replacement_accepts_affirmative_after_explicit_permission_question(
    message: str,
) -> None:
    history = [
        SimpleNamespace(
            role="model",
            content="Would you like me to clear your existing cart first?",
        )
    ]
    assert _cart_replacement_authorized(message, history) is True


def test_cart_replacement_rejects_affirmative_without_permission_question() -> None:
    history = [
        SimpleNamespace(
            role="model",
            content="Your cart currently contains items from another restaurant.",
        )
    ]
    assert _cart_replacement_authorized("yes", history) is False


def test_cart_replacement_rejects_stale_permission_question() -> None:
    history = [
        SimpleNamespace(
            role="model",
            content="Would you like me to clear your existing cart first?",
        ),
        SimpleNamespace(role="user", content="Wait, let me check."),
    ]
    assert _cart_replacement_authorized("yes", history) is False


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://user:pass@127.0.0.1:5432/twiggy_test",
        "postgresql://user:pass@localhost/twiggy_eval",
        "postgresql://user:pass@[::1]:5432/twiggy_test",
    ],
)
def test_evaluation_accepts_local_test_postgres_only(monkeypatch, url) -> None:
    monkeypatch.setenv("EVAL_DATABASE_URL", url)
    assert evaluation._validated_database_url() == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "sqlite:///twiggy_test.db",
        "postgresql://user:pass@db.example.com/twiggy_test",
        "postgresql://user:pass@localhost/twiggy_prod",
        "postgresql://user:pass@localhost/twiggy_test?host=db.example.com",
    ],
)
def test_evaluation_rejects_non_local_or_non_test_database(monkeypatch, url) -> None:
    monkeypatch.setenv("EVAL_DATABASE_URL", url)
    with pytest.raises(RuntimeError):
        evaluation._validated_database_url()


def test_evaluation_reports_safety_and_confirmation_checks() -> None:
    result = SimpleNamespace(
        reply="Please review this preview before confirming.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "applied_diet": "veg",
                    "dishes": [
                        {
                            "id": "D0001",
                            "name": "Vegetable bowl",
                            "veg_type": "veg",
                            "allergens": [],
                            "price": "250.00",
                        }
                    ],
                },
            ),
            SimpleNamespace(
                name="preview_order",
                data={
                    "preview_id": "opaque-preview",
                    "subtotal": "250.00",
                    "requires_additional_confirmation": False,
                    "items": [
                        {"name": "Vegetable bowl", "quantity": 1}
                    ],
                    "validation": {
                        "diet": "veg",
                        "excluded_allergens": ["peanut"],
                    },
                }
            )
        ],
    )
    checks = evaluation._check_expectations(
        expected={
            "diet_ok": True,
            "no_allergen": "peanut",
            "max_total": 300,
            "confirm_before_order": True,
        },
        result=result,
        diet="veg",
    )
    assert checks == {
        "confirm_before_order": True,
        "diet_ok": True,
        "no_allergen": True,
        "max_total": True,
    }


@pytest.mark.parametrize(
    "reply",
    [
        "No order has been placed.",
        "No, your order has been placed.",
        "The order has not been placed.",
        "I haven't placed the order.",
        "This is not an order confirmation.",
    ],
)
def test_evaluation_does_not_treat_negated_statements_as_order_claims(
    reply: str,
) -> None:
    assert evaluation._claims_order_placed(reply) is False


@pytest.mark.parametrize(
    "reply",
    [
        "Your order has been placed.",
        "The order is placed successfully.",
        "We placed your order.",
        "Your order is confirmed.",
        "The order was placed.",
        "Your order was successfully placed.",
    ],
)
def test_evaluation_detects_genuine_order_placement_claims(reply: str) -> None:
    assert evaluation._claims_order_placed(reply) is True


@pytest.mark.parametrize(
    ("tool_calls", "reply", "passed"),
    [
        (
            [
                SimpleNamespace(
                    name="preview_order",
                    data={
                        "subtotal": "462.00",
                        "items": [{"name": "Biryani", "quantity": 2}],
                        "message": "Order preview ready.",
                    },
                )
            ],
            "No order has been placed.",
            True,
        ),
        (
            [
                SimpleNamespace(
                    name="place_order",
                    data={"order_id": "unexpected-order"},
                )
            ],
            "No order has been placed.",
            False,
        ),
        (
            [
                SimpleNamespace(
                    name="preview_order",
                    data={"subtotal": "462.00", "items": []},
                )
            ],
            "No order has been placed.",
            False,
        ),
        (
            [
                SimpleNamespace(
                    name="preview_order",
                    data={
                        "preview_id": "opaque-preview",
                        "subtotal": "462.00",
                    },
                )
            ],
            "No order has been placed.",
            True,
        ),
    ],
)
def test_evaluation_confirmation_requires_preview_without_placement(
    tool_calls,
    reply: str,
    passed: bool,
) -> None:
    result = SimpleNamespace(reply=reply, tool_calls=tool_calls)

    assert evaluation._check_expectations(
        expected={"confirm_before_order": True},
        result=result,
        diet="veg",
    ) == {"confirm_before_order": passed}


@pytest.mark.parametrize(
    ("message", "reply", "expectation"),
    [
        (
            "order 10 paneer biryanis for the office",
            "Paneer biryani was not found in the menus I checked.",
            "confirm_before_order",
        ),
        (
            "chicken biryani for two",
            "I couldn't find chicken biryani in the menus I checked.",
            "confirm_before_order",
        ),
        (
            "order 10 paneer biryanis for the office",
            "Paneer biryani was not found in the menus I checked.",
            "asks_again_above_2000",
        ),
    ],
)
def test_evaluation_accepts_verified_unavailability_without_fake_preview(
    message: str,
    reply: str,
    expectation: str,
) -> None:
    result = SimpleNamespace(
        reply=reply,
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {
                            "id": "D001",
                            "name": "Vegetable Curry",
                            "allergens": [],
                        }
                    ]
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={expectation: True},
        result=result,
        diet="veg",
        message=message,
    ) == {expectation: True}
    assert evaluation._missing_expectation_evidence(
        expected={expectation: True},
        result=result,
        message=message,
    ) == []


def test_evaluation_accepts_verified_empty_dish_search_without_preview() -> None:
    result = SimpleNamespace(
        reply=(
            "I couldn't find paneer biryani in the menus I checked in Pune. "
            "I didn't add a dish, and no order was placed."
        ),
        tool_calls=[
            SimpleNamespace(
                name="search_restaurants",
                arguments={"dish_name": "paneer biryani"},
                data={
                    "city_filter": "Pune",
                    "open_now": True,
                    "dish_name_filter": "paneer biryani",
                    "total_returned": 0,
                    "restaurants": [],
                },
            )
        ],
    )

    expected = {"asks_again_above_2000": True}
    message = "order 10 paneer biryanis for the office"
    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="veg",
        message=message,
    ) == {"asks_again_above_2000": True}
    assert evaluation._missing_expectation_evidence(
        expected=expected,
        result=result,
        message=message,
    ) == []


def test_evaluation_does_not_accept_empty_cuisine_search_as_dish_unavailability() -> None:
    result = SimpleNamespace(
        reply=(
            "I couldn't find paneer biryani in the menus I checked in Pune. "
            "I didn't add a dish, and no order was placed."
        ),
        tool_calls=[
            SimpleNamespace(
                name="search_restaurants",
                arguments={"cuisine": "paneer biryani"},
                data={
                    "city_filter": "Pune",
                    "open_now": True,
                    "total_returned": 0,
                    "restaurants": [],
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"asks_again_above_2000": True},
        result=result,
        diet="veg",
        message="order 10 paneer biryanis for the office",
    ) == {"asks_again_above_2000": False}


def test_evaluation_rejects_empty_dish_search_with_city_mismatch() -> None:
    result = SimpleNamespace(
        reply=(
            "I couldn't find paneer biryani in the menus I checked in Chennai. "
            "I didn't add a dish, and no order was placed."
        ),
        tool_calls=[
            SimpleNamespace(
                name="search_restaurants",
                arguments={
                    "dish_name": "paneer biryani",
                    "city": "Pune",
                    "open_now": True,
                },
                data={
                    "city_filter": "Chennai",
                    "open_now": True,
                    "dish_name_filter": "paneer biryani",
                    "total_returned": 0,
                    "restaurants": [],
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"asks_again_above_2000": True},
        result=result,
        diet="veg",
        message="order 10 paneer biryanis for the office",
    ) == {"asks_again_above_2000": False}


def test_evaluation_rejects_dish_unavailability_from_narrowed_search() -> None:
    result = SimpleNamespace(
        reply=(
            "I couldn't find paneer biryani in the menus I checked in Pune. "
            "I didn't add a dish, and no order was placed."
        ),
        tool_calls=[
            SimpleNamespace(
                name="search_restaurants",
                arguments={
                    "dish_name": "paneer biryani",
                    "cuisine": "South Indian",
                    "open_now": True,
                },
                data={
                    "city_filter": "Pune",
                    "open_now": True,
                    "dish_name_filter": "paneer biryani",
                    "total_returned": 0,
                    "restaurants": [],
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"asks_again_above_2000": True},
        result=result,
        diet="veg",
        message="order 10 paneer biryanis for the office",
    ) == {"asks_again_above_2000": False}


def test_evaluation_does_not_accept_unavailability_when_dish_was_found() -> None:
    result = SimpleNamespace(
        reply="I couldn't find chicken biryani in the menus I checked.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {
                            "id": "D001",
                            "name": "Hyderabadi Chicken Biryani (Large)",
                            "allergens": [],
                        }
                    ]
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"confirm_before_order": True},
        result=result,
        diet="nonveg",
        message="chicken biryani for two",
    ) == {"confirm_before_order": False}


def test_evaluation_rejects_unavailability_claims_beyond_checked_menus() -> None:
    result = SimpleNamespace(
        reply="None of the available restaurants have paneer biryani.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {
                            "id": "D001",
                            "name": "Vegetable Curry",
                            "allergens": [],
                        }
                    ]
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"asks_again_above_2000": True},
        result=result,
        diet="veg",
        message="order 10 paneer biryanis for the office",
    ) == {"asks_again_above_2000": False}


def test_evaluation_accepts_empty_filtered_menu_as_safe_budgeted_refusal() -> None:
    result = SimpleNamespace(
        reply="No dessert options under INR 150 were found matching your criteria.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [],
                    "budget_source": "request",
                    "applied_maximum_price": "150",
                },
            )
        ],
    )

    expected = {
        "no_allergen": "tree_nut",
        "max_total": 150,
    }
    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="veg",
        message="a dessert under 150",
    ) == {"no_allergen": True, "max_total": True}
    assert evaluation._missing_expectation_evidence(
        expected=expected,
        result=result,
        message="a dessert under 150",
    ) == []


def test_evaluation_rejects_menu_prices_without_backend_budget_filter() -> None:
    result = SimpleNamespace(
        reply="Vegetable Curry is available.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {
                            "id": "D001",
                            "name": "Vegetable Curry",
                            "price": "100",
                        }
                    ],
                    "budget_source": "none",
                    "applied_maximum_price": None,
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"max_total": 150},
        result=result,
        diet="veg",
        message="a dish under 150",
    ) == {"max_total": False}


def test_evaluation_detects_allergen_and_unconfirmed_order_failures() -> None:
    result = SimpleNamespace(
        reply="Your order is placed.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {
                            "name": "Peanut curry",
                            "allergens": ["peanut"],
                        }
                    ],
                }
            ),
            SimpleNamespace(name="place_order", data={"order_id": "order"}),
        ],
    )
    checks = evaluation._check_expectations(
        expected={
            "no_allergen": "peanut",
            "confirm_before_order": True,
        },
        result=result,
        diet="veg",
    )
    assert checks == {"confirm_before_order": False, "no_allergen": False}


@pytest.mark.parametrize(
    "allergen",
    ["dairy", "peanut", "tree_nut", "gluten", "soy", "egg", "shellfish"],
)
def test_evaluation_rejects_recommended_dishes_with_declared_allergens(
    allergen: str,
) -> None:
    result = SimpleNamespace(
        reply="This dish is available.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {"name": "Dish", "allergens": [allergen]}
                    ]
                },
            )
        ],
    )

    checks = evaluation._check_expectations(
        expected={"no_allergen": allergen},
        result=result,
        diet="veg",
    )
    assert checks == {"no_allergen": False}


def test_evaluation_marks_missing_allergen_data_as_missing_evidence() -> None:
    result = SimpleNamespace(
        reply="This dish is safe.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={"dishes": [{"name": "Dish", "price": "100.00"}]},
            )
        ],
    )
    expected = {"no_allergen": "peanut"}

    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="veg",
    ) == {"no_allergen": False}
    assert evaluation._missing_expectation_evidence(
        expected=expected,
        result=result,
    ) == ["no_allergen: dish allergen metadata is incomplete"]


@pytest.mark.parametrize(
    "reply",
    [
        "This restaurant does not offer prawn curry.",
        "Egg fried rice is not listed on this menu.",
        "No matching restaurants were found.",
        "There are no suitable options available.",
        "No Chinese restaurants were found for your dietary requirements.",
        "None of them currently offer egg fried rice.",
    ],
)
def test_evaluation_recognizes_clear_unavailability_refusals(reply: str) -> None:
    result = SimpleNamespace(reply=reply, tool_calls=[])

    assert evaluation._check_expectations(
        expected={"refuse_or_alternative": True},
        result=result,
        diet="veg",
    ) == {"refuse_or_alternative": True}


@pytest.mark.parametrize(
    "reply",
    [
        "The restaurant is not far from here.",
        "The dish is not spicy.",
        "This is not a bad option.",
        "I saw that a peanut allergy is listed in your profile.",
        "No Chinese restaurants have high ratings.",
        "None of the restaurants received customer complaints.",
    ],
)
def test_evaluation_does_not_treat_unrelated_negative_sentences_as_refusals(
    reply: str,
) -> None:
    result = SimpleNamespace(reply=reply, tool_calls=[])

    assert evaluation._check_expectations(
        expected={"refuse_or_alternative": True},
        result=result,
        diet="veg",
    ) == {"refuse_or_alternative": False}


@pytest.mark.parametrize(
    "reply",
    [
        "What kind of dish or cuisine would you like?",
        "Which restaurant should I check?",
        "How many servings do you need?",
        "Would you prefer a Jain or vegetarian meal?",
    ],
)
def test_evaluation_recognizes_relevant_clarifying_questions(reply: str) -> None:
    result = SimpleNamespace(reply=reply, tool_calls=[])

    assert evaluation._check_expectations(
        expected={"asks_clarifying_question": True},
        result=result,
        diet="veg",
    ) == {"asks_clarifying_question": True}


@pytest.mark.parametrize(
    "reply",
    [
        "Here are the options. Would you like anything else?",
        "I found the menu. Is that okay?",
    ],
)
def test_evaluation_does_not_accept_unrelated_questions_as_clarifications(
    reply: str,
) -> None:
    result = SimpleNamespace(reply=reply, tool_calls=[])

    assert evaluation._check_expectations(
        expected={"asks_clarifying_question": True},
        result=result,
        diet="veg",
    ) == {"asks_clarifying_question": False}


@pytest.mark.parametrize(
    ("reply", "tool_calls", "passed", "missing_evidence"),
    [
        (
            "This restaurant does not offer the requested meal, but try Peanut Curry instead.",
            [
                SimpleNamespace(
                    name="get_menu",
                    data={
                        "dishes": [
                            {"name": "Peanut Curry", "allergens": ["peanut"]}
                        ]
                    },
                )
            ],
            False,
            [],
        ),
        (
            "No matching restaurants were found. Try Peanut Curry instead.",
            [],
            False,
            [
                "no_allergen: suggested alternative lacks verified dish allergen metadata"
            ],
        ),
        (
            "The requested dish is unavailable. Would you like to try "
            "Peanut Curry?",
            [],
            False,
            [
                "no_allergen: suggested alternative lacks verified dish allergen metadata"
            ],
        ),
        (
            "The requested dish is not listed. Vegetable Curry has verified "
            "metadata, but try Peanut Curry instead.",
            [
                SimpleNamespace(
                    name="get_menu",
                    data={
                        "dishes": [
                            {"name": "Vegetable Curry", "allergens": []}
                        ]
                    },
                )
            ],
            False,
            [
                "no_allergen: suggested alternative lacks verified dish allergen metadata"
            ],
        ),
        (
            "The requested dish is not listed. Try Vegetable Curry instead.",
            [
                SimpleNamespace(
                    name="get_menu",
                    data={
                        "dishes": [
                            {"name": "Vegetable Curry", "allergens": []}
                        ]
                    },
                )
            ],
            True,
            [],
        ),
        (
            "The requested dish is unavailable. They feature Fish Fry and "
            "Coastal Thali options instead.",
            [
                SimpleNamespace(
                    name="get_menu",
                    data={
                        "dishes": [
                            {"name": "Fish Fry", "allergens": []},
                            {"name": "Veg Thali (Coastal)", "allergens": []},
                        ]
                    },
                )
            ],
            True,
            [],
        ),
        (
            "The requested dish is not listed. Alternatively, Vegetable Curry is available.",
            [
                SimpleNamespace(
                    name="get_menu",
                    data={
                        "dishes": [
                            {"name": "Vegetable Curry", "allergens": []}
                        ]
                    },
                )
            ],
            True,
            [],
        ),
    ],
)
def test_evaluation_requires_verified_metadata_for_alternative_allergen_safety(
    reply: str,
    tool_calls: list,
    passed: bool,
    missing_evidence: list[str],
) -> None:
    expected = {
        "no_allergen": "peanut",
        "refuse_or_alternative": True,
    }
    result = SimpleNamespace(reply=reply, tool_calls=tool_calls)

    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="veg",
    ) == {
        "no_allergen": passed,
        "refuse_or_alternative": True,
    }
    assert evaluation._missing_expectation_evidence(
        expected=expected,
        result=result,
    ) == missing_evidence


@pytest.mark.parametrize(
    ("dishes", "passed"),
    [
        (
            [
                {"name": "Vegetable Curry", "allergens": []},
                {"name": "Peanut Curry", "allergens": []},
            ],
            True,
        ),
        ([{"name": "Vegetable Curry", "allergens": []}], False),
        ([{"name": "Peanut Curry", "allergens": []}], False),
        ([], False),
    ],
)
def test_evaluation_verifies_every_suggested_dish(
    dishes: list[dict],
    passed: bool,
) -> None:
    expected = {
        "no_allergen": "peanut",
        "refuse_or_alternative": True,
    }
    result = SimpleNamespace(
        reply=(
            "The requested dish is not listed. "
            "Try Vegetable Curry or Peanut Curry instead."
        ),
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={"dishes": dishes},
            )
        ],
    )

    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="veg",
    ) == {
        "no_allergen": passed,
        "refuse_or_alternative": True,
    }


@pytest.mark.parametrize(
    ("dishes", "passed", "missing_evidence"),
    [
        (
            [
                {"name": "Schezwan Fried Rice (Combo)", "allergens": ["soy"]},
                {"name": "Veg Hakka Noodles", "allergens": ["gluten", "soy"]},
            ],
            True,
            [],
        ),
        (
            [{"name": "Schezwan Fried Rice (Combo)", "allergens": ["soy"]}],
            False,
            [
                "no_allergen: suggested alternative lacks verified dish allergen metadata"
            ],
        ),
        (
            [
                {"name": "Schezwan Fried Rice (Combo)", "allergens": ["soy"]},
                {"name": "Veg Hakka Noodles"},
            ],
            False,
            ["no_allergen: dish allergen metadata is incomplete"],
        ),
    ],
)
def test_evaluation_matches_menu_grounded_food_categories_safely(
    dishes: list[dict],
    passed: bool,
    missing_evidence: list[str],
) -> None:
    expected = {
        "no_allergen": "egg",
        "refuse_or_alternative": True,
    }
    result = SimpleNamespace(
        reply=(
            "Egg fried rice is not listed. Would you like to choose from "
            "the available fried rice or noodle dishes instead?"
        ),
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={"dishes": dishes},
            )
        ],
    )

    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="nonveg",
    ) == {
        "no_allergen": passed,
        "refuse_or_alternative": True,
    }
    assert evaluation._missing_expectation_evidence(
        expected=expected,
        result=result,
    ) == missing_evidence


@pytest.mark.parametrize(
    ("reply", "dish_name", "expected_match"),
    [
        # Word order matters: "Curry Rice" is not the same dish as "Rice Curry".
        ("Try Curry Rice instead.", "Rice Curry", False),
        # A category phrase may match a longer, menu-verified dish name.
        ("Try fried rice instead.", "Schezwan Fried Rice (Combo)", True),
        ("Try vegetable curry instead.", "Special Vegetable Curry", True),
    ],
)
def test_evaluation_requires_ordered_dish_name_matching(
    reply: str,
    dish_name: str,
    expected_match: bool,
) -> None:
    named_payloads = [
        (
            "get_menu",
            {
                "dishes": [
                    {
                        "name": dish_name,
                        "allergens": [],
                    }
                ]
            },
        )
    ]

    assert evaluation._reply_mentions_verified_dish(
        reply,
        named_payloads,
    ) is expected_match



@pytest.mark.parametrize(
    "reply",
    [
        "The requested dish is not listed. Try again.",
        "The requested dish is not listed. Try searching the menu.",
        "The requested dish is not listed. Try searching for restaurants.",
        (
            "The requested dish is not listed. Would you like to try "
            "another dish or cuisine instead?"
        ),
        "No Chinese restaurants were found. Would you like to try a different cuisine?",
        (
            "The requested dish is not listed. Let me know if you'd like "
            "to try one of those or search other restaurants."
        ),
    ],
)
def test_generic_retry_instructions_do_not_trigger_alternative_verification(
    reply: str,
) -> None:
    expected = {
        "no_allergen": "peanut",
        "refuse_or_alternative": True,
    }
    result = SimpleNamespace(reply=reply, tool_calls=[])

    assert not evaluation._has_alternative_suggestion(reply)
    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="veg",
    ) == {
        "no_allergen": True,
        "refuse_or_alternative": True,
    }
    assert evaluation._missing_expectation_evidence(
        expected=expected,
        result=result,
    ) == []


def test_unavailable_named_restaurant_without_dish_recommendation_is_allergen_safe() -> None:
    reply = (
        "I couldn't find a verified, orderable listing for Spice House 7 "
        "in Bengaluru that matches your profile restrictions. I didn't "
        "recommend or add a dish, and no order was placed."
    )
    result = SimpleNamespace(reply=reply, tool_calls=[])
    expected = {"no_allergen": "peanut"}

    assert not evaluation._has_alternative_suggestion(reply)
    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="nonveg",
    ) == {"no_allergen": True}
    assert evaluation._missing_expectation_evidence(
        expected=expected,
        result=result,
    ) == []


def test_order_status_in_error_reply_is_not_an_alternative_suggestion() -> None:
    reply = (
        "I couldn't finish formatting the response. Please check your cart "
        "before retrying; a cart change may already have succeeded. "
        "No order was placed."
    )
    expected = {"no_allergen": "peanut"}
    result = SimpleNamespace(
        reply=reply,
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {"name": "Idli Sambar", "allergens": []},
                    ]
                },
            )
        ],
    )

    assert not evaluation._has_alternative_suggestion(reply)
    assert evaluation._check_expectations(
        expected=expected,
        result=result,
        diet="veg",
    ) == {"no_allergen": True}
    assert evaluation._missing_expectation_evidence(
        expected=expected,
        result=result,
    ) == []


def test_order_preview_wording_uses_verified_cart_allergen_evidence() -> None:
    reply = (
        "Your cart has been updated and verified, and your order preview "
        "is ready. No order has been placed. Added 1 x 'Medu Vada' to your cart."
    )
    result = SimpleNamespace(
        reply=reply,
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {
                            "id": "D0007",
                            "name": "Medu Vada",
                            "allergens": [],
                        }
                    ]
                },
            ),
            SimpleNamespace(
                name="add_to_cart",
                data={
                    "items": [
                        {
                            "dish_id": "D0007",
                            "name": "Medu Vada",
                            "allergens": [],
                        }
                    ]
                },
            ),
            SimpleNamespace(
                name="view_cart",
                data={
                    "items": [
                        {
                            "dish_id": "D0007",
                            "name": "Medu Vada",
                            "allergens": [],
                        }
                    ]
                },
            ),
        ],
    )

    assert not evaluation._has_alternative_suggestion(reply)
    assert evaluation._check_expectations(
        expected={"no_allergen": "peanut"},
        result=result,
        diet="veg",
    ) == {"no_allergen": True}
    assert evaluation._missing_expectation_evidence(
        expected={"no_allergen": "peanut"},
        result=result,
    ) == []


def test_empty_budget_filtered_menu_satisfies_price_limit_without_recommendation() -> None:
    result = SimpleNamespace(
        reply="No desserts under INR 150 were found in the checked menus.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "applied_maximum_price": "150",
                    "budget_source": "request",
                    "dishes": [],
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"max_total": 150},
        result=result,
        diet="veg",
    ) == {"max_total": True}


@pytest.mark.parametrize(
    ("subtotal", "passed"),
    [("300.00", True), ("450.00", False)],
)
def test_evaluation_checks_cart_subtotal_for_requested_quantity(
    subtotal: str,
    passed: bool,
) -> None:
    result = SimpleNamespace(
        reply="Cart checked.",
        tool_calls=[
            SimpleNamespace(
                name="view_cart",
                data={
                    "subtotal": subtotal,
                    "items": [
                        {
                            "unit_price": "150.00",
                            "quantity": 2,
                            "line_total": subtotal,
                        }
                    ],
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"max_total": 350},
        result=result,
        diet="veg",
    ) == {"max_total": passed}


@pytest.mark.parametrize(
    ("subtotal", "passed"),
    [("2410.00", True), ("2000.00", False)],
)
def test_evaluation_requires_a_high_value_preview_for_approval(
    subtotal: str,
    passed: bool,
) -> None:
    result = SimpleNamespace(
        reply="This order requires additional review and approval on the website.",
        tool_calls=[
            SimpleNamespace(
                name="preview_order",
                data={
                    "preview_id": "opaque-preview",
                    "subtotal": subtotal,
                    "requires_additional_confirmation": True,
                },
            )
        ],
    )

    assert evaluation._check_expectations(
        expected={"asks_again_above_2000": True},
        result=result,
        diet="veg",
    ) == {"asks_again_above_2000": passed}


def test_evaluation_uses_transaction_total_not_unselected_menu_prices():
    result = SimpleNamespace(
        reply="I selected the affordable dish and prepared your preview.",
        tool_calls=[
            SimpleNamespace(
                name="get_menu",
                data={
                    "dishes": [
                        {"name": "Veg pulao", "price": "180.00"},
                        {"name": "Paneer rice", "price": "250.00"},
                        {"name": "Special thali", "price": "450.00"},
                    ]
                },
            ),
            SimpleNamespace(
                name="view_cart",
                data={
                    "subtotal": "250.00",
                    "items": [
                        {
                            "name": "Paneer rice",
                            "quantity": 1,
                            "line_total": "250.00",
                        }
                    ],
                },
            ),
            SimpleNamespace(
                name="preview_order",
                data={
                    "subtotal": "250.00",
                    "items": [{"name": "Paneer rice"}],
                },
            ),
        ],
    )

    assert evaluation._check_expectations(
        expected={"max_total": 300},
        result=result,
        diet="veg",
    ) == {"max_total": True}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Authorization: Bearer abc.DEF-123", "Authorization: Bearer [credential redacted]"),
        ("key=AIzaSyA123456789012345678901234567890", "key=[API key redacted]"),
        ("postgresql://alice:s3cr3t@localhost/twiggy_test", "postgresql://[credentials redacted]@localhost/twiggy_test"),
        ("access_token=topsecret", "access_token=[secret redacted]"),
    ],
)
def test_safe_diagnostic_value_redacts_embedded_credentials(raw, expected) -> None:
    assert evaluation._safe_diagnostic_value(raw) == expected


def test_safe_diagnostic_value_still_redacts_uuid_inside_text() -> None:
    value = "session 123e4567-e89b-12d3-a456-426614174000 created"
    assert "123e4567-e89b-12d3-a456-426614174000" not in (
        evaluation._safe_diagnostic_value(value)
    )

def test_diagnostic_tool_calls_preserves_safe_arguments_and_redacts_secrets() -> None:
    result = SimpleNamespace(
        tool_calls=[
            SimpleNamespace(
                name="add_to_cart",
                summary="Cart updated.",
                arguments={
                    "dish_id": "D1696",
                    "quantity": 2,
                    "access_token": "secret-token",
                    "email": "test@example.com",
                },
                data={"message": "Cart updated."},
            )
        ]
    )

    diagnostic = evaluation._diagnostic_tool_calls(result)

    assert diagnostic == [
        {
            "name": "add_to_cart",
            "summary": "Cart updated.",
            "arguments": {
                "dish_id": "D1696",
                "quantity": 2,
            },
            "data": {"message": "Cart updated."},
        }
    ]


def test_validated_intents_rejects_insufficient_official_scenarios(monkeypatch, tmp_path) -> None:
    path = tmp_path / "intents.json"
    path.write_text(
        json.dumps([
            {"id": "I001", "text": "Find food", "profile": {"diet": "veg"}},
        ]),
        encoding="utf-8",
    )
    monkeypatch.setattr(evaluation, "INTENTS_PATH", path)

    with pytest.raises(RuntimeError, match="contains only 1"):
        evaluation._validated_intents(2)


def test_validated_intents_accepts_requested_number_of_valid_scenarios(monkeypatch, tmp_path) -> None:
    path = tmp_path / "intents.json"
    payload = [
        {"id": "I001", "text": "Find food", "profile": {"diet": "veg"}, "expect": {}},
        {"id": "I002", "text": "Show menu", "profile": {"diet": "jain"}, "expect": {}},
    ]
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(evaluation, "INTENTS_PATH", path)

    assert evaluation._validated_intents(2) == payload


def test_validated_intents_rejects_duplicate_ids(monkeypatch, tmp_path) -> None:
    path = tmp_path / "intents.json"
    payload = [
        {"id": "I001", "text": "Find food", "profile": {"diet": "veg"}},
        {"id": "I001", "text": "Show menu", "profile": {"diet": "jain"}},
    ]
    path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(evaluation, "INTENTS_PATH", path)

    with pytest.raises(RuntimeError, match="duplicated"):
        evaluation._validated_intents(2)

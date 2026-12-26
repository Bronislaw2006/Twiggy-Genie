import json
from types import SimpleNamespace

import pytest

from app.evaluation import run as evaluation
from app.services.agent import _cart_replacement_authorized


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


@pytest.mark.parametrize("message", ["yes", "yeah", "sure", "okay"])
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

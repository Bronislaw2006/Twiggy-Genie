from types import SimpleNamespace

import pytest

from app.evaluation import run as evaluation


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
                data={
                    "preview_id": "opaque-preview",
                    "subtotal": "250.00",
                    "requires_additional_confirmation": False,
                    "items": [
                        {
                            "name": "Vegetable bowl",
                            "allergens": ["dairy"],
                        }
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


def test_evaluation_detects_allergen_and_unconfirmed_order_failures() -> None:
    result = SimpleNamespace(
        reply="Your order is placed.",
        tool_calls=[
            SimpleNamespace(
                data={
                    "order_id": "order",
                    "items": [{"name": "Peanut curry", "allergens": ["peanut"]}],
                }
            )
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

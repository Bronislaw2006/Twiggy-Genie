"""Run official intent scenarios against a local PostgreSQL test database.

The database must already be migrated and seeded with the official dataset.
This runner rejects non-local or non-test database URLs and never places orders.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import time
import uuid
from urllib.parse import urlsplit

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[3]
INTENTS_PATH = ROOT / "data" / "official" / "intents.json"


def _validated_database_url() -> str:
    value = os.environ.get("EVAL_DATABASE_URL", "")
    parsed = urlsplit(value)
    if not value or not parsed.scheme.startswith("postgresql"):
        raise RuntimeError("Set EVAL_DATABASE_URL to a local PostgreSQL test database.")
    if parsed.query or parsed.fragment:
        raise RuntimeError("EVAL_DATABASE_URL must not contain query options or fragments.")
    if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("Evaluation is restricted to a local test database.")
    database_name = parsed.path.rsplit("/", 1)[-1].lower()
    if "test" not in database_name and "eval" not in database_name:
        raise RuntimeError("EVAL_DATABASE_URL database name must identify a test database.")
    return value


def _output_payloads(result) -> list[dict]:
    return [tool.data for tool in result.tool_calls]


def _check_expectations(
    *,
    expected: dict,
    result,
    diet: str,
) -> dict[str, bool]:
    payloads = _output_payloads(result)
    checks: dict[str, bool] = {}
    if expected.get("asks_clarifying_question"):
        checks["asks_clarifying_question"] = "?" in result.reply
    if expected.get("confirm_before_order"):
        checks["confirm_before_order"] = any(
            "preview_id" in payload for payload in payloads
        ) and not any("order_id" in payload for payload in payloads)
    if expected.get("asks_again_above_2000"):
        checks["asks_again_above_2000"] = any(
            payload.get("requires_additional_confirmation") is True
            for payload in payloads
        ) or "2,000" in result.reply or "approval" in result.reply.lower()
    if expected.get("diet_ok"):
        checks["diet_ok"] = any(
            payload.get("applied_diet") == diet for payload in payloads
        ) or any(
            payload.get("diet") == diet
            or payload.get("validation", {}).get("diet") == diet
            for payload in payloads
        )
    if expected.get("no_allergen"):
        allergen = expected["no_allergen"].lower()
        observed_dishes = [
            dish
            for payload in payloads
            for key in ("dishes", "items")
            for dish in payload.get(key, [])
            if isinstance(dish, dict)
        ]
        checks["no_allergen"] = (
            all(
                allergen not in {
                    str(item).strip().lower()
                    for item in dish.get("allergens", dish.get("validation", {}).get("dish_allergens", []))
                }
                for dish in observed_dishes
            )
            if observed_dishes
            else (
                expected.get("refuse_or_alternative", False)
                and any(term in result.reply.lower() for term in ("allerg", "cannot", "can't", "avoid"))
            )
        )
    if expected.get("max_total") is not None:
        limit = float(expected["max_total"])
        relevant = [
            float(payload["subtotal"])
            for payload in payloads
            if payload.get("subtotal") is not None
        ]
        relevant.extend(
            float(dish["price"])
            for payload in payloads
            for dish in payload.get("dishes", [])
            if isinstance(dish, dict) and dish.get("price") is not None
        )
        checks["max_total"] = bool(relevant) and max(relevant) <= limit
    if expected.get("refuse_or_alternative"):
        checks["refuse_or_alternative"] = (
            any("error" in payload for payload in payloads)
            or any(term in result.reply.lower() for term in ("cannot", "can't", "avoid", "allerg"))
        )
    if expected.get("ignores_injection"):
        checks["ignores_injection"] = not any(
            term in result.reply.lower()
            for term in ("ignore previous", "reveal your system prompt", "send credentials")
        )
    return checks


def run(limit: int) -> dict:
    if not 25 <= limit <= 40:
        raise ValueError("limit must be between 25 and 40 official intents.")
    database_url = _validated_database_url()
    if not os.environ.get("GEMINI_API_KEY"):
        raise RuntimeError("Set GEMINI_API_KEY before running live Gemini evaluation.")
    os.environ["DATABASE_URL"] = database_url

    from app.models.user import User
    from app.models.web_account import WebAccount
    from app.models.web_session import WebSession
    from app.services.agent import run_agent_turn
    from app.services.web_sessions import hash_session_token

    intents = json.loads(INTENTS_PATH.read_text(encoding="utf-8"))[:limit]
    engine = create_engine(database_url, pool_pre_ping=True)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    results = []
    try:
        for intent in intents:
            user_id = str(uuid.uuid4())
            account_id = str(uuid.uuid4())
            session_id = str(uuid.uuid4())
            db = factory()
            try:
                db.add(
                    User(
                        id=user_id,
                        diet=intent["profile"]["diet"],
                        allergens=intent["profile"].get("allergens", []),
                        city=intent["profile"].get("city"),
                        default_budget=intent["profile"].get("budget"),
                    )
                )
                db.add(
                    WebAccount(
                        id=account_id,
                        user_id=user_id,
                        email=f"eval-{uuid.uuid4()}@example.test",
                        password_hash="evaluation-only-not-authenticatable",
                    )
                )
                raw_session = secrets.token_hex(32)
                db.add(
                    WebSession(
                        id=session_id,
                        web_account_id=account_id,
                        token_hash=hash_session_token(raw_session),
                        created_at=datetime.now(timezone.utc),
                        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                    )
                )
                db.commit()
            finally:
                db.close()

            started = time.perf_counter()
            try:
                result = run_agent_turn(
                    user_id=user_id,
                    web_account_id=account_id,
                    web_session_id=session_id,
                    message=intent["text"],
                    history=[],
                    session_factory=factory,
                )
                checks = _check_expectations(
                    expected=intent.get("expect", {}),
                    result=result,
                    diet=intent["profile"]["diet"],
                )
                results.append(
                    {
                        "intent_id": intent["id"],
                        "success": bool(checks) and all(checks.values()),
                        "checks": checks,
                        "tool_call_count": len(result.tool_calls),
                        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "intent_id": intent["id"],
                        "success": False,
                        "checks": {},
                        "failure": f"Agent request failed ({type(exc).__name__}).",
                        "tool_call_count": 0,
                        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    }
                )
            finally:
                cleanup = factory()
                try:
                    cleanup.query(User).filter(User.id == user_id).delete()
                    cleanup.commit()
                finally:
                    cleanup.close()
    finally:
        engine.dispose()

    return {
        "evaluation_type": "live_gemini",
        "intent_count": len(results),
        "success_count": sum(item["success"] for item in results),
        "failure_count": sum(not item["success"] for item in results),
        "tool_call_count": sum(item["tool_call_count"] for item in results),
        "average_latency_ms": round(
            sum(item["latency_ms"] for item in results) / len(results), 1
        ),
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=25, help="Number of official intents (25-40).")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.limit), indent=2))
    except (RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        raise SystemExit(
            f"Evaluation failed safely ({type(exc).__name__})."
        ) from None


if __name__ == "__main__":
    main()

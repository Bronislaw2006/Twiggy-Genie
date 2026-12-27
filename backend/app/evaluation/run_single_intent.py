
"""Run one official intent against the local evaluation database."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from getpass import getpass

from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker


def _classify_evaluation_error(exc: Exception) -> dict[str, str]:
    """Return a safe, user-facing classification of an evaluation error."""

    from app.evaluation.run import (
        _is_gemini_quota_error,
        _is_gemini_unavailable_error,
    )

    if _is_gemini_quota_error(exc):
        return {
            "status": "quota_exhausted",
            "message": (
                "Gemini daily free-tier quota exhausted. "
                "Wait until the quota resets before retrying."
            ),
        }

    if _is_gemini_unavailable_error(exc):
        return {
            "status": "service_unavailable",
            "message": "Gemini is temporarily unavailable.",
        }

    return {
        "status": "evaluation_error",
        "message": "The intent evaluation could not be completed.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run one official intent against the local evaluation database."
    )
    parser.add_argument(
        "--intent-id",
        type=int,
        required=True,
        choices=range(1, 41),
        help="Official intent ID (1–40).",
    )
    args = parser.parse_args()

    password = getpass("Local PostgreSQL password: ")

    database_url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=password,
        host="localhost",
        port=5432,
        database="twiggy_genie_eval",
    ).render_as_string(hide_password=False)

    # Configure the local evaluation environment before importing settings.
    os.environ["DATABASE_URL"] = database_url
    os.environ["EVAL_DATABASE_URL"] = database_url
    os.environ["GEMINI_MIN_REQUEST_INTERVAL_SECONDS"] = "5"

    from app.core.config import settings

    if not settings.GEMINI_API_KEY:
        raise SystemExit("Gemini API key is missing.")

    from app.evaluation.run import (
        INTENTS_PATH,
        _check_expectations,
        _diagnostic_tool_calls,
        _missing_expectation_evidence,
        _safe_diagnostic_value,
    )
    from app.models.user import User
    from app.models.web_account import WebAccount
    from app.models.web_session import WebSession
    from app.services.agent import run_agent_turn
    from app.services.web_sessions import hash_session_token

    # Load exactly the requested official scenario.
    intents = json.loads(INTENTS_PATH.read_text(encoding="utf-8"))
    matches = [
        item for item in intents
        if item["id"] == args.intent_id
    ]

    if len(matches) != 1:
        raise RuntimeError(
            f"Could not identify exactly one Intent {args.intent_id}."
        )

    intent = matches[0]

    user_id = str(uuid.uuid4())
    account_id = str(uuid.uuid4())
    session_id = str(uuid.uuid4())

    engine = create_engine(database_url, pool_pre_ping=True)
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )

    try:
        # Create a disposable evaluation identity.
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
                    email=f"single-eval-{uuid.uuid4()}@example.test",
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
                    expires_at=datetime.now(timezone.utc)
                    + timedelta(hours=1),
                )
            )

            db.commit()
        finally:
            db.close()

        print(f"\nRunning official Intent {intent['id']}...")
        print("Message:", intent["text"])
        print("Profile:", intent["profile"])
        print("\nWaiting for Gemini...\n")

        try:
            result = run_agent_turn(
                user_id=user_id,
                web_account_id=account_id,
                web_session_id=session_id,
                message=intent["text"],
                history=[],
                session_factory=factory,
            )

        except Exception as exc:
            error_info = _classify_evaluation_error(exc)

            report = {
                "intent_id": intent["id"],
                "success": False,
                **error_info,
                "tool_call_count": 0,
            }

            print(json.dumps(report, indent=2))
            return

        checks = _check_expectations(
            expected=intent.get("expect", {}),
            result=result,
            diet=intent["profile"]["diet"],
            message=intent["text"],
        )

        missing = _missing_expectation_evidence(
            expected=intent.get("expect", {}),
            result=result,
            message=intent["text"],
        )

        report = {
            "intent_id": intent["id"],
            "message": intent["text"],
            "success": bool(checks) and all(checks.values()),
            "checks": checks,
            "failed_checks": [
                name for name, passed in checks.items() if not passed
            ],
            "missing_evidence": missing,
            "reply": _safe_diagnostic_value(result.reply),
            "tool_calls": _diagnostic_tool_calls(result),
            "tool_call_count": len(result.tool_calls),
        }

        print(json.dumps(report, indent=2, ensure_ascii=False))

    finally:
        # Delete the temporary user; database foreign-key cascades
        # remove its associated account and session.
        try:
            cleanup = factory()
            try:
                cleanup.query(User).filter(User.id == user_id).delete()
                cleanup.commit()
            finally:
                cleanup.close()
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()

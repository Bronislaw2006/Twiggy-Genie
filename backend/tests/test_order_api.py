from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.api.agent import _linked_identity, router as agent_router
from app.api.auth import get_current_web_account, require_browser_csrf
from app.api.orders import router
from app.models.web_account import WebAccount
from app.models.web_session import WebSession
from app.schemas.agent import AgentChatRequest
from app.schemas.orders import PlaceOrderResponse


def test_order_approval_routes_require_browser_auth_and_csrf_for_mutations() -> None:
    routes = {route.path: route for route in router.routes}
    read_route = routes["/api/orders/approvals/{approval_id}"]
    review_route = routes["/api/orders/approvals/{approval_id}/review"]
    approve_route = routes["/api/orders/approvals/{approval_id}/approve"]

    assert read_route.methods == {"GET"}
    assert any(
        dependency.call is get_current_web_account
        for dependency in read_route.dependant.dependencies
    )
    for route in (review_route, approve_route):
        assert route.methods == {"POST"}
        assert any(
            dependency.call is require_browser_csrf
            for dependency in route.dependant.dependencies
        )


def test_agent_identity_is_taken_only_from_the_linked_web_account() -> None:
    account = WebAccount(
        id="11111111-1111-4111-8111-111111111111",
        user_id="22222222-2222-4222-8222-222222222222",
        email="user@example.test",
        password_hash="not-a-real-hash",
    )
    web_session = WebSession(
        id="33333333-3333-4333-8333-333333333333",
        web_account_id=account.id,
        token_hash="a" * 64,
    )
    assert _linked_identity((web_session, account)) == (
        account.user_id,
        account.id,
        web_session.id,
    )
    with pytest.raises(HTTPException) as error:
        _linked_identity(
            (web_session, WebAccount(id=account.id, user_id=None, email=account.email, password_hash="x"))
        )
    assert error.value.status_code == 403

    with pytest.raises(ValueError):
        AgentChatRequest.model_validate(
            {"message": "hello", "user_id": "22222222-2222-4222-8222-222222222222"}
        )


def test_agent_chat_and_confirmation_routes_require_session_csrf() -> None:
    routes = {route.path: route for route in agent_router.routes}
    for path in ("/api/agent/chat", "/api/agent/confirm"):
        route = routes[path]
        assert route.methods == {"POST"}
        assert any(
            dependency.call is require_browser_csrf
            for dependency in route.dependant.dependencies
        )


def _client_with_agent_identity(identity, db=None) -> TestClient:
    app = FastAPI()
    app.include_router(agent_router)
    app.dependency_overrides[require_browser_csrf] = lambda: identity
    if db is not None:
        app.dependency_overrides[agent_api.get_db] = lambda: db
    return TestClient(app)


def test_agent_chat_uses_linked_identity_and_rejects_caller_user_id(monkeypatch) -> None:
    account = WebAccount(
        id="11111111-1111-4111-8111-111111111111",
        user_id="22222222-2222-4222-8222-222222222222",
        email="user@example.test",
        password_hash="not-a-real-hash",
    )
    web_session = WebSession(
        id="33333333-3333-4333-8333-333333333333",
        web_account_id=account.id,
        token_hash="a" * 64,
    )
    run_turn = Mock(
        return_value={"reply": "Here are verified options.", "tool_calls": []}
    )
    monkeypatch.setattr(agent_api.agent_service, "run_agent_turn", run_turn)
    client = _client_with_agent_identity((web_session, account))

    response = client.post("/api/agent/chat", json={"message": "Find dinner"})
    assert response.status_code == 200
    assert run_turn.call_args.kwargs["user_id"] == account.user_id
    assert run_turn.call_args.kwargs["web_account_id"] == account.id
    assert run_turn.call_args.kwargs["web_session_id"] == web_session.id

    rejected = client.post(
        "/api/agent/chat",
        json={"message": "Find dinner", "user_id": "44444444-4444-4444-8444-444444444444"},
    )
    assert rejected.status_code == 422
    assert run_turn.call_count == 1


def test_unlinked_website_identity_cannot_use_agent(monkeypatch) -> None:
    account = WebAccount(
        id="11111111-1111-4111-8111-111111111111",
        user_id=None,
        email="user@example.test",
        password_hash="not-a-real-hash",
    )
    web_session = WebSession(
        id="33333333-3333-4333-8333-333333333333",
        web_account_id=account.id,
        token_hash="a" * 64,
    )
    run_turn = Mock()
    monkeypatch.setattr(agent_api.agent_service, "run_agent_turn", run_turn)

    response = _client_with_agent_identity((web_session, account)).post(
        "/api/agent/chat", json={"message": "Find dinner"}
    )
    assert response.status_code == 403
    run_turn.assert_not_called()


def test_confirmation_is_bound_to_session_and_uses_same_transaction(monkeypatch) -> None:
    account = WebAccount(
        id="11111111-1111-4111-8111-111111111111",
        user_id="22222222-2222-4222-8222-222222222222",
        email="user@example.test",
        password_hash="not-a-real-hash",
    )
    web_session = WebSession(
        id="33333333-3333-4333-8333-333333333333",
        web_account_id=account.id,
        token_hash="a" * 64,
    )
    preview = SimpleNamespace(
        id="44444444-4444-4444-8444-444444444444",
        web_session_id=web_session.id,
        web_account_id=account.id,
        user_id=account.user_id,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        confirmation_id="55555555-5555-4555-8555-555555555555",
    )
    db = Mock()
    db.execute.side_effect = [
        Mock(scalar_one_or_none=Mock(return_value=account.user_id)),
        Mock(scalar_one_or_none=Mock(return_value=preview)),
        Mock(scalar_one_or_none=Mock(return_value="a" * 64)),
    ]
    placed = PlaceOrderResponse(
        status="placed",
        order_id="66666666-6666-4666-8666-666666666666",
        approval_url=None,
        restaurant={"id": "R001", "name": "Restaurant", "city": "Pune", "cuisine": "Indian"},
        items=[],
        subtotal=Decimal("100.00"),
        message="Order placed.",
    )
    placement = Mock(return_value=placed)
    monkeypatch.setattr(agent_api, "place_order_from_website_confirmation", placement)

    response = _client_with_agent_identity((web_session, account), db).post(
        "/api/agent/confirm",
        json={"preview_id": preview.id},
    )
    assert response.status_code == 200
    assert placement.call_args.kwargs == {
        "user_id": account.user_id,
        "confirmation_hash": "a" * 64,
        "db": db,
    }
    db.delete.assert_called_once_with(preview)
    db.commit.assert_called_once()


def test_confirmation_rejects_missing_session_bound_preview(monkeypatch) -> None:
    account = WebAccount(
        id="11111111-1111-4111-8111-111111111111",
        user_id="22222222-2222-4222-8222-222222222222",
        email="user@example.test",
        password_hash="not-a-real-hash",
    )
    web_session = WebSession(
        id="33333333-3333-4333-8333-333333333333",
        web_account_id=account.id,
        token_hash="a" * 64,
    )
    db = Mock()
    db.execute.side_effect = [
        Mock(scalar_one_or_none=Mock(return_value=account.user_id)),
        Mock(scalar_one_or_none=Mock(return_value=None)),
    ]
    placement = Mock()
    monkeypatch.setattr(agent_api, "place_order_from_website_confirmation", placement)

    response = _client_with_agent_identity((web_session, account), db).post(
        "/api/agent/confirm",
        json={"preview_id": "44444444-4444-4444-8444-444444444444"},
    )
    assert response.status_code == 404
    placement.assert_not_called()
    db.rollback.assert_called_once()

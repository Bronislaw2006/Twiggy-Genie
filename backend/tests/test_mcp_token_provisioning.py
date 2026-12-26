from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.models.mcp_token import MCPToken
from app.models.user import User
from app.models.web_account import WebAccount
from app.models.web_session import WebSession
from app.schemas.auth import MCPIdentityProfileRequest
from app.services.mcp_tokens import (
    MCPTokenNotFound,
    MCPTokenProfileNotAllowed,
    MCPTokenProfileRequired,
    create_website_mcp_token,
    list_website_mcp_tokens,
    revoke_website_mcp_token,
)
from app.mcp.auth import hash_bearer_token
from app.db.session import get_db

ORIGIN_HEADERS = {"Origin": "http://localhost:3000"}


class FakeDB:
    def __init__(self) -> None:
        self.added: list[object] = []
        self.committed = False
        self.rolled_back = False

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


def _profile() -> MCPIdentityProfileRequest:
    return MCPIdentityProfileRequest(
        diet="veg",
        allergens=["peanut"],
        city="Pune",
        budget=1200,
    )


def test_create_token_bootstraps_only_authenticated_account_profile_and_hashes_secret() -> None:
    db = FakeDB()
    account = WebAccount(
        id="account-1",
        user_id=None,
        email="person@example.com",
        password_hash="unused",
    )
    db.execute = MagicMock(  # type: ignore[attr-defined]
        return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=account))
    )

    created = create_website_mcp_token(
        db, web_account_id=account.id, profile=_profile()
    )

    user, token = db.added
    assert isinstance(user, User)
    assert account.user_id == user.id == token.user_id
    assert isinstance(token, MCPToken)
    assert token.token_purpose == "website"
    assert token.token_hash == hash_bearer_token(created.plaintext)
    assert created.plaintext not in token.token_hash
    assert token.expires_at - token.created_at == timedelta(days=90)
    assert db.committed
    assert db.execute.call_args.args[0].compile().params["id_1"] == account.id


def test_create_token_requires_profile_for_unlinked_account_and_rejects_profile_override() -> None:
    unlinked_db = FakeDB()
    unlinked = WebAccount(
        id="unlinked",
        user_id=None,
        email="person@example.com",
        password_hash="unused",
    )
    unlinked_db.execute = MagicMock(  # type: ignore[attr-defined]
        return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=unlinked))
    )
    with pytest.raises(MCPTokenProfileRequired):
        create_website_mcp_token(unlinked_db, web_account_id=unlinked.id, profile=None)
    assert not unlinked_db.added
    assert unlinked_db.rolled_back

    linked_db = FakeDB()
    linked = WebAccount(
        id="linked",
        user_id="user-1",
        email="person@example.com",
        password_hash="unused",
    )
    linked_db.execute = MagicMock(  # type: ignore[attr-defined]
        return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=linked))
    )
    with pytest.raises(MCPTokenProfileNotAllowed):
        create_website_mcp_token(linked_db, web_account_id=linked.id, profile=_profile())
    assert not linked_db.added
    assert linked_db.rolled_back


def test_token_list_and_revocation_are_scoped_to_owner() -> None:
    db = FakeDB()
    listed = MagicMock()
    listed.scalars.return_value = ["owned-token"]
    db.execute = MagicMock(return_value=listed)  # type: ignore[attr-defined]

    assert list_website_mcp_tokens(db, user_id="owner-1") == ["owned-token"]
    list_statement = db.execute.call_args.args[0].compile()
    assert "user_id" in str(list_statement)
    assert "owner-1" in list_statement.params.values()
    assert "token_purpose" in str(list_statement)

    db.execute.return_value = MagicMock(
        scalar_one_or_none=MagicMock(return_value=None)
    )
    with pytest.raises(MCPTokenNotFound):
        revoke_website_mcp_token(
            db,
            user_id="owner-1",
            token_id="other-users-token",
        )
    revoke_statement = db.execute.call_args.args[0].compile()
    assert "owner-1" in revoke_statement.params.values()
    assert "other-users-token" in revoke_statement.params.values()
    assert db.rolled_back


def test_owner_can_revoke_website_token() -> None:
    db = FakeDB()
    token = MCPToken(
        id="token-1",
        user_id="owner-1",
        token_hash=hash_bearer_token("b" * 64),
        token_purpose="website",
        created_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(days=90),
        revoked_at=None,
    )
    db.execute = MagicMock(  # type: ignore[attr-defined]
        return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=token))
    )

    result = revoke_website_mcp_token(
        db,
        user_id="owner-1",
        token_id=token.id,
    )

    assert result is token
    assert token.revoked_at is not None
    assert db.committed


@pytest.fixture()
def token_client(monkeypatch: pytest.MonkeyPatch):
    db = FakeDB()

    def override_db():
        yield db

    monkeypatch.setattr("app.api.auth.enforce_rate_limit", lambda *args, **kwargs: None)
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, db
    app.dependency_overrides.clear()


def test_token_routes_require_website_auth_and_csrf(token_client) -> None:
    client, db = token_client
    db.execute = MagicMock(  # type: ignore[attr-defined]
        return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    )
    unauthenticated = client.post(
        "/api/auth/mcp-tokens",
        headers={**ORIGIN_HEADERS, "X-CSRF-Token": "invalid"},
        json={"profile": _profile().model_dump()},
    )
    missing_csrf = client.post(
        "/api/auth/mcp-tokens",
        headers=ORIGIN_HEADERS,
        json={"profile": _profile().model_dump()},
    )
    assert unauthenticated.status_code == 401
    assert missing_csrf.status_code == 403


def test_token_route_returns_secret_once_with_no_store_and_uses_session_owner(
    token_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import auth
    from app.services.mcp_tokens import CreatedMCPToken

    client, _db = token_client
    account = WebAccount(
        id="website-account",
        user_id="owner-1",
        email="person@example.com",
        password_hash="unused",
    )
    session = WebSession(
        id="session-1",
        web_account_id=account.id,
        token_hash="hash",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    token = MCPToken(
        id="token-1",
        user_id="owner-1",
        token_hash=hash_bearer_token("a" * 64),
        token_purpose="website",
        created_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(days=90),
    )
    monkeypatch.setattr(
        auth,
        "create_website_mcp_token",
        lambda *_args, **_kwargs: CreatedMCPToken(token=token, plaintext="a" * 64),
    )
    app.dependency_overrides[auth.require_browser_csrf] = lambda: (session, account)

    response = client.post(
        "/api/auth/mcp-tokens",
        headers=ORIGIN_HEADERS,
        json={},
    )

    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["token"] == "a" * 64
    assert response.json()["token"] != token.token_hash


def test_revoke_route_never_uses_client_supplied_owner(
    token_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import auth

    client, _db = token_client
    account = WebAccount(
        id="website-account",
        user_id="owner-1",
        email="person@example.com",
        password_hash="unused",
    )
    session = WebSession(
        id="session-1",
        web_account_id=account.id,
        token_hash="hash",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    called: dict[str, str] = {}

    def reject_cross_owner(_db, *, user_id: str, token_id: str):
        called.update(user_id=user_id, token_id=token_id)
        raise MCPTokenNotFound()

    monkeypatch.setattr(auth, "revoke_website_mcp_token", reject_cross_owner)
    app.dependency_overrides[auth.require_browser_csrf] = lambda: (session, account)

    response = client.delete(
        "/api/auth/mcp-tokens/other-users-token",
        headers=ORIGIN_HEADERS,
    )

    assert response.status_code == 404
    assert called == {"user_id": "owner-1", "token_id": "other-users-token"}

"""Tests for POST /api/eval/token.

Database isolation strategy: FastAPI's dependency_overrides replaces get_db
with a factory that returns a FakeSession.  FakeSession records every object
passed to add() and simulates commit/rollback without touching any database.
The service under test never sees a real connection.
"""
import hashlib
from collections.abc import Generator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.db.session import get_db
from app.core.config import settings
from app.models.mcp_token import MCPToken
from app.models.user import User


# ---------------------------------------------------------------------------
# Fake session
# ---------------------------------------------------------------------------

class FakeSession:
    """Minimal SQLAlchemy Session stand-in for unit tests."""

    def __init__(self) -> None:
        self.added: list = []
        self.committed = False
        self.rolled_back = False
        self._raise_on_commit: Exception | None = None

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def commit(self) -> None:
        if self._raise_on_commit:
            raise self._raise_on_commit
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        pass

    def raise_on_commit(self, exc: Exception) -> None:
        """Configure the session to raise on the next commit()."""
        self._raise_on_commit = exc


def _make_override(fake: FakeSession):
    """Return a get_db override that always yields the given FakeSession."""
    def _override() -> Generator[FakeSession, None, None]:
        try:
            yield fake
        finally:
            fake.close()
    return _override


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def fake_db() -> FakeSession:
    return FakeSession()


@pytest.fixture()
def client(fake_db: FakeSession) -> Generator[TestClient, None, None]:
    app.dependency_overrides[get_db] = _make_override(fake_db)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


VALID_PAYLOAD = {
    "diet": "veg",
    "allergens": ["peanuts", "dairy"],
    "city": "Mumbai",
    "budget": 500,
}


# ---------------------------------------------------------------------------
# 1. Successful token generation and response shape
# ---------------------------------------------------------------------------

class TestSuccessfulTokenGeneration:
    def test_evaluation_token_route_is_disabled_in_production(
        self, client: TestClient, fake_db: FakeSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "APP_ENV", "production")
        response = client.post("/api/eval/token", json=VALID_PAYLOAD)
        assert response.status_code == 404
        assert fake_db.added == []

    def test_returns_200(self, client: TestClient) -> None:
        resp = client.post("/api/eval/token", json=VALID_PAYLOAD)
        assert resp.status_code == 200

    def test_response_contains_token_key(self, client: TestClient) -> None:
        resp = client.post("/api/eval/token", json=VALID_PAYLOAD)
        assert "token" in resp.json()

    def test_token_is_non_empty_string(self, client: TestClient) -> None:
        resp = client.post("/api/eval/token", json=VALID_PAYLOAD)
        token = resp.json()["token"]
        assert isinstance(token, str) and len(token) > 0

    def test_token_is_hex_string(self, client: TestClient) -> None:
        resp = client.post("/api/eval/token", json=VALID_PAYLOAD)
        token = resp.json()["token"]
        # secrets.token_hex produces lowercase hex characters only.
        assert all(c in "0123456789abcdef" for c in token)

    def test_token_has_expected_length(self, client: TestClient) -> None:
        # 32 bytes hex-encoded = 64 characters.
        resp = client.post("/api/eval/token", json=VALID_PAYLOAD)
        assert len(resp.json()["token"]) == 64


# ---------------------------------------------------------------------------
# 2. User record persisted with exact submitted values
# ---------------------------------------------------------------------------

class TestUserPersistence:
    def test_exactly_one_user_created(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        users = [o for o in fake_db.added if isinstance(o, User)]
        assert len(users) == 1

    def test_user_diet_matches_request(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        user = next(o for o in fake_db.added if isinstance(o, User))
        assert user.diet == "veg"

    def test_user_allergens_match_request(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        user = next(o for o in fake_db.added if isinstance(o, User))
        assert user.allergens == ["peanuts", "dairy"]

    def test_user_city_matches_request(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        user = next(o for o in fake_db.added if isinstance(o, User))
        assert user.city == "Mumbai"

    def test_user_budget_matches_request(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        user = next(o for o in fake_db.added if isinstance(o, User))
        assert user.default_budget == 500

    def test_user_has_a_uuid_id(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        user = next(o for o in fake_db.added if isinstance(o, User))
        import uuid
        # Must be a parseable UUID string.
        uuid.UUID(user.id)

    def test_transaction_committed(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        assert fake_db.committed is True


# ---------------------------------------------------------------------------
# 3. Only token hash stored, plaintext never persisted
# ---------------------------------------------------------------------------

class TestTokenHashStorage:
    def test_exactly_one_mcp_token_created(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        tokens = [o for o in fake_db.added if isinstance(o, MCPToken)]
        assert len(tokens) == 1

    def test_stored_hash_is_sha256_of_returned_token(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        resp = client.post("/api/eval/token", json=VALID_PAYLOAD)
        plaintext = resp.json()["token"]
        mcp = next(o for o in fake_db.added if isinstance(o, MCPToken))
        expected_hash = hashlib.sha256(plaintext.encode()).hexdigest()
        assert mcp.token_hash == expected_hash

    def test_plaintext_not_stored_as_token_hash(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        resp = client.post("/api/eval/token", json=VALID_PAYLOAD)
        plaintext = resp.json()["token"]
        mcp = next(o for o in fake_db.added if isinstance(o, MCPToken))
        assert mcp.token_hash != plaintext
        assert mcp.token_purpose == "evaluation"

    def test_mcp_token_links_to_created_user(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        client.post("/api/eval/token", json=VALID_PAYLOAD)
        user = next(o for o in fake_db.added if isinstance(o, User))
        mcp = next(o for o in fake_db.added if isinstance(o, MCPToken))
        assert mcp.user_id == user.id


# ---------------------------------------------------------------------------
# 4. Two requests produce different users and different tokens
# ---------------------------------------------------------------------------

class TestUniqueness:
    def test_two_requests_produce_different_tokens(self) -> None:
        db1, db2 = FakeSession(), FakeSession()
        app.dependency_overrides[get_db] = _make_override(db1)
        with TestClient(app) as c1:
            r1 = c1.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides[get_db] = _make_override(db2)
        with TestClient(app) as c2:
            r2 = c2.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides.clear()
        assert r1.json()["token"] != r2.json()["token"]

    def test_two_requests_produce_different_user_ids(self) -> None:
        db1, db2 = FakeSession(), FakeSession()
        app.dependency_overrides[get_db] = _make_override(db1)
        with TestClient(app) as c1:
            c1.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides[get_db] = _make_override(db2)
        with TestClient(app) as c2:
            c2.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides.clear()
        u1 = next(o for o in db1.added if isinstance(o, User))
        u2 = next(o for o in db2.added if isinstance(o, User))
        assert u1.id != u2.id

    def test_two_requests_produce_different_token_hashes(self) -> None:
        db1, db2 = FakeSession(), FakeSession()
        app.dependency_overrides[get_db] = _make_override(db1)
        with TestClient(app) as c1:
            c1.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides[get_db] = _make_override(db2)
        with TestClient(app) as c2:
            c2.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides.clear()
        h1 = next(o for o in db1.added if isinstance(o, MCPToken)).token_hash
        h2 = next(o for o in db2.added if isinstance(o, MCPToken)).token_hash
        assert h1 != h2


# ---------------------------------------------------------------------------
# 5. All four valid diet values accepted
# ---------------------------------------------------------------------------

class TestDietValues:
    @pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
    def test_valid_diet_accepted(self, diet: str, fake_db: FakeSession) -> None:
        app.dependency_overrides[get_db] = _make_override(fake_db)
        with TestClient(app) as c:
            resp = c.post(
                "/api/eval/token",
                json={**VALID_PAYLOAD, "diet": diet},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 6. Validation rejects bad input (HTTP 422)
# ---------------------------------------------------------------------------

class TestValidation:
    def test_invalid_diet_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token", json={**VALID_PAYLOAD, "diet": "vegan"}
        )
        assert resp.status_code == 422

    def test_missing_diet_rejected(self, client: TestClient) -> None:
        payload = {k: v for k, v in VALID_PAYLOAD.items() if k != "diet"}
        assert client.post("/api/eval/token", json=payload).status_code == 422

    def test_blank_city_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token", json={**VALID_PAYLOAD, "city": "   "}
        )
        assert resp.status_code == 422

    def test_empty_city_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token", json={**VALID_PAYLOAD, "city": ""}
        )
        assert resp.status_code == 422

    def test_missing_city_rejected(self, client: TestClient) -> None:
        payload = {k: v for k, v in VALID_PAYLOAD.items() if k != "city"}
        assert client.post("/api/eval/token", json=payload).status_code == 422

    def test_zero_budget_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token", json={**VALID_PAYLOAD, "budget": 0}
        )
        assert resp.status_code == 422

    def test_negative_budget_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token", json={**VALID_PAYLOAD, "budget": -1}
        )
        assert resp.status_code == 422

    def test_missing_budget_rejected(self, client: TestClient) -> None:
        payload = {k: v for k, v in VALID_PAYLOAD.items() if k != "budget"}
        assert client.post("/api/eval/token", json=payload).status_code == 422

    def test_non_integer_budget_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token", json={**VALID_PAYLOAD, "budget": "lots"}
        )
        assert resp.status_code == 422

    def test_empty_allergen_string_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token", json={**VALID_PAYLOAD, "allergens": [""]}
        )
        assert resp.status_code == 422

    def test_empty_allergens_list_accepted(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token", json={**VALID_PAYLOAD, "allergens": []}
        )
        assert resp.status_code == 200

    def test_missing_allergens_defaults_to_empty_list(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        payload = {k: v for k, v in VALID_PAYLOAD.items() if k != "allergens"}
        resp = client.post("/api/eval/token", json=payload)
        assert resp.status_code == 200
        user = next(o for o in fake_db.added if isinstance(o, User))
        assert user.allergens == []

    def test_non_json_body_rejected(self, client: TestClient) -> None:
        resp = client.post(
            "/api/eval/token",
            content="not json",
            headers={"Content-Type": "application/json"},
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 7. Database failure rolls back; no partial user persisted
# ---------------------------------------------------------------------------

class TestDatabaseFailure:
    def test_db_error_returns_500(self, fake_db: FakeSession) -> None:
        fake_db.raise_on_commit(RuntimeError("DB unavailable"))
        app.dependency_overrides[get_db] = _make_override(fake_db)
        with TestClient(app) as c:
            resp = c.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides.clear()
        assert resp.status_code == 500

    def test_db_error_triggers_rollback(self, fake_db: FakeSession) -> None:
        fake_db.raise_on_commit(RuntimeError("DB unavailable"))
        app.dependency_overrides[get_db] = _make_override(fake_db)
        with TestClient(app) as c:
            c.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides.clear()
        assert fake_db.rolled_back is True

    def test_db_error_does_not_commit(self, fake_db: FakeSession) -> None:
        fake_db.raise_on_commit(RuntimeError("DB unavailable"))
        app.dependency_overrides[get_db] = _make_override(fake_db)
        with TestClient(app) as c:
            c.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides.clear()
        assert fake_db.committed is False

    def test_error_response_does_not_leak_db_detail(
        self, fake_db: FakeSession
    ) -> None:
        fake_db.raise_on_commit(RuntimeError("secret connection string"))
        app.dependency_overrides[get_db] = _make_override(fake_db)
        with TestClient(app) as c:
            resp = c.post("/api/eval/token", json=VALID_PAYLOAD)
        app.dependency_overrides.clear()
        body = resp.text
        assert "secret connection string" not in body

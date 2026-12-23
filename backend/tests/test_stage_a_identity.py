import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID

import app.models  # noqa: F401
from app.core.config import Settings, settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.auth_pairing_code import AuthPairingCode
from app.models.cart import Cart
from app.models.cart_item import CartItem
from app.models.mcp_token import MCPToken
from app.models.order_confirmation import OrderConfirmation
from app.models.user import User
from app.models.web_account import WebAccount
from app.models.web_session import WebSession
from app.services.auth import normalize_email
from app.services.auth import authenticate_web_account
from app.services.pairing import (
    AccountAlreadyLinked,
    InactiveMCPToken,
    InvalidPairingCode,
    PairingCodeUsed,
    create_pairing_code,
    hash_pairing_code,
    is_valid_pairing_code,
    redeem_pairing_code,
)
from app.services.passwords import (
    _password_hasher,
    hash_password,
    password_hash_needs_rehash,
    verify_password,
)
from app.services.rate_limiting import (
    RateLimitExceeded,
    RateLimitUnavailable,
    enforce_rate_limit,
    rate_limit_bucket,
)
from app.services.web_sessions import (
    create_web_session,
    csrf_token_for_session,
    hash_session_token,
    is_valid_session_token,
    verify_csrf_token,
)

ORIGIN_HEADERS = {"Origin": "http://localhost:3000"}


class FakeSession:
    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        pass

    def refresh(self, _obj: object) -> None:
        pass


@pytest.fixture()
def fake_db() -> FakeSession:
    return FakeSession()


@pytest.fixture()
def client(fake_db: FakeSession, monkeypatch: pytest.MonkeyPatch):
    def override():
        yield fake_db

    monkeypatch.setattr("app.api.auth.enforce_rate_limit", lambda *args, **kwargs: None)
    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


class TestModelMetadata:
    def test_web_account_is_nullable_unique_user_fk(self) -> None:
        col = Base.metadata.tables["web_accounts"].c.user_id
        assert isinstance(col.type, UUID)
        assert col.nullable is True
        assert col.unique is True
        fk = next(iter(col.foreign_keys))
        assert fk.target_fullname == "users.id"
        assert fk.ondelete == "CASCADE"

    def test_web_session_has_only_web_account_ownership(self) -> None:
        table = Base.metadata.tables["web_sessions"]
        assert "user_id" not in table.c
        assert set(table.c.keys()) == {
            "id", "web_account_id", "token_hash",
            "created_at", "expires_at", "last_seen_at", "revoked_at",
        }
        assert table.c.web_account_id.nullable is False
        assert isinstance(table.c.token_hash.type, String)
        assert table.c.token_hash.type.length == 64
        assert {index.name for index in table.indexes} == {
            "ix_web_sessions_web_account_id",
            "ix_web_sessions_expires_at",
        }
        for column in ("created_at", "expires_at", "last_seen_at", "revoked_at"):
            assert isinstance(table.c[column].type, DateTime)
            assert table.c[column].type.timezone is True
        uniques = {
            constraint.name
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert uniques == {"uq_web_sessions_token_hash"}
        fks = {
            element.target_fullname
            for constraint in table.foreign_key_constraints
            for element in constraint.elements
        }
        assert fks == {"web_accounts.id"}
        from app.models.user import User

        assert WebSession.__mapper__.relationships["web_account"].mapper.class_ is WebAccount
        assert WebAccount.__mapper__.relationships["user"].mapper.class_ is User
        assert "web_account" in User.__mapper__.relationships

    def test_pairing_code_and_rate_limit_metadata(self) -> None:
        pairing = Base.metadata.tables["auth_pairing_codes"]
        assert next(iter(pairing.c.user_id.foreign_keys)).target_fullname == "users.id"
        assert pairing.c.code_hash.type.length == 64
        assert pairing.c.consumed_at.nullable is True
        assert pairing.c.consumed_by_web_account_id.nullable is True
        assert "uq_auth_pairing_codes_code_hash" in {
            constraint.name for constraint in pairing.constraints
        }
        rate_limits = Base.metadata.tables["auth_rate_limits"]
        assert rate_limits.c.bucket_hash.primary_key is True
        assert rate_limits.c.request_count.nullable is False

    def test_migration_descends_from_current_head_and_has_safe_downgrade(self) -> None:
        migration = (
            Path(__file__).parents[1]
            / "migrations"
            / "versions"
            / "b7e4c2a91f60_identity_pairing_and_csrf.py"
        ).read_text(encoding="utf-8")
        assert 'revision: str = "b7e4c2a91f60"' in migration
        assert 'down_revision: Union[str, Sequence[str], None] = "a6d2f0e1c943"' in migration
        assert "Cannot downgrade identity migration while unlinked web_accounts exist" in migration


class TestPasswords:
    def test_argon2id_hash_verifies(self) -> None:
        password = "Correct Horse 123!"
        password_hash = hash_password(password)
        assert password_hash.startswith("$argon2id$")
        assert password_hash != password
        assert verify_password(password, password_hash)

    def test_wrong_and_malformed_hash_fail_safely(self) -> None:
        password_hash = hash_password("Correct Horse 123!")
        assert not verify_password("incorrect", password_hash)
        assert not verify_password("anything", "malformed")

    def test_auth_validation_does_not_echo_password(self, client: TestClient) -> None:
        secret = "sensitive-" + ("x" * 300)
        response = client.post(
            "/api/auth/register",
            headers=ORIGIN_HEADERS,
            json={"email": "person@example.com", "password": secret},
        )
        assert response.status_code == 422
        assert secret not in response.text

    def test_old_argon2_parameters_require_rehash(self) -> None:
        old_hasher = type(_password_hasher)(
            time_cost=1,
            memory_cost=8192,
            parallelism=1,
            hash_len=16,
            salt_len=8,
        )
        old_hash = old_hasher.hash("Correct Horse 123!")
        assert password_hash_needs_rehash(old_hash)
        assert verify_password("Correct Horse 123!", old_hash)

    def test_login_upgrades_old_hash(self) -> None:
        old_hasher = type(_password_hasher)(
            time_cost=1,
            memory_cost=8192,
            parallelism=1,
            hash_len=16,
            salt_len=8,
        )
        account = WebAccount(
            id="account-id",
            user_id=None,
            email="person@example.com",
            password_hash=old_hasher.hash("Correct Horse 123!"),
        )
        result = MagicMock()
        result.scalar_one_or_none.return_value = account
        db = MagicMock()
        db.execute.return_value = result
        assert authenticate_web_account(db, account.email, "Correct Horse 123!") is account
        assert account.password_hash.startswith("$argon2id$")
        assert password_hash_needs_rehash(account.password_hash) is False
        db.commit.assert_called_once()

    def test_email_normalization(self) -> None:
        assert normalize_email(" Person@Example.COM ") == "person@example.com"


class TestSessionHelpers:
    def test_session_hash_is_sha256_and_format_is_strict(self) -> None:
        token = "a" * 64
        assert hash_session_token(token) == hashlib.sha256(token.encode()).hexdigest()
        assert is_valid_session_token(token)
        assert not is_valid_session_token("A" * 64)
        assert not is_valid_session_token("g" * 64)

    def test_csrf_token_is_bound_to_session_hash(self) -> None:
        first_session = "session-a"
        token = csrf_token_for_session(first_session, "test-signing-key")
        assert verify_csrf_token(token, first_session, "test-signing-key")
        assert not verify_csrf_token(token, "session-b", "test-signing-key")
        assert not verify_csrf_token("d" * 64, first_session, "test-signing-key")
        assert not verify_csrf_token("malformed", first_session, "test-signing-key")
        assert token != csrf_token_for_session("session-b", "test-signing-key")

    def test_production_requires_configured_csrf_signing_key(self) -> None:
        with pytest.raises(ValueError, match="CSRF_SIGNING_KEY"):
            Settings(
                DATABASE_URL="sqlite://",
                _env_file=None,
                APP_ENV="production",
                ALLOWED_FRONTEND_ORIGIN="https://twiggy.example",
                COOKIE_NAME="__Host-twiggy_session",
                MCP_PUBLIC_URL="https://mcp.twiggy.example",
                MCP_ALLOWED_HOSTS=["mcp.twiggy.example"],
                AUTH_RATE_LIMIT_KEY="0123456789abcdef" * 4,
                CSRF_SIGNING_KEY="development-only-csrf-signing-key",
            )
        with pytest.raises(ValueError, match="CSRF_SIGNING_KEY"):
            Settings(
                DATABASE_URL="sqlite://",
                _env_file=None,
                APP_ENV="production",
                ALLOWED_FRONTEND_ORIGIN="https://twiggy.example",
                COOKIE_NAME="__Host-twiggy_session",
                MCP_PUBLIC_URL="https://mcp.twiggy.example",
                MCP_ALLOWED_HOSTS=["mcp.twiggy.example"],
                AUTH_RATE_LIMIT_KEY="0123456789abcdef" * 4,
                CSRF_SIGNING_KEY="short",
            )

    def test_create_session_stores_only_hash_and_allows_multiple(self) -> None:
        db = FakeSession()
        raw1, row1 = create_web_session(db, "account-id")
        raw2, row2 = create_web_session(db, "account-id")
        assert raw1 != raw2
        assert row1.token_hash == hash_session_token(raw1)
        assert row2.token_hash == hash_session_token(raw2)
        assert raw1 not in row1.token_hash
        assert row1.web_account_id == "account-id"
        assert row1.expires_at > row1.created_at
        assert len(db.added) == 2


class TestPairingCodeService:
    def test_code_generation_hashing_expiry_and_token_binding(self) -> None:
        token = MCPToken(
            id="token-id",
            user_id="user-id",
            token_hash=hashlib.sha256(b"mcp-secret").hexdigest(),
            expires_at=None,
            revoked_at=None,
        )
        token_result, user_result = MagicMock(), MagicMock()
        token_result.scalar_one_or_none.return_value = token
        user_result.scalar_one_or_none.return_value = "user-id"
        db = MagicMock()
        db.execute.side_effect = [token_result, user_result]
        db.add.side_effect = lambda row: setattr(db, "pairing_row", row)

        code = create_pairing_code(
            db, raw_mcp_token="mcp-secret", authenticated_user_id="user-id"
        )
        assert is_valid_pairing_code(code)
        assert len(code) == 16 and code == code.upper()
        assert db.pairing_row.code_hash == hash_pairing_code(code)
        assert code not in db.pairing_row.code_hash
        assert db.pairing_row.mcp_token_id == "token-id"
        assert timedelta(minutes=4, seconds=59) <= (
            db.pairing_row.expires_at - db.pairing_row.created_at
        ) <= timedelta(minutes=5)
        assert db.committed

    def test_pair_creation_rejects_revoked_or_mismatched_mcp_token(self) -> None:
        token = MCPToken(
            id="token-id",
            user_id="other-user",
            token_hash=hashlib.sha256(b"mcp-secret").hexdigest(),
            expires_at=None,
            revoked_at=None,
        )
        result = MagicMock()
        result.scalar_one_or_none.return_value = token
        db = MagicMock()
        db.execute.return_value = result
        with pytest.raises(InactiveMCPToken):
            create_pairing_code(
                db, raw_mcp_token="mcp-secret", authenticated_user_id="user-id"
            )
        db.rollback.assert_called_once()

    def test_pair_creation_uses_postgresql_row_lock(self) -> None:
        token = MCPToken(
            id="token-id",
            user_id="user-id",
            token_hash=hashlib.sha256(b"mcp-secret").hexdigest(),
            expires_at=None,
            revoked_at=None,
        )
        token_result, user_result = MagicMock(), MagicMock()
        token_result.scalar_one_or_none.return_value = token
        user_result.scalar_one_or_none.return_value = "user-id"
        statements = []
        db = MagicMock()

        def execute(statement):
            statements.append(statement)
            return token_result if len(statements) == 1 else user_result

        db.execute.side_effect = execute
        db.add.side_effect = lambda _row: None
        create_pairing_code(db, raw_mcp_token="mcp-secret", authenticated_user_id="user-id")
        assert statements[0]._for_update_arg is not None

    def test_pair_code_format_and_hash(self) -> None:
        assert is_valid_pairing_code("A1B2C3D4E5F6G7H8")
        assert not is_valid_pairing_code("lowercasecode123")
        assert not is_valid_pairing_code("A" * 15)
        assert len(hash_pairing_code("A" * 16)) == 64

    def test_redeem_link_is_single_use_and_idempotent_for_same_account(self) -> None:
        account = WebAccount(id="account-id", user_id=None, email="a@b.c", password_hash="hash")
        token = MCPToken(
            id="token-id", user_id="user-id", token_hash="hash",
            expires_at=None, revoked_at=None,
        )
        pairing = AuthPairingCode(
            id="pair-id",
            user_id="user-id",
            mcp_token_id="token-id",
            code_hash=hash_pairing_code("A" * 16),
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db = MagicMock()
        result_objects = [
            pairing, token, "user-id", account, None,
        ]
        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(return_value=obj))
            for obj in result_objects
        ]
        assert redeem_pairing_code(db, code="A" * 16, web_account_id="account-id") is False
        assert account.user_id == "user-id"
        assert pairing.consumed_at is not None
        assert pairing.consumed_by_web_account_id == "account-id"
        db.commit.assert_called_once()

        pairing.consumed_at = datetime.now(timezone.utc)
        db.reset_mock()
        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(return_value=pairing)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=token)),
            MagicMock(scalar_one_or_none=MagicMock(return_value="user-id")),
            MagicMock(scalar_one_or_none=MagicMock(return_value=account)),
        ]
        assert redeem_pairing_code(db, code="A" * 16, web_account_id="account-id") is True

    def test_redeem_rejects_expired_or_revoked_token(self) -> None:
        pairing = AuthPairingCode(
            id="pair-id",
            user_id="user-id",
            mcp_token_id="token-id",
            code_hash=hash_pairing_code("B" * 16),
            created_at=datetime.now(timezone.utc) - timedelta(minutes=6),
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        revoked = MCPToken(
            id="token-id", user_id="user-id", token_hash="hash",
            expires_at=None, revoked_at=datetime.now(timezone.utc),
        )
        db = MagicMock()
        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(return_value=pairing)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=revoked)),
        ]
        with pytest.raises(InactiveMCPToken):
            redeem_pairing_code(db, code="B" * 16, web_account_id="account-id")
        db.rollback.assert_called_once()

    def test_redeem_rejects_expired_code_with_active_token(self) -> None:
        pairing = AuthPairingCode(
            id="pair-id",
            user_id="user-id",
            mcp_token_id="token-id",
            code_hash=hash_pairing_code("D" * 16),
            created_at=datetime.now(timezone.utc) - timedelta(minutes=6),
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        token = MCPToken(
            id="token-id", user_id="user-id", token_hash="hash",
            expires_at=None, revoked_at=None,
        )
        db = MagicMock()
        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(return_value=pairing)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=token)),
        ]
        with pytest.raises(InvalidPairingCode):
            redeem_pairing_code(db, code="D" * 16, web_account_id="account-id")
        db.rollback.assert_called_once()

    def test_redeem_locks_code_and_token_rows(self) -> None:
        pairing = AuthPairingCode(
            id="pair-id", user_id="user-id", mcp_token_id="token-id",
            code_hash=hash_pairing_code("E" * 16),
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        token = MCPToken(
            id="token-id", user_id="user-id", token_hash="hash",
            expires_at=None, revoked_at=None,
        )
        account = WebAccount(
            id="account-id", user_id=None, email="a@b.c", password_hash="hash"
        )
        db = MagicMock()
        statements = []
        results = [
            pairing, token, User(id="user-id", diet="veg"), account, None,
        ]

        def execute(statement):
            statements.append(statement)
            result = MagicMock()
            result.scalar_one_or_none.return_value = results[len(statements) - 1]
            return result

        db.execute.side_effect = execute
        redeem_pairing_code(db, code="E" * 16, web_account_id="account-id")
        assert statements[0]._for_update_arg is not None
        assert statements[1]._for_update_arg is not None
        assert statements[2]._for_update_arg is not None
        assert statements[3]._for_update_arg is not None

    def test_redeem_rejects_account_linked_to_another_user(self) -> None:
        pairing = AuthPairingCode(
            id="pair-id", user_id="user-id", mcp_token_id="token-id",
            code_hash=hash_pairing_code("C" * 16),
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        token = MCPToken(
            id="token-id", user_id="user-id", token_hash="hash",
            expires_at=None, revoked_at=None,
        )
        account = WebAccount(
            id="account-id", user_id="different-user",
            email="a@b.c", password_hash="hash",
        )
        db = MagicMock()
        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(return_value=pairing)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=token)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=User(id="user-id", diet="veg"))),
            MagicMock(scalar_one_or_none=MagicMock(return_value=account)),
        ]
        with pytest.raises(AccountAlreadyLinked):
            redeem_pairing_code(db, code="C" * 16, web_account_id="account-id")

    def test_unlinked_account_can_pair_to_a_different_user_with_fresh_code(self) -> None:
        account = WebAccount(
            id="account-id", user_id=None, email="a@b.c", password_hash="hash"
        )
        new_user = User(id="new-user", diet="veg")
        token = MCPToken(
            id="new-token", user_id="new-user", token_hash="hash",
            expires_at=None, revoked_at=None,
        )
        pairing = AuthPairingCode(
            id="new-pairing",
            user_id="new-user",
            mcp_token_id="new-token",
            code_hash=hash_pairing_code("F" * 16),
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db = MagicMock()
        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(return_value=pairing)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=token)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=new_user)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=account)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
        ]
        result = redeem_pairing_code(
            db, code="F" * 16, web_account_id="account-id"
        )
        assert result is False
        assert account.user_id == "new-user"
        assert pairing.consumed_at is not None
        db.commit.assert_called_once()

    def test_two_web_accounts_cannot_link_to_same_user(self) -> None:
        pairing = AuthPairingCode(
            id="pair-id", user_id="user-id", mcp_token_id="token-id",
            code_hash=hash_pairing_code("G" * 16),
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        token = MCPToken(
            id="token-id", user_id="user-id", token_hash="hash",
            expires_at=None, revoked_at=None,
        )
        user = User(id="user-id", diet="veg")
        account = WebAccount(
            id="account-id", user_id=None, email="a@b.c", password_hash="hash"
        )
        db = MagicMock()
        db.execute.side_effect = [
            MagicMock(scalar_one_or_none=MagicMock(return_value=pairing)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=token)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=user)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=account)),
            MagicMock(scalar_one_or_none=MagicMock(return_value="other-account-id")),
        ]
        with pytest.raises(AccountAlreadyLinked):
            redeem_pairing_code(db, code="G" * 16, web_account_id="account-id")
        assert account.user_id is None
        db.rollback.assert_called_once()


class TestRateLimitService:
    def test_rate_limit_key_is_hmac_and_deterministic(self) -> None:
        first = rate_limit_bucket("login", "127.0.0.1")
        assert first == rate_limit_bucket("login", "127.0.0.1")
        assert first != rate_limit_bucket("register", "127.0.0.1")
        assert "127.0.0.1" not in first

    def test_rate_limiter_rejects_over_limit_and_fails_closed(self) -> None:
        db = MagicMock()
        db.execute.return_value.scalar_one.return_value = 3
        with pytest.raises(RateLimitExceeded):
            enforce_rate_limit(db, action="login", source="ip", maximum=2)
        db.commit.assert_called_once()

        db.reset_mock()
        db.execute.side_effect = RuntimeError("sensitive database detail")
        with pytest.raises(RateLimitUnavailable):
            enforce_rate_limit(db, action="login", source="ip", maximum=2)
        db.rollback.assert_called_once()


class TestLocalPairingCLI:
    def test_remote_api_requires_https(self) -> None:
        from app.cli import _validate_api_url

        assert _validate_api_url("http://localhost:8000") == "http://localhost:8000"
        assert _validate_api_url("https://api.example.com/") == "https://api.example.com"
        with pytest.raises(ValueError):
            _validate_api_url("http://api.example.com")

    def test_cli_prompts_secret_and_prints_only_pairing_code(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        import sys
        from app import cli

        secret = "mcp-bearer-secret"
        monkeypatch.setattr(sys, "argv", ["twiggy-genie", "pair", "--api-url", "http://localhost:8000"])
        monkeypatch.setattr(cli, "getpass", lambda _prompt: secret)
        received: list[tuple[str, str]] = []

        def fake_request(api_url: str, bearer_token: str) -> str:
            received.append((api_url, bearer_token))
            return "A1B2C3D4E5F6G7H8"

        monkeypatch.setattr(cli, "request_pairing_code", fake_request)
        assert cli.main() == 0
        output = capsys.readouterr().out
        assert received == [("http://localhost:8000", secret)]
        assert "A1B2C3D4E5F6G7H8" in output
        assert secret not in output


class TestBrowserAuthRoutes:
    def test_register_creates_unlinked_account_and_never_returns_hash(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        account = WebAccount(
            id="11111111-1111-4111-8111-111111111111",
            email="person@example.com",
            password_hash=hash_password("password123"),
            user_id=None,
        )
        with patch(
            "app.api.auth.register_web_account",
            return_value=account,
        ) as register_account:
            response = client.post(
                "/api/auth/register",
                headers=ORIGIN_HEADERS,
                json={"email": "Person@Example.COM", "password": "password123"},
            )
        assert response.status_code == 201
        assert response.json()["account"]["email"] == "person@example.com"
        assert response.json()["account"]["linked"] is False
        assert "password_hash" not in response.text
        assert account.email == "person@example.com"
        register_account.assert_called_once_with(
            fake_db,
            "person@example.com",
            "password123",
        )

    def test_duplicate_email_and_bad_origin(self, client: TestClient) -> None:
        from app.services.auth import DuplicateEmailError

        with patch("app.api.auth.register_web_account", side_effect=DuplicateEmailError()):
            duplicate = client.post(
                "/api/auth/register",
                headers=ORIGIN_HEADERS,
                json={"email": "person@example.com", "password": "password123"},
            )
        assert duplicate.status_code == 409
        bad_login_origin = client.post(
            "/api/auth/login",
            headers={"Origin": "https://attacker.example"},
            json={"email": "person@example.com", "password": "password123"},
        )
        assert bad_login_origin.status_code == 403
        bad_origin = client.post(
            "/api/auth/register",
            headers={"Origin": "https://attacker.example"},
            json={"email": "person@example.com", "password": "password123"},
        )
        assert bad_origin.status_code == 403

    def test_login_generic_error_and_cookie_attributes(self, client: TestClient) -> None:
        from app.services.auth import AuthenticationError

        with patch("app.api.auth.authenticate_web_account", side_effect=AuthenticationError()):
            failed = client.post(
                "/api/auth/login",
                headers=ORIGIN_HEADERS,
                json={"email": "person@example.com", "password": "incorrect"},
            )
        assert failed.status_code == 401
        assert failed.json()["detail"] == "Email or password is incorrect."

        account = WebAccount(
            id="11111111-1111-4111-8111-111111111111",
            email="person@example.com",
            password_hash="unused",
            user_id=None,
        )
        web_session = WebSession(
            id="22222222-2222-4222-8222-222222222222",
            web_account_id=account.id,
            token_hash="not-raw-token",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        with (
            patch("app.api.auth.authenticate_web_account", return_value=account),
            patch("app.api.auth.create_web_session", return_value=("b" * 64, web_session)),
        ):
            success = client.post(
                "/api/auth/login",
                headers=ORIGIN_HEADERS,
                json={"email": "person@example.com", "password": "password123"},
            )
        assert success.status_code == 200
        cookie = success.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/" in cookie
        if settings.APP_ENV != "production":
            assert "secure" not in cookie.lower()
        else:
            assert "secure" in cookie.lower()
        assert "b" * 64 not in success.text

    def test_login_rotates_only_present_session_and_keeps_other_sessions(
        self,
        client: TestClient,
        fake_db: FakeSession,
    ) -> None:
        account = WebAccount(
            id="11111111-1111-4111-8111-111111111111",
            email="person@example.com",
            password_hash="unused",
            user_id=None,
        )
        previous = WebSession(
            id="22222222-2222-4222-8222-222222222222",
            web_account_id=account.id,
            token_hash=hash_session_token("a" * 64),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        result = MagicMock()
        result.scalar_one_or_none.return_value = previous
        fake_db.execute = MagicMock(return_value=result)
        replacement = WebSession(
            id="33333333-3333-4333-8333-333333333333",
            web_account_id=account.id,
            token_hash=hash_session_token("b" * 64),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        with (
            patch("app.api.auth.authenticate_web_account", return_value=account),
            patch("app.api.auth.create_web_session", return_value=("b" * 64, replacement)),
        ):
            response = client.post(
                "/api/auth/login",
                headers=ORIGIN_HEADERS,
                cookies={settings.COOKIE_NAME: "a" * 64},
                json={"email": "person@example.com", "password": "password123"},
            )
        assert response.status_code == 200
        assert previous.revoked_at is not None
        assert fake_db.execute.call_count == 1
        assert fake_db.committed
        assert "b" * 64 in response.headers["set-cookie"]

    def test_me_rejects_missing_expired_and_revoked_sessions(self, client: TestClient, fake_db: FakeSession) -> None:
        assert client.get("/api/auth/me").status_code == 401
        for session in (
            WebSession(
                id="s1", web_account_id="a1", token_hash="x",
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            ),
            WebSession(
                id="s2", web_account_id="a1", token_hash="x",
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                revoked_at=datetime.now(timezone.utc),
            ),
        ):
            result = MagicMock()
            result.scalar_one_or_none.return_value = session
            fake_db.execute = MagicMock(return_value=result)
            response = client.get(
                "/api/auth/me",
                cookies={settings.COOKIE_NAME: "a" * 64},
            )
            assert response.status_code == 401

    def test_csrf_endpoint_and_logout_require_valid_session_token(self, client: TestClient, fake_db: FakeSession) -> None:
        web_session = WebSession(
            id="session-id", web_account_id="account-id",
            token_hash=hash_session_token("a" * 64),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            last_seen_at=datetime.now(timezone.utc),
        )
        account = WebAccount(
            id="account-id", user_id=None, email="person@example.com", password_hash="hash"
        )
        session_result = MagicMock()
        session_result.scalar_one_or_none.return_value = web_session
        account_result = MagicMock()
        account_result.scalar_one_or_none.return_value = account
        locked_result = MagicMock()
        locked_result.scalar_one_or_none.return_value = web_session
        fake_db.execute = MagicMock(side_effect=[
            session_result, account_result,
            session_result, account_result,
            session_result, account_result, locked_result,
        ])

        cookies = {settings.COOKIE_NAME: "a" * 64}
        missing = client.post("/api/auth/logout", headers=ORIGIN_HEADERS, cookies=cookies)
        invalid = client.post(
            "/api/auth/logout",
            headers={
                **ORIGIN_HEADERS,
                "X-CSRF-Token": csrf_token_for_session("another-session"),
            },
            cookies=cookies,
        )
        assert missing.status_code == 403
        assert invalid.status_code == 403

        valid = client.post(
            "/api/auth/logout",
            headers={
                **ORIGIN_HEADERS,
                "X-CSRF-Token": csrf_token_for_session("session-id"),
            },
            cookies=cookies,
        )
        assert valid.status_code == 200
        assert "Max-Age=0" in valid.headers["set-cookie"]
        assert web_session.revoked_at is not None

    def test_csrf_token_is_stable_per_session_and_not_a_session_secret(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        web_session = WebSession(
            id="session-id", web_account_id="account-id", token_hash="a" * 64,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            last_seen_at=datetime.now(timezone.utc),
        )
        account = WebAccount(
            id="account-id", user_id=None, email="person@example.com", password_hash="hash"
        )
        fake_db.execute = MagicMock(side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=web_session)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=account)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=web_session)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=account)),
        ])
        cookies = {settings.COOKIE_NAME: "a" * 64}
        first = client.get("/api/auth/csrf", headers=ORIGIN_HEADERS, cookies=cookies)
        second = client.get("/api/auth/csrf", headers=ORIGIN_HEADERS, cookies=cookies)
        assert first.status_code == second.status_code == 200
        assert first.headers["cache-control"] == second.headers["cache-control"] == "no-store"
        csrf = first.json()["csrf_token"]
        assert csrf == second.json()["csrf_token"]
        assert csrf == csrf_token_for_session("session-id")
        assert verify_csrf_token(csrf, "session-id")
        assert not verify_csrf_token(csrf, "renewed-session-id")
        assert "a" * 64 not in first.text

        renewed = WebSession(
            id="renewed-session-id",
            web_account_id="account-id",
            token_hash="b" * 64,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            last_seen_at=datetime.now(timezone.utc),
        )
        fake_db.execute = MagicMock(side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=renewed)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=account)),
        ])
        new_response = client.get(
            "/api/auth/csrf",
            headers=ORIGIN_HEADERS,
            cookies={settings.COOKIE_NAME: "b" * 64},
        )
        assert new_response.status_code == 200
        assert new_response.json()["csrf_token"] != csrf
        assert "b" * 64 not in new_response.text

    def test_unlink_requires_session_origin_and_csrf(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        unauthenticated = client.request(
            "DELETE",
            "/api/auth/link",
            headers={
                **ORIGIN_HEADERS,
                "X-CSRF-Token": csrf_token_for_session("session-id"),
            },
            json={"confirm": True},
        )
        assert unauthenticated.status_code == 401
        bad_origin = client.request(
            "DELETE",
            "/api/auth/link",
            headers={"Origin": "https://attacker.example", "X-CSRF-Token": "a" * 64},
            json={"confirm": True},
        )
        assert bad_origin.status_code == 403
        account = WebAccount(
            id="account-id",
            user_id="shopping-user",
            email="person@example.com",
            password_hash="password-hash",
        )
        web_session = WebSession(
            id="session-id",
            web_account_id=account.id,
            token_hash=hash_session_token("a" * 64),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        fake_db.execute = MagicMock(side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=web_session)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=account)),
        ])
        cookies = {settings.COOKIE_NAME: "a" * 64}
        missing_csrf = client.request(
            "DELETE",
            "/api/auth/link",
            headers=ORIGIN_HEADERS,
            cookies=cookies,
            json={"confirm": True},
        )
        wrong_session_csrf = client.request(
            "DELETE",
            "/api/auth/link",
            headers={
                **ORIGIN_HEADERS,
                "X-CSRF-Token": csrf_token_for_session("another-session"),
            },
            cookies=cookies,
            json={"confirm": True},
        )
        assert missing_csrf.status_code == 403
        assert wrong_session_csrf.status_code == 403
        assert account.user_id == "shopping-user"

    def test_unlink_requires_explicit_confirmation(self, client: TestClient) -> None:
        from app.api import auth

        account = WebAccount(
            id="account-id",
            user_id="shopping-user",
            email="person@example.com",
            password_hash="password-hash",
        )
        web_session = WebSession(
            id="session-id",
            web_account_id=account.id,
            token_hash="session-hash",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        app.dependency_overrides[auth.require_browser_csrf] = (
            lambda: (web_session, account)
        )
        response = client.request(
            "DELETE",
            "/api/auth/link",
            headers=ORIGIN_HEADERS,
            json={"confirm": False},
        )
        assert response.status_code == 422
        assert account.user_id == "shopping-user"

    def test_unlink_locks_web_account_and_preserves_shopping_identity(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        from app.api import auth

        account = WebAccount(
            id="account-id",
            user_id="shopping-user",
            email="person@example.com",
            password_hash="password-hash",
        )
        web_session = WebSession(
            id="session-id",
            web_account_id=account.id,
            token_hash="session-hash",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        shopping_user = User(id="shopping-user", diet="veg")
        mcp_token = MCPToken(
            id="token-id",
            user_id=shopping_user.id,
            token_hash="token-hash",
            expires_at=None,
            revoked_at=None,
        )
        cart = Cart(
            id="cart-id",
            user_id=shopping_user.id,
            restaurant_id="R001",
        )
        cart_item = CartItem(
            id="cart-item-id",
            cart_id=cart.id,
            dish_id="D0001",
            quantity=2,
        )
        order_confirmation = OrderConfirmation(
            id="confirmation-id",
            user_id=shopping_user.id,
            cart_id=cart.id,
            confirmation_hash="f" * 64,
            cart_snapshot={"items": [{"dish_id": "D0001", "quantity": 2}]},
            subtotal=Decimal("100.00"),
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        app.dependency_overrides[auth.require_browser_csrf] = (
            lambda: (web_session, account)
        )
        result = MagicMock()
        result.scalar_one_or_none.return_value = account
        fake_db.execute = MagicMock(return_value=result)
        response = client.request(
            "DELETE",
            "/api/auth/link",
            headers=ORIGIN_HEADERS,
            json={"confirm": True},
        )
        assert response.status_code == 200
        assert response.json() == {"linked": False, "already_unlinked": False}
        assert account.user_id is None
        assert account.email == "person@example.com"
        assert account.password_hash == "password-hash"
        assert shopping_user.id == mcp_token.user_id == "shopping-user"
        assert mcp_token.revoked_at is None
        assert cart.user_id == shopping_user.id
        assert cart_item.cart_id == order_confirmation.cart_id == cart.id
        assert cart_item.quantity == 2
        assert order_confirmation.user_id == shopping_user.id
        assert order_confirmation.cart_snapshot["items"][0]["dish_id"] == "D0001"
        assert fake_db.execute.call_count == 1
        assert fake_db.execute.call_args.args[0]._for_update_arg is not None
        assert fake_db.committed

    def test_unlink_already_unlinked_is_idempotent(
        self, client: TestClient, fake_db: FakeSession
    ) -> None:
        from app.api import auth

        account = WebAccount(
            id="account-id",
            user_id=None,
            email="person@example.com",
            password_hash="password-hash",
        )
        web_session = WebSession(
            id="session-id",
            web_account_id=account.id,
            token_hash="session-hash",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        app.dependency_overrides[auth.require_browser_csrf] = (
            lambda: (web_session, account)
        )
        result = MagicMock()
        result.scalar_one_or_none.return_value = account
        fake_db.execute = MagicMock(return_value=result)
        response = client.request(
            "DELETE",
            "/api/auth/link",
            headers=ORIGIN_HEADERS,
            json={"confirm": True},
        )
        assert response.status_code == 200
        assert response.json() == {"linked": False, "already_unlinked": True}
        assert account.user_id is None

    def test_production_cookie_policy(self) -> None:
        from app.api.auth import _cookie_name, _cookie_secure

        with (
            patch.object(settings, "APP_ENV", "production"),
            patch.object(settings, "COOKIE_NAME", "twiggy_session"),
            patch.object(settings, "COOKIE_SECURE_MODE", "auto"),
        ):
            assert _cookie_name() == "__Host-twiggy_session"
            assert _cookie_secure()

    def test_rate_limit_behavior_fails_closed(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.services.rate_limiting import RateLimitExceeded, RateLimitUnavailable

        monkeypatch.setattr(
            "app.api.auth.enforce_rate_limit",
            lambda *args, **kwargs: (_ for _ in ()).throw(RateLimitExceeded()),
        )
        limited = client.post(
            "/api/auth/register",
            headers=ORIGIN_HEADERS,
            json={"email": "person@example.com", "password": "password123"},
        )
        assert limited.status_code == 429
        monkeypatch.setattr(
            "app.api.auth.enforce_rate_limit",
            lambda *args, **kwargs: (_ for _ in ()).throw(RateLimitUnavailable()),
        )
        unavailable = client.post(
            "/api/auth/register",
            headers=ORIGIN_HEADERS,
            json={"email": "person@example.com", "password": "password123"},
        )
        assert unavailable.status_code == 503

    def test_pairing_code_endpoint_uses_mcp_identity_and_no_store(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.api import auth

        app.dependency_overrides[auth.get_verified_mcp_identity] = (
            lambda: ("opaque-mcp-token", "authenticated-user")
        )
        monkeypatch.setattr(
            "app.api.auth.create_pairing_code_service",
            lambda db, **kwargs: "A1B2C3D4E5F6G7H8",
        )
        response = client.post("/api/auth/pairing-code")
        assert response.status_code == 200
        assert response.json() == {
            "code": "A1B2C3D4E5F6G7H8",
            "expires_in_seconds": 300,
        }
        assert response.headers["cache-control"] == "no-store"
        assert "opaque-mcp-token" not in response.text

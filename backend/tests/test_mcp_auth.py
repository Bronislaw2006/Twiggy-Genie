"""Isolated tests for M3 Phase 1 — Authenticated MCP Server Foundation.

All database interactions use mocked SQLAlchemy sessions. No live Supabase
connection is required.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import _MCPAppProxy, app as main_app
from app.mcp.auth import (
    MCP_REQUIRED_SCOPE,
    MCPTokenVerifier,
    get_authenticated_user_id,
    hash_bearer_token,
    is_valid_token_format,
)
from app.mcp.server import create_mcp_app, create_mcp_server, validate_mcp_public_url

_INIT_PAYLOAD = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "pytest-client", "version": "1.0.0"},
    },
}

_MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


def _make_token() -> str:
    return secrets.token_hex(32)


def _make_session_factory(
    rows_by_hash: dict[
        str,
        tuple[str | None, datetime | None, datetime | None, str | None]
        | tuple[str | None, datetime | None, datetime | None, str, str | None],
    ],
    *,
    raise_exc: Exception | None = None,
):
    """Build a fake sessionmaker returning rows keyed by SHA-256 token hash."""
    sessions_created: list[MagicMock] = []

    def _factory() -> MagicMock:
        session = MagicMock()

        def _execute(stmt):
            if raise_exc is not None:
                raise raise_exc
            compiled = stmt.compile()
            token_hash = next(iter(compiled.params.values()), None)
            result = MagicMock()
            row = rows_by_hash.get(token_hash)
            if row is not None and len(row) == 4:
                row = (*row[:3], "website", row[3])
            result.first.return_value = row
            return result

        session.execute.side_effect = _execute
        sessions_created.append(session)
        return session

    _factory.sessions = sessions_created  # type: ignore[attr-defined]
    return _factory


def _build_test_app(session_factory) -> FastAPI:
    """Create an isolated FastAPI app mirroring app.main with mocked DB auth."""
    verifier = MCPTokenVerifier(session_factory=session_factory)
    server = create_mcp_server(
        token_verifier=verifier,
        public_url="http://testserver",
        allowed_hosts=["testserver", "localhost", "127.0.0.1"],
        json_response=True,
    )
    sub_app = create_mcp_app(server)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with server.session_manager.run():
            yield

    test_app = FastAPI(lifespan=_lifespan)

    @test_app.get("/health")
    async def _health() -> dict[str, str]:
        return {"status": "healthy", "service": "twiggy-genie"}

    test_app.mount("/", sub_app)
    return test_app


# ---------------------------------------------------------------------------
# Token format & hashing helpers
# ---------------------------------------------------------------------------

class TestTokenHelpers:
    def test_hash_matches_sha256_hexdigest(self) -> None:
        raw = _make_token()
        assert hash_bearer_token(raw) == hashlib.sha256(raw.encode()).hexdigest()

    @pytest.mark.parametrize(
        "candidate,expected",
        [
            ("a" * 64, True),
            ("0123456789abcdef" * 4, True),
            ("A" * 64, True),
            ("a" * 64 + "\n", False),
            ("a" * 64 + "\r\n", False),
            ("\n" + "a" * 64, False),
            ("a" * 64 + " ", False),
            (" " + "a" * 64, False),
            ("", False),
            ("a" * 63, False),
            ("a" * 65, False),
            ("g" * 64, False),
            ("not-a-hex-token", False),
        ],
    )
    def test_is_valid_token_format(self, candidate: str, expected: bool) -> None:
        assert is_valid_token_format(candidate) is expected


# ---------------------------------------------------------------------------
# MCPTokenVerifier unit tests
# ---------------------------------------------------------------------------

class TestMCPTokenVerifier:
    @pytest.mark.anyio
    async def test_valid_token_resolves_user_and_never_stores_raw_token(self) -> None:
        raw = _make_token()
        token_hash = hash_bearer_token(raw)
        user_id = "11111111-1111-4111-8111-111111111111"
        future = datetime.now(timezone.utc) + timedelta(hours=1)
        factory = _make_session_factory({token_hash: (user_id, future, None, user_id)})

        verifier = MCPTokenVerifier(session_factory=factory)
        access_token = await verifier.verify_token(raw)

        assert access_token is not None
        assert access_token.subject == user_id
        assert access_token.client_id == user_id
        assert access_token.scopes == [MCP_REQUIRED_SCOPE]
        assert access_token.token == token_hash
        assert access_token.token != raw
        assert access_token.expires_at == int(future.timestamp())
        factory.sessions[0].close.assert_called_once()

    @pytest.mark.anyio
    async def test_rejects_malformed_token_without_querying_db(self) -> None:
        factory = _make_session_factory({})
        verifier = MCPTokenVerifier(session_factory=factory)

        assert await verifier.verify_token("short-token") is None
        assert factory.sessions == []

    @pytest.mark.anyio
    async def test_rejects_unknown_token(self) -> None:
        factory = _make_session_factory({})
        verifier = MCPTokenVerifier(session_factory=factory)

        assert await verifier.verify_token(_make_token()) is None
        factory.sessions[0].close.assert_called_once()

    @pytest.mark.anyio
    async def test_rejects_revoked_token(self) -> None:
        raw = _make_token()
        user_id = "11111111-1111-4111-8111-111111111111"
        revoked_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        factory = _make_session_factory(
            {hash_bearer_token(raw): (user_id, None, revoked_at, user_id)}
        )

        verifier = MCPTokenVerifier(session_factory=factory)
        assert await verifier.verify_token(raw) is None
        factory.sessions[0].close.assert_called_once()

    @pytest.mark.anyio
    async def test_rejects_expired_token(self) -> None:
        raw = _make_token()
        user_id = "11111111-1111-4111-8111-111111111111"
        expired_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        factory = _make_session_factory(
            {hash_bearer_token(raw): (user_id, expired_at, None, user_id)}
        )

        verifier = MCPTokenVerifier(session_factory=factory)
        assert await verifier.verify_token(raw) is None
        factory.sessions[0].close.assert_called_once()

    @pytest.mark.anyio
    async def test_rejects_orphaned_token_with_missing_user(self) -> None:
        raw = _make_token()
        user_id = "11111111-1111-4111-8111-111111111111"
        factory = _make_session_factory(
            {hash_bearer_token(raw): (user_id, None, None, None)}
        )

        verifier = MCPTokenVerifier(session_factory=factory)
        assert await verifier.verify_token(raw) is None
        factory.sessions[0].close.assert_called_once()

    @pytest.mark.anyio
    async def test_production_rejects_evaluation_token(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.core.config import settings

        raw = _make_token()
        user_id = "11111111-1111-4111-8111-111111111111"
        factory = _make_session_factory(
            {
                hash_bearer_token(raw): (
                    user_id,
                    datetime.now(timezone.utc) + timedelta(days=1),
                    None,
                    "evaluation",
                    user_id,
                )
            }
        )
        monkeypatch.setattr(settings, "APP_ENV", "production")

        assert await MCPTokenVerifier(session_factory=factory).verify_token(raw) is None

    @pytest.mark.anyio
    async def test_db_error_fails_closed_and_does_not_leak_raw_token(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        raw = _make_token()
        factory = _make_session_factory(
            {},
            raise_exc=RuntimeError("postgresql://admin:SuperSecretPass@host/db"),
        )
        verifier = MCPTokenVerifier(session_factory=factory)

        assert await verifier.verify_token(raw) is None
        factory.sessions[0].close.assert_called_once()
        assert raw not in caplog.text
        assert "SuperSecretPass" not in caplog.text

    @pytest.mark.anyio
    async def test_session_factory_error_fails_closed_without_leaking_secrets(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        raw = _make_token()
        secret_dsn = "postgresql://admin:TopSecretFactoryPass@db.internal:5432/prod"

        def _failing_factory() -> MagicMock:
            raise RuntimeError(secret_dsn)

        verifier = MCPTokenVerifier(session_factory=_failing_factory)

        assert await verifier.verify_token(raw) is None
        assert raw not in caplog.text
        assert "TopSecretFactoryPass" not in caplog.text
        assert secret_dsn not in caplog.text

    @pytest.mark.anyio
    async def test_session_close_error_fails_closed_without_leaking_secrets(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        raw = _make_token()
        user_id = "11111111-1111-4111-8111-111111111111"
        secret_dsn = "postgresql://admin:TopSecretClosePass@db.internal:5432/prod"
        factory = _make_session_factory(
            {hash_bearer_token(raw): (user_id, None, None, user_id)}
        )

        def _factory_with_failing_close() -> MagicMock:
            session = factory()
            session.close.side_effect = RuntimeError(secret_dsn)
            return session

        verifier = MCPTokenVerifier(session_factory=_factory_with_failing_close)

        assert await verifier.verify_token(raw) is None
        factory.sessions[0].close.assert_called_once()
        assert "RuntimeError" in caplog.text
        assert raw not in caplog.text
        assert "TopSecretClosePass" not in caplog.text
        assert secret_dsn not in caplog.text

    def test_get_authenticated_user_id_raises_without_context(self) -> None:
        with pytest.raises(PermissionError):
            get_authenticated_user_id()


# ---------------------------------------------------------------------------
# Streamable HTTP /mcp endpoint integration tests (mocked DB)
# ---------------------------------------------------------------------------

class TestMCPEndpointIntegration:
    def test_all_eight_expected_tools_registered(self) -> None:
        server = create_mcp_server(
            token_verifier=MCPTokenVerifier(session_factory=_make_session_factory({}))
        )
        names = {tool.name for tool in server._tool_manager.list_tools()}
        assert names == {
            "search_restaurants",
            "get_menu",
            "add_to_cart",
            "view_cart",
            "preview_order",
            "place_order",
            "track_order",
            "cancel_order",
        }

    def test_valid_initialize_request_succeeds(self) -> None:
        raw = _make_token()
        user_id = "11111111-1111-4111-8111-111111111111"
        factory = _make_session_factory(
            {hash_bearer_token(raw): (user_id, None, None, user_id)}
        )
        test_app = _build_test_app(factory)

        with TestClient(test_app) as client:
            resp = client.post(
                "/mcp",
                json=_INIT_PAYLOAD,
                headers={**_MCP_HEADERS, "Authorization": f"Bearer {raw}"},
            )

        assert resp.status_code == 200
        assert "mcp-session-id" in resp.headers
        body = resp.json()
        assert body["result"]["serverInfo"]["name"] == "Twiggy Genie"

    def test_streamable_http_accepts_only_canonical_path_and_trailing_slash_redirects(
        self,
    ) -> None:
        test_app = _build_test_app(_make_session_factory({}))
        with TestClient(test_app) as client:
            exact = client.post(
                "/mcp",
                json=_INIT_PAYLOAD,
                headers=_MCP_HEADERS,
            )
            trailing = client.post(
                "/mcp/",
                json=_INIT_PAYLOAD,
                headers=_MCP_HEADERS,
                follow_redirects=False,
            )
            nested = client.post(
                "/mcp/child",
                json=_INIT_PAYLOAD,
                headers=_MCP_HEADERS,
            )

        assert exact.status_code == 401
        assert trailing.status_code == 307
        assert trailing.headers["location"].endswith("/mcp")
        assert nested.status_code == 404

    def test_missing_bearer_token_returns_401(self) -> None:
        test_app = _build_test_app(_make_session_factory({}))
        with TestClient(test_app) as client:
            resp = client.post("/mcp", json=_INIT_PAYLOAD, headers=_MCP_HEADERS)

        assert resp.status_code == 401
        assert resp.headers["www-authenticate"].startswith("Bearer ")
        assert "invalid_token" in resp.text

    def test_invalid_bearer_token_returns_401(self) -> None:
        test_app = _build_test_app(_make_session_factory({}))
        with TestClient(test_app) as client:
            resp = client.post(
                "/mcp",
                json=_INIT_PAYLOAD,
                headers={**_MCP_HEADERS, "Authorization": f"Bearer {_make_token()}"},
            )

        assert resp.status_code == 401
        assert "invalid_token" in resp.text

    def test_revoked_and_expired_tokens_return_401(self) -> None:
        revoked_raw = _make_token()
        expired_raw = _make_token()
        user_id = "11111111-1111-4111-8111-111111111111"
        past = datetime.now(timezone.utc) - timedelta(hours=1)
        factory = _make_session_factory(
            {
                hash_bearer_token(revoked_raw): (user_id, None, past, user_id),
                hash_bearer_token(expired_raw): (user_id, past, None, user_id),
            }
        )
        test_app = _build_test_app(factory)

        with TestClient(test_app) as client:
            r1 = client.post(
                "/mcp",
                json=_INIT_PAYLOAD,
                headers={**_MCP_HEADERS, "Authorization": f"Bearer {revoked_raw}"},
            )
            r2 = client.post(
                "/mcp",
                json=_INIT_PAYLOAD,
                headers={**_MCP_HEADERS, "Authorization": f"Bearer {expired_raw}"},
            )

        assert r1.status_code == 401
        assert r2.status_code == 401

    def test_db_error_returns_401_without_leaking_details(self) -> None:
        raw = _make_token()
        factory = _make_session_factory(
            {},
            raise_exc=RuntimeError("db password=SuperSecretPassword"),
        )
        test_app = _build_test_app(factory)

        with TestClient(test_app) as client:
            resp = client.post(
                "/mcp",
                json=_INIT_PAYLOAD,
                headers={**_MCP_HEADERS, "Authorization": f"Bearer {raw}"},
            )

        assert resp.status_code == 401
        assert "SuperSecretPassword" not in resp.text
        assert raw not in resp.text

    def test_different_users_cannot_share_mcp_session(self) -> None:
        token_a = _make_token()
        token_b = _make_token()
        user_a = "11111111-1111-4111-8111-111111111111"
        user_b = "22222222-2222-4222-8222-222222222222"
        factory = _make_session_factory(
            {
                hash_bearer_token(token_a): (user_a, None, None, user_a),
                hash_bearer_token(token_b): (user_b, None, None, user_b),
            }
        )
        test_app = _build_test_app(factory)

        with TestClient(test_app) as client:
            init_resp = client.post(
                "/mcp",
                json=_INIT_PAYLOAD,
                headers={**_MCP_HEADERS, "Authorization": f"Bearer {token_a}"},
            )
            assert init_resp.status_code == 200
            session_id = init_resp.headers["mcp-session-id"]

            # User B attempts to reuse User A's session ID.
            hijack_resp = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                headers={
                    **_MCP_HEADERS,
                    "Authorization": f"Bearer {token_b}",
                    "mcp-session-id": session_id,
                },
            )

        assert hijack_resp.status_code in (401, 403, 404)

    def test_main_app_preserves_health_and_mounts_mcp_auth_middleware(self) -> None:
        with TestClient(main_app, base_url="http://localhost") as client:
            health = client.get("/health")
            assert health.status_code == 200
            assert health.json() == {"status": "healthy", "service": "twiggy-genie"}

            unauth = client.post("/mcp", json=_INIT_PAYLOAD, headers=_MCP_HEADERS)
            assert unauth.status_code == 401

    def test_repeated_main_app_lifespan_cycles_work(self) -> None:
        for _ in range(2):
            with TestClient(main_app, base_url="http://localhost") as client:
                assert client.get("/health").status_code == 200
                eval_resp = client.post("/api/eval/token", json={})
                assert eval_resp.status_code == 422  # route is active & validating
                assert client.post("/mcp", json=_INIT_PAYLOAD, headers=_MCP_HEADERS).status_code == 401

    def test_mcp_proxy_returns_503_before_lifespan_initialization(self) -> None:
        proxy = _MCPAppProxy()
        uninitialized_app = FastAPI()
        uninitialized_app.mount("/", proxy)

        with TestClient(uninitialized_app) as client:
            resp = client.post("/mcp", json=_INIT_PAYLOAD, headers=_MCP_HEADERS)

        assert resp.status_code == 503
        assert resp.json() == {"detail": "MCP server is not initialized."}


# ---------------------------------------------------------------------------
# MCP_PUBLIC_URL validation
# ---------------------------------------------------------------------------

class TestMCPPublicUrlValidation:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("http://localhost:8000", "http://localhost:8000"),
            ("http://localhost:8000/", "http://localhost:8000"),
            ("https://api.twiggygenie.example", "https://api.twiggygenie.example"),
            ("https://api.twiggygenie.example/", "https://api.twiggygenie.example"),
            ("https://api.twiggygenie.example:8443/", "https://api.twiggygenie.example:8443"),
        ],
    )
    def test_accepts_valid_http_and_https_urls(self, raw: str, expected: str) -> None:
        assert validate_mcp_public_url(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "not-a-url",
            "ftp://example.com",
            "http:///no-host",
            "https://user:SuperSecret@example.com",
            "http://localhost:8000?foo=bar",
            "http://localhost:8000#section",
            "http://localhost:8000/mcp",
            "http://localhost:notaport",
        ],
    )
    def test_rejects_invalid_urls_without_leaking_credentials(self, raw: str) -> None:
        with pytest.raises(ValueError) as exc_info:
            validate_mcp_public_url(raw)
        assert "SuperSecret" not in str(exc_info.value)

    def test_create_mcp_server_validates_public_url_before_auth_settings(self) -> None:
        with pytest.raises(ValueError, match="path"):
            create_mcp_server(
                token_verifier=MCPTokenVerifier(session_factory=_make_session_factory({})),
                public_url="https://example.com/unexpected",
            )

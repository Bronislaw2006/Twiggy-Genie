from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.mcp.auth import MCPTokenVerifier
from app.mcp.server import create_mcp_server
from app.main import RouteAwareCORSMiddleware


_SECRET_A = "0123456789abcdef" * 4
_SECRET_B = "fedcba9876543210" * 4


def _production_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "DATABASE_URL": "postgresql://db-user:db-password@db.example/app",
        "APP_ENV": "production",
        "MCP_PUBLIC_URL": "https://mcp.example.com",
        "MCP_ALLOWED_HOSTS": ["mcp.example.com"],
        "MCP_ALLOWED_ORIGINS": ["https://client.example.com"],
        "ALLOWED_FRONTEND_ORIGIN": "https://twiggy.example.com",
        "COOKIE_NAME": "__Host-twiggy_session",
        "CSRF_SIGNING_KEY": _SECRET_A,
        "AUTH_RATE_LIMIT_KEY": _SECRET_B,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize("environment", ["prod", "Production", "prodution", ""])
def test_rejects_unknown_application_environment(environment: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, DATABASE_URL="sqlite://", APP_ENV=environment)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("CSRF_SIGNING_KEY", "replace_with_random_32_byte_or_longer_secret"),
        ("AUTH_RATE_LIMIT_KEY", "your_auth_rate_limit_key_here_123456789"),
        ("CSRF_SIGNING_KEY", "short"),
        ("AUTH_RATE_LIMIT_KEY", "x" * 64),
    ],
)
def test_rejects_placeholder_short_and_low_entropy_production_keys(
    field: str, value: str
) -> None:
    with pytest.raises(ValidationError) as error:
        _production_settings(**{field: value})
    assert value not in str(error.value)
    assert "db-password" not in str(error.value)


def test_production_signing_keys_must_be_independent() -> None:
    with pytest.raises(ValidationError, match="must be different") as error:
        _production_settings(AUTH_RATE_LIMIT_KEY=_SECRET_A)
    assert _SECRET_A not in str(error.value)


def test_valid_production_keys_and_explicit_hosts_are_accepted() -> None:
    configured = _production_settings()
    assert configured.APP_ENV == "production"
    assert configured.COOKIE_NAME.startswith("__Host-")
    assert configured.MCP_ALLOWED_HOSTS == ["mcp.example.com"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("MCP_ALLOWED_HOSTS", ["*"]),
        ("MCP_ALLOWED_HOSTS", ["*.example.com"]),
        ("MCP_ALLOWED_HOSTS", ["mcp.example.com:*"]),
        ("MCP_ALLOWED_HOSTS", ["localhost"]),
        ("MCP_ALLOWED_ORIGINS", ["*"]),
        ("MCP_ALLOWED_ORIGINS", ["https://*.example.com"]),
        ("MCP_ALLOWED_ORIGINS", ["http://client.example.com"]),
        ("MCP_ALLOWED_ORIGINS", ["https://localhost"]),
    ],
)
def test_rejects_unsafe_production_mcp_host_and_origin_patterns(
    field: str, value: list[str]
) -> None:
    with pytest.raises(ValidationError):
        _production_settings(**{field: value})


def test_rejects_production_cookie_without_host_prefix() -> None:
    with pytest.raises(ValidationError, match="__Host-"):
        _production_settings(COOKIE_NAME="twiggy_session")


def test_rejects_disabled_secure_cookies_in_production() -> None:
    with pytest.raises(ValidationError, match="Secure cookies"):
        _production_settings(COOKIE_SECURE_MODE="false")


def test_production_public_mcp_host_must_be_allowed() -> None:
    with pytest.raises(ValidationError, match="MCP_PUBLIC_URL host"):
        _production_settings(MCP_ALLOWED_HOSTS=["other.example.com"])


def test_production_default_https_port_is_normalized_for_host_matching() -> None:
    configured = _production_settings(
        MCP_PUBLIC_URL="https://mcp.example.com:443",
        MCP_ALLOWED_HOSTS=["mcp.example.com:443"],
    )
    assert configured.MCP_ALLOWED_HOSTS == ["mcp.example.com"]


def test_production_nondefault_port_must_match_exactly() -> None:
    configured = _production_settings(
        MCP_PUBLIC_URL="https://mcp.example.com:8443",
        MCP_ALLOWED_HOSTS=["mcp.example.com:8443"],
    )
    assert configured.MCP_ALLOWED_HOSTS == ["mcp.example.com:8443"]
    with pytest.raises(ValidationError, match="MCP_PUBLIC_URL host"):
        _production_settings(
            MCP_PUBLIC_URL="https://mcp.example.com:8443",
            MCP_ALLOWED_HOSTS=["mcp.example.com"],
        )


def test_production_ipv6_public_host_is_matched_with_brackets_and_port() -> None:
    configured = _production_settings(
        MCP_PUBLIC_URL="https://[2001:db8::1]:8443",
        MCP_ALLOWED_HOSTS=["[2001:DB8::1]:8443"],
    )
    assert configured.MCP_ALLOWED_HOSTS == ["[2001:db8::1]:8443"]


def test_accepts_localhost_development_host_and_origin_patterns() -> None:
    configured = Settings(
        _env_file=None,
        DATABASE_URL="sqlite://",
        MCP_PUBLIC_URL="http://localhost:8000",
        MCP_ALLOWED_HOSTS=[
            "localhost",
            "localhost:*",
            "127.0.0.1",
            "127.0.0.1:*",
        ],
        MCP_ALLOWED_ORIGINS=[
            "http://localhost:*",
            "http://127.0.0.1:*",
        ],
    )
    assert configured.APP_ENV == "development"

    default_port = Settings(
        _env_file=None,
        DATABASE_URL="sqlite://",
        MCP_PUBLIC_URL="http://localhost:80",
        MCP_ALLOWED_HOSTS=["localhost:80"],
        MCP_ALLOWED_ORIGINS=["http://localhost:80"],
    )
    assert default_port.MCP_ALLOWED_HOSTS == ["localhost"]
    assert default_port.MCP_ALLOWED_ORIGINS == ["http://localhost"]


def test_mcp_server_keeps_dns_rebinding_protection_enabled() -> None:
    server = create_mcp_server(
        token_verifier=MCPTokenVerifier(session_factory=lambda: None),
        public_url="https://mcp.example.com",
        allowed_hosts=["mcp.example.com"],
        allowed_origins=["https://client.example.com"],
    )
    assert server.settings.transport_security.enable_dns_rebinding_protection is True


def test_production_session_cookie_has_required_host_only_attributes() -> None:
    from app.api.auth import _clear_session_cookie, _set_session_cookie

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_NAME", "__Host-twiggy_session"),
        patch.object(settings, "COOKIE_SECURE_MODE", "auto"),
    ):
        response = Response()
        _set_session_cookie(
            response,
            "a" * 64,
            datetime.now(timezone.utc) + timedelta(hours=1),
        )
        set_cookie = response.headers["set-cookie"]
        assert "__Host-twiggy_session=" in set_cookie
        assert "secure" in set_cookie.lower()
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()
        assert "path=/" in set_cookie.lower()
        assert "domain=" not in set_cookie.lower()

        cleared = Response()
        _clear_session_cookie(cleared)
        clear_cookie = cleared.headers["set-cookie"]
        assert "secure" in clear_cookie.lower()
        assert "path=/" in clear_cookie.lower()
        assert "domain=" not in clear_cookie.lower()


def test_website_and_mcp_cors_policies_are_separate() -> None:
    downstream = FastAPI()

    @downstream.post("/api/auth/login")
    async def website_login() -> dict[str, bool]:
        return {"ok": True}

    @downstream.post("/mcp")
    async def mcp_endpoint() -> Response:
        return Response(
            status_code=200,
            headers={"Mcp-Session-Id": "session-id"},
        )

    cors_app = RouteAwareCORSMiddleware(
        downstream,
        website_origin="https://twiggy.example.com",
        mcp_origins=["https://mcp-client.example.com"],
    )
    with TestClient(cors_app) as client:
        website_preflight = client.options(
            "/api/auth/login",
            headers={
                "Origin": "https://twiggy.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-csrf-token",
            },
        )
        mcp_preflight = client.options(
            "/mcp",
            headers={
                "Origin": "https://mcp-client.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    "authorization,content-type,mcp-protocol-version"
                ),
            },
        )
        mcp_api_preflight = client.options(
            "/api/auth/login",
            headers={
                "Origin": "https://mcp-client.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        mcp_response = client.post(
            "/mcp",
            headers={
                "Origin": "https://mcp-client.example.com",
                "Content-Type": "application/json",
            },
        )
        slash_redirect = client.post(
            "/mcp/",
            json={},
            headers={
                "Origin": "https://mcp-client.example.com",
                "Content-Type": "application/json",
            },
            follow_redirects=False,
        )
        nested_mcp_preflight = client.options(
            "/mcp/child",
            headers={
                "Origin": "https://mcp-client.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

    assert website_preflight.status_code == 200
    assert (
        website_preflight.headers["access-control-allow-origin"]
        == "https://twiggy.example.com"
    )
    assert website_preflight.headers["access-control-allow-credentials"] == "true"
    assert mcp_preflight.status_code == 200
    assert (
        mcp_preflight.headers["access-control-allow-origin"]
        == "https://mcp-client.example.com"
    )
    assert "access-control-allow-credentials" not in mcp_preflight.headers
    assert mcp_api_preflight.status_code == 400
    assert "access-control-allow-origin" not in mcp_api_preflight.headers
    assert mcp_response.headers["access-control-allow-origin"] == (
        "https://mcp-client.example.com"
    )
    assert "mcp-session-id" in (
        mcp_response.headers["access-control-expose-headers"].lower()
    )
    assert slash_redirect.status_code == 307
    assert slash_redirect.headers["location"].endswith("/mcp")
    assert slash_redirect.headers["access-control-allow-origin"] == (
        "https://mcp-client.example.com"
    )
    assert nested_mcp_preflight.status_code == 400
    assert "access-control-allow-origin" not in nested_mcp_preflight.headers


def test_website_origin_does_not_automatically_enable_mcp_cors() -> None:
    downstream = FastAPI()
    cors_app = RouteAwareCORSMiddleware(
        downstream,
        website_origin="https://twiggy.example.com",
        mcp_origins=["https://mcp-client.example.com"],
    )
    with TestClient(cors_app) as client:
        response = client.options(
            "/mcp",
            headers={
                "Origin": "https://twiggy.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization",
            },
        )
    assert response.status_code == 400

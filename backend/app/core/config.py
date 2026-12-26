import ipaddress
import math
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve the project-root .env regardless of where the process is started from.
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


def _is_local_hostname(hostname: str) -> bool:
    if hostname.lower() == "localhost" or hostname.lower().endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def _format_host(hostname: str, port: int | None, scheme: str) -> str:
    normalized_hostname = hostname.lower()
    if ":" in normalized_hostname:
        normalized_hostname = f"[{normalized_hostname}]"
    default_port = {"http": 80, "https": 443}.get(scheme)
    if port is not None and port != default_port:
        return f"{normalized_hostname}:{port}"
    return normalized_hostname


def _normalize_host_pattern(value: str, scheme: str) -> str:
    wildcard_port = value.endswith(":*")
    host_value = value[:-2] if wildcard_port else value
    parsed = urlsplit(f"//{host_value}")
    normalized = _format_host(parsed.hostname or "", parsed.port, scheme)
    return f"{normalized}:*" if wildcard_port else normalized


def _normalize_mcp_origin(value: str) -> str:
    wildcard_port = value.endswith(":*")
    origin_value = value[:-2] if wildcard_port else value
    parsed = urlsplit(origin_value)
    normalized_host = _format_host(parsed.hostname or "", parsed.port, parsed.scheme)
    normalized = f"{parsed.scheme}://{normalized_host}"
    return f"{normalized}:*" if wildcard_port else normalized


def _validate_host_pattern(value: str, *, production: bool) -> None:
    if not value or value != value.strip() or any(ch.isspace() for ch in value):
        raise ValueError("MCP_ALLOWED_HOSTS contains an invalid host pattern")

    wildcard_port = value.endswith(":*")
    if "*" in value and (not wildcard_port or production):
        raise ValueError("MCP_ALLOWED_HOSTS contains an unsafe wildcard")

    host_value = value[:-2] if wildcard_port else value
    parsed = urlsplit(f"//{host_value}")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.netloc.endswith(":")
    ):
        raise ValueError("MCP_ALLOWED_HOSTS contains an invalid host pattern")

    hostname = parsed.hostname
    if production and _is_local_hostname(hostname):
        raise ValueError(
            "MCP_ALLOWED_HOSTS must not contain loopback hosts in production"
        )
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        try:
            ascii_hostname = hostname.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValueError("MCP_ALLOWED_HOSTS contains an invalid hostname") from exc
        if any(
            not label
            or len(label) > 63
            or re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
            is None
            for label in ascii_hostname.rstrip(".").split(".")
        ):
            raise ValueError("MCP_ALLOWED_HOSTS contains an invalid hostname")

    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("MCP_ALLOWED_HOSTS contains an invalid port") from exc


def _validate_mcp_origin(value: str, *, production: bool) -> None:
    if not value or value != value.strip() or any(ch.isspace() for ch in value):
        raise ValueError("MCP_ALLOWED_ORIGINS contains an invalid origin")

    wildcard_port = value.endswith(":*")
    if "*" in value and not wildcard_port:
        raise ValueError("MCP_ALLOWED_ORIGINS contains an unsafe wildcard")
    if wildcard_port and production:
        raise ValueError("MCP_ALLOWED_ORIGINS wildcards are not allowed in production")

    origin_value = value[:-2] if wildcard_port else value
    parsed = urlsplit(origin_value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.netloc.endswith(":")
    ):
        raise ValueError("MCP_ALLOWED_ORIGINS must contain absolute origins")

    _validate_host_pattern(parsed.netloc, production=production)
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("MCP_ALLOWED_ORIGINS contains an invalid port") from exc

    if wildcard_port:
        hostname = parsed.hostname
        local_host = _is_local_hostname(hostname)
        if parsed.scheme != "http" or not local_host:
            raise ValueError(
                "MCP_ALLOWED_ORIGINS port wildcards are limited to localhost development"
            )

    if production and parsed.scheme != "https":
        raise ValueError("MCP_ALLOWED_ORIGINS must use HTTPS in production")
    if production and _is_local_hostname(parsed.hostname):
        raise ValueError(
            "MCP_ALLOWED_ORIGINS must not contain loopback hosts in production"
        )


def _secret_has_sufficient_entropy(value: str) -> bool:
    if len(value) < 32 or value != value.strip():
        return False
    lowered = value.lower()
    placeholders = (
        "development-only",
        "replace",
        "placeholder",
        "your_",
        "example",
        "change-me",
        "changeme",
        "password",
        "random_32_byte",
    )
    if any(marker in lowered for marker in placeholders):
        return False
    counts = [value.count(char) for char in set(value)]
    entropy = -sum(
        (count / len(value)) * math.log2(count / len(value)) for count in counts
    )
    return len(counts) >= 10 and entropy >= 3.0


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        # Extra fields in .env are ignored; this avoids failures when
        # variables unrelated to this module are present.
        extra="ignore",
    )

    DATABASE_URL: str = Field(repr=False)
    APP_ENV: Literal["development", "staging", "production"] = "development"
    MCP_PUBLIC_URL: str = "http://localhost:8000"
    MCP_ALLOWED_HOSTS: list[str] = [
        "localhost",
        "localhost:*",
        "127.0.0.1",
        "127.0.0.1:*",
    ]
    MCP_ALLOWED_ORIGINS: list[str] = []
    SESSION_LIFETIME_SECONDS: int = Field(default=43200, ge=300, le=2592000)
    COOKIE_SECURE_MODE: str = "auto"
    COOKIE_NAME: str = "twiggy_session"
    ALLOWED_FRONTEND_ORIGIN: str = "http://localhost:3000"
    CSRF_SIGNING_KEY: str = Field(
        default="development-only-csrf-signing-key",
        repr=False,
    )
    PASSWORD_MIN_LENGTH: int = Field(default=8, ge=8, le=128)
    PASSWORD_MAX_LENGTH: int = Field(default=128, ge=32, le=256)
    AUTH_RATE_LIMIT_KEY: str = Field(
        default="development-only-change-before-production",
        repr=False,
    )
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=900, ge=60, le=86400)
    AUTH_RATE_LIMIT_REGISTER: int = Field(default=5, ge=1, le=100)
    AUTH_RATE_LIMIT_LOGIN: int = Field(default=10, ge=1, le=100)
    AUTH_RATE_LIMIT_PAIR_CREATE: int = Field(default=5, ge=1, le=100)
    AUTH_RATE_LIMIT_PAIR_REDEEM: int = Field(default=10, ge=1, le=100)
    AUTH_RATE_LIMIT_TOKEN_CREATE: int = Field(default=5, ge=1, le=100)
    SESSION_LAST_SEEN_INTERVAL_SECONDS: int = Field(default=300, ge=30, le=3600)
    GEMINI_API_KEY: str = Field(default="", repr=False)
    GEMINI_MODEL: str = "gemini-2.5-flash"

    @model_validator(mode="after")
    def validate_auth_settings(self) -> "Settings":
        production = self.APP_ENV == "production"
        if self.COOKIE_SECURE_MODE.lower() not in {"auto", "true", "false"}:
            raise ValueError("COOKIE_SECURE_MODE must be auto, true, or false")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self.COOKIE_NAME):
            raise ValueError("COOKIE_NAME contains unsupported characters")
        if self.PASSWORD_MIN_LENGTH > self.PASSWORD_MAX_LENGTH:
            raise ValueError("PASSWORD_MIN_LENGTH cannot exceed PASSWORD_MAX_LENGTH")

        origin = urlsplit(self.ALLOWED_FRONTEND_ORIGIN)
        if (
            origin.scheme not in {"http", "https"}
            or not origin.hostname
            or origin.username is not None
            or origin.password is not None
            or origin.path not in {"", "/"}
            or origin.query
            or origin.fragment
        ):
            raise ValueError("ALLOWED_FRONTEND_ORIGIN must be an absolute origin")
        if not self.MCP_ALLOWED_HOSTS:
            raise ValueError("MCP_ALLOWED_HOSTS must contain at least one host")
        for host in self.MCP_ALLOWED_HOSTS:
            _validate_host_pattern(host, production=production)
        for mcp_origin in self.MCP_ALLOWED_ORIGINS:
            _validate_mcp_origin(mcp_origin, production=production)

        public_url = urlsplit(self.MCP_PUBLIC_URL)
        if (
            public_url.scheme not in {"http", "https"}
            or not public_url.hostname
            or public_url.username is not None
            or public_url.password is not None
            or public_url.path not in {"", "/"}
            or public_url.query
            or public_url.fragment
        ):
            raise ValueError("MCP_PUBLIC_URL must be an absolute HTTP(S) URL origin")
        try:
            public_url.port
        except ValueError as exc:
            raise ValueError("MCP_PUBLIC_URL contains an invalid port") from exc
        self.MCP_ALLOWED_HOSTS = list(
            dict.fromkeys(
                _normalize_host_pattern(host, public_url.scheme)
                for host in self.MCP_ALLOWED_HOSTS
            )
        )
        self.MCP_ALLOWED_ORIGINS = list(
            dict.fromkeys(
                _normalize_mcp_origin(origin) for origin in self.MCP_ALLOWED_ORIGINS
            )
        )

        if production:
            if self.COOKIE_SECURE_MODE.lower() == "false":
                raise ValueError("Secure cookies cannot be disabled in production")
            if not self.COOKIE_NAME.startswith("__Host-"):
                raise ValueError("COOKIE_NAME must use the __Host- prefix in production")
            if origin.scheme != "https":
                raise ValueError("Production frontend origin must use HTTPS")
            if public_url.scheme != "https":
                raise ValueError("MCP_PUBLIC_URL must use HTTPS in production")
            if _is_local_hostname(public_url.hostname):
                raise ValueError(
                    "MCP_PUBLIC_URL must not use a loopback host in production"
                )
            expected_host = _format_host(
                public_url.hostname,
                public_url.port,
                public_url.scheme,
            )
            allowed_hosts = {host.lower() for host in self.MCP_ALLOWED_HOSTS}
            if expected_host not in allowed_hosts:
                raise ValueError(
                    "MCP_ALLOWED_HOSTS must include the MCP_PUBLIC_URL host in production"
                )
            if not _secret_has_sufficient_entropy(self.CSRF_SIGNING_KEY):
                raise ValueError(
                    "CSRF_SIGNING_KEY must be an independent, high-entropy secret "
                    "of at least 32 characters in production"
                )
            if not _secret_has_sufficient_entropy(self.AUTH_RATE_LIMIT_KEY):
                raise ValueError(
                    "AUTH_RATE_LIMIT_KEY must be an independent, high-entropy secret "
                    "of at least 32 characters in production"
                )
            if self.CSRF_SIGNING_KEY == self.AUTH_RATE_LIMIT_KEY:
                raise ValueError(
                    "CSRF_SIGNING_KEY and AUTH_RATE_LIMIT_KEY must be different"
                )
        return self


# Single shared instance. Import this throughout the application.
settings = Settings()

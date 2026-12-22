from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve the project-root .env regardless of where the process is started from.
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        # Extra fields in .env are ignored; this avoids failures when
        # variables unrelated to this module are present.
        extra="ignore",
    )

    DATABASE_URL: str
    APP_ENV: str = "development"
    MCP_PUBLIC_URL: str = "http://localhost:8000"
    MCP_ALLOWED_HOSTS: list[str] = [
        "localhost",
        "localhost:*",
        "127.0.0.1",
        "127.0.0.1:*",
    ]
    MCP_ALLOWED_ORIGINS: list[str] = []


# Single shared instance. Import this throughout the application.
settings = Settings()

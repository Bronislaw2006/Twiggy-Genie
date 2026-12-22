"""Unit tests for the database session and connectivity helpers.

No live database connection is required.  Engine-level calls are patched
at the boundary where SQLAlchemy would actually open a socket.
"""
from collections.abc import Generator
from unittest.mock import MagicMock, patch

import pytest

from app.db.session import _normalise_url, check_db_connectivity, get_db


# ── URL normalisation ──────────────────────────────────────────────────────────

class TestNormaliseUrl:
    def test_postgresql_prefix_is_rewritten(self) -> None:
        url = "postgresql://user:pass@host:5432/db"
        assert _normalise_url(url) == "postgresql+psycopg://user:pass@host:5432/db"

    def test_postgres_shorthand_is_rewritten(self) -> None:
        url = "postgres://user:pass@host:5432/db"
        assert _normalise_url(url) == "postgresql+psycopg://user:pass@host:5432/db"

    def test_already_correct_driver_is_unchanged(self) -> None:
        url = "postgresql+psycopg://user:pass@host:5432/db"
        assert _normalise_url(url) == url

    def test_other_schemes_are_unchanged(self) -> None:
        url = "sqlite:///./test.db"
        assert _normalise_url(url) == url


# ── check_db_connectivity ──────────────────────────────────────────────────────

class TestCheckDbConnectivity:
    def test_returns_ok_when_select_1_succeeds(self) -> None:
        mock_conn = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__ = MagicMock(return_value=mock_conn)
        mock_ctx.__exit__ = MagicMock(return_value=False)

        with patch("app.db.session._engine") as mock_engine:
            mock_engine.connect.return_value = mock_ctx
            result = check_db_connectivity()

        assert result == {"database": "ok"}

    def test_returns_unavailable_when_connection_fails(self) -> None:
        with patch("app.db.session._engine") as mock_engine:
            mock_engine.connect.side_effect = Exception("connection refused")
            result = check_db_connectivity()

        assert result == {"database": "unavailable"}

    def test_credentials_not_in_unavailable_result(self) -> None:
        with patch("app.db.session._engine") as mock_engine:
            mock_engine.connect.side_effect = Exception("postgresql+psycopg://user:secret@host/db")
            result = check_db_connectivity()

        assert "secret" not in str(result)
        assert "psycopg" not in str(result)


# ── get_db ─────────────────────────────────────────────────────────────────────

class TestGetDb:
    def test_yields_a_session(self) -> None:
        mock_session = MagicMock()

        with patch("app.db.session._SessionLocal", return_value=mock_session):
            gen: Generator = get_db()
            session = next(gen)

        assert session is mock_session

    def test_session_is_closed_after_use(self) -> None:
        mock_session = MagicMock()

        with patch("app.db.session._SessionLocal", return_value=mock_session):
            gen: Generator = get_db()
            next(gen)
            with pytest.raises(StopIteration):
                next(gen)

        mock_session.close.assert_called_once()

    def test_session_is_closed_even_if_caller_raises(self) -> None:
        mock_session = MagicMock()

        with patch("app.db.session._SessionLocal", return_value=mock_session):
            gen: Generator = get_db()
            next(gen)
            # gen.throw() re-raises the exception after the finally block runs.
            with pytest.raises(RuntimeError, match="boom"):
                gen.throw(RuntimeError("boom"))

        mock_session.close.assert_called_once()

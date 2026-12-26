"""Evaluation authentication service.

Creates a temporary User and an associated MCP bearer token in a single
transaction.  Returns the plaintext token exactly once; only its SHA-256
hash is stored in the database.
"""
import hashlib
import secrets
import uuid

from sqlalchemy.orm import Session

from app.models.mcp_token import MCPToken
from app.models.user import User
from app.schemas.eval import EvalTokenRequest

# 32 bytes = 256 bits of entropy, hex-encoded to 64 printable characters.
_TOKEN_BYTES = 32


def create_eval_token(request: EvalTokenRequest, db: Session) -> str:
    """Persist a new User + MCPToken and return the plaintext bearer token.

    The plaintext token is generated here, returned to the caller, and then
    discarded — it is never written to the database or any log.

    Raises any SQLAlchemy exception as-is so the router can roll back and
    return an appropriate HTTP error.
    """
    # Generate IDs in Python so we can reference them without a flush.
    user_id = str(uuid.uuid4())
    token_id = str(uuid.uuid4())

    # Generate token before touching the DB so a secrets failure cannot
    # leave a half-written transaction.
    plaintext_token = secrets.token_hex(_TOKEN_BYTES)
    token_hash = hashlib.sha256(plaintext_token.encode()).hexdigest()

    user = User(
        id=user_id,
        diet=request.diet,
        allergens=request.allergens,
        city=request.city,
        default_budget=request.budget,
    )
    mcp_token = MCPToken(
        id=token_id,
        user_id=user_id,
        token_hash=token_hash,
        token_purpose="evaluation",
    )

    try:
        db.add(user)
        db.add(mcp_token)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return plaintext_token

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.schemas.eval import EvalTokenRequest, EvalTokenResponse
from app.services.eval_auth import create_eval_token

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post(
    "/token",
    response_model=EvalTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Issue an evaluation MCP bearer token",
    description=(
        "Creates a temporary user profile and returns a single-use opaque "
        "bearer token for MCP evaluation. The plaintext token is returned "
        "exactly once and never stored."
    ),
)
def issue_eval_token(
    request: EvalTokenRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> EvalTokenResponse:
    if settings.APP_ENV == "production":
        raise HTTPException(status_code=404, detail="Not found.")
    try:
        plaintext_token = create_eval_token(request, db)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Token creation failed.",
        )
    response.headers["Cache-Control"] = "no-store"
    return EvalTokenResponse(token=plaintext_token)

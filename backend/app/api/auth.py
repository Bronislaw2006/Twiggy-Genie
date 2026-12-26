"""Website registration, sessions, CSRF protection, and account pairing."""
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.mcp.auth import MCPTokenVerifier
from app.models.web_account import WebAccount
from app.models.web_session import WebSession
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    MCPTokenCreateRequest,
    MCPTokenCreateResponse,
    MCPTokenListResponse,
    MCPTokenMetadata,
    UnlinkAccountRequest,
    PairingCodeRequest,
    PairingCodeResponse,
    RegisterRequest,
    RegisterResponse,
    WebAccountResponse,
)
from app.services.auth import (
    AuthenticationError,
    DuplicateEmailError,
    authenticate_web_account,
    register_web_account,
)
from app.services.pairing import (
    AccountAlreadyLinked,
    InactiveMCPToken,
    InvalidPairingCode,
    PairingCodeUsed,
    create_pairing_code as create_pairing_code_service,
    redeem_pairing_code,
)
from app.services.mcp_tokens import (
    MCPTokenAccountNotFound,
    MCPTokenNotFound,
    MCPTokenProfileNotAllowed,
    MCPTokenProfileRequired,
    create_website_mcp_token,
    list_website_mcp_tokens,
    revoke_website_mcp_token,
)
from app.services.rate_limiting import (
    RateLimitExceeded,
    RateLimitUnavailable,
    enforce_rate_limit,
)
from app.services.web_sessions import (
    create_web_session,
    csrf_token_for_session,
    hash_session_token,
    is_valid_session_token,
    verify_csrf_token,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])
_bearer = HTTPBearer(auto_error=False)


def _cookie_secure() -> bool:
    if settings.APP_ENV.lower() == "production":
        return True
    mode = settings.COOKIE_SECURE_MODE.lower()
    if mode in {"true", "false"}:
        return mode == "true"
    return False


def _cookie_name() -> str:
    name = settings.COOKIE_NAME
    if settings.APP_ENV.lower() == "production" and not name.startswith("__Host-"):
        return "__Host-" + name
    return name


def _set_session_cookie(response: Response, raw_token: str, expires_at: datetime) -> None:
    lifetime = max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds()))
    response.set_cookie(
        key=_cookie_name(),
        value=raw_token,
        max_age=lifetime,
        httponly=True,
        secure=_cookie_secure(),
        samesite="lax",
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=_cookie_name(),
        httponly=True,
        secure=_cookie_secure(),
        samesite="lax",
        path="/",
    )


def _account_response(account: WebAccount) -> WebAccountResponse:
    return WebAccountResponse(
        id=str(account.id),
        email=account.email,
        linked=account.user_id is not None,
    )


def _trusted_origin(request: Request) -> bool:
    allowed = settings.ALLOWED_FRONTEND_ORIGIN
    if not allowed:
        return False
    origin = request.headers.get("origin")
    if origin is None:
        referer = request.headers.get("referer")
        if referer is None:
            return False
        parsed_referer = urlsplit(referer)
        if not parsed_referer.scheme or not parsed_referer.netloc:
            return False
        origin = f"{parsed_referer.scheme}://{parsed_referer.netloc}"
    if origin == "null":
        return False
    try:
        actual = urlsplit(origin)
        expected = urlsplit(allowed)
        return (
            actual.scheme in {"http", "https"}
            and actual.hostname is not None
            and actual.username is None
            and actual.password is None
            and actual.path in {"", "/"}
            and not actual.query
            and not actual.fragment
            and (actual.scheme.lower(), actual.netloc.lower())
            == (expected.scheme.lower(), expected.netloc.lower())
        )
    except ValueError:
        return False


def require_trusted_origin(request: Request) -> None:
    if not _trusted_origin(request):
        raise HTTPException(status_code=403, detail="Untrusted browser origin.")


def _rate_limit(
    db: Session,
    request: Request,
    *,
    action: str,
    maximum: int,
    identity: str = "",
) -> None:
    source_ip = request.client.host if request.client is not None else "unknown"
    source = f"{source_ip}:{identity}"
    try:
        enforce_rate_limit(
            db,
            action=action,
            source=source,
            maximum=maximum,
        )
    except RateLimitExceeded:
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    except RateLimitUnavailable:
        raise HTTPException(status_code=503, detail="Authentication is temporarily unavailable.")


def _load_web_identity(request: Request, db: Session) -> tuple[WebSession, WebAccount]:
    raw_token = request.cookies.get(_cookie_name())
    if raw_token is None or not is_valid_session_token(raw_token):
        raise HTTPException(status_code=401, detail="Authentication required.")
    try:
        web_session = db.execute(
            select(WebSession).where(
                WebSession.token_hash == hash_session_token(raw_token)
            )
        ).scalar_one_or_none()
        if web_session is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        now = datetime.now(timezone.utc)
        expires_at = web_session.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if web_session.revoked_at is not None or expires_at <= now:
            raise HTTPException(status_code=401, detail="Authentication required.")
        account = db.execute(
            select(WebAccount).where(WebAccount.id == web_session.web_account_id)
        ).scalar_one_or_none()
        if account is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        last_seen = web_session.last_seen_at
        if last_seen is None:
            should_update = True
        else:
            if last_seen.tzinfo is None:
                last_seen = last_seen.replace(tzinfo=timezone.utc)
            should_update = (
                now - last_seen
            ).total_seconds() >= settings.SESSION_LAST_SEEN_INTERVAL_SECONDS
        if should_update:
            web_session.last_seen_at = now
            db.commit()
        return web_session, account
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Authentication could not be completed.")


def get_current_web_account(
    request: Request,
    db: Session = Depends(get_db),
) -> WebAccount:
    return _load_web_identity(request, db)[1]


def require_browser_csrf(
    request: Request,
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    db: Session = Depends(get_db),
) -> tuple[WebSession, WebAccount]:
    require_trusted_origin(request)
    if x_csrf_token is None:
        raise HTTPException(status_code=403, detail="CSRF validation failed.")
    web_session, account = _load_web_identity(request, db)
    if not verify_csrf_token(x_csrf_token, web_session.id):
        raise HTTPException(status_code=403, detail="CSRF validation failed.")
    return web_session, account


def _enforce_password_policy(password: str, *, registration: bool) -> None:
    if len(password) > settings.PASSWORD_MAX_LENGTH or (
        registration and len(password) < settings.PASSWORD_MIN_LENGTH
    ):
        raise HTTPException(status_code=422, detail="Password does not meet the configured length policy.")


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=RegisterResponse,
)
def register(
    request: Request,
    payload: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> RegisterResponse:
    response.headers["Cache-Control"] = "no-store"
    require_trusted_origin(request)
    _enforce_password_policy(payload.password, registration=True)
    _rate_limit(
        db,
        request,
        action="register",
        maximum=settings.AUTH_RATE_LIMIT_REGISTER,
    )
    try:
        account = register_web_account(db, payload.email, payload.password)
    except DuplicateEmailError:
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists.",
        )
    except Exception:
        raise HTTPException(status_code=500, detail="Registration could not be completed.")
    return RegisterResponse(account=_account_response(account))


@router.post("/login", response_model=LoginResponse)
def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> LoginResponse:
    response.headers["Cache-Control"] = "no-store"
    require_trusted_origin(request)
    _enforce_password_policy(payload.password, registration=False)
    _rate_limit(
        db,
        request,
        action="login",
        maximum=settings.AUTH_RATE_LIMIT_LOGIN,
    )
    _rate_limit(
        db,
        request,
        action="login-email",
        maximum=settings.AUTH_RATE_LIMIT_LOGIN,
        identity=payload.email.lower(),
    )
    try:
        account = authenticate_web_account(db, payload.email, payload.password)
    except AuthenticationError:
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    except Exception:
        raise HTTPException(status_code=500, detail="Login could not be completed.")

    try:
        old_token = request.cookies.get(_cookie_name())
        if old_token and is_valid_session_token(old_token):
            old_session = db.execute(
                select(WebSession)
                .where(WebSession.token_hash == hash_session_token(old_token))
                .with_for_update()
            ).scalar_one_or_none()
            if old_session is not None and old_session.revoked_at is None:
                old_session.revoked_at = datetime.now(timezone.utc)
        raw_token, web_session = create_web_session(db, str(account.id))
        db.commit()
        db.refresh(web_session)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Login could not be completed.")
    _set_session_cookie(response, raw_token, web_session.expires_at)
    return LoginResponse(account=_account_response(account))


@router.get("/csrf")
def csrf_token(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_trusted_origin(request)
    web_session, _account = _load_web_identity(request, db)
    stable_token = csrf_token_for_session(str(web_session.id))
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": stable_token}


@router.post("/logout")
def logout(
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    web_session, _account = identity
    try:
        locked = db.execute(
            select(WebSession)
            .where(WebSession.id == web_session.id)
            .with_for_update()
        ).scalar_one_or_none()
        if locked is not None and locked.revoked_at is None:
            locked.revoked_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Logout could not be completed.")
    _clear_session_cookie(response)
    return {"logged_out": True}


@router.delete("/link")
def unlink_account(
    payload: UnlinkAccountRequest,
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    if not payload.confirm:
        raise HTTPException(
            status_code=422,
            detail="Explicit confirmation is required to unlink this account.",
        )
    web_session, account = identity
    try:
        locked_account = db.execute(
            select(WebAccount)
            .where(WebAccount.id == account.id)
            .with_for_update()
        ).scalar_one_or_none()
        if locked_account is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        already_unlinked = locked_account.user_id is None
        if not already_unlinked:
            locked_account.user_id = None
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Account could not be unlinked.")
    response.headers["Cache-Control"] = "no-store"
    return {"linked": False, "already_unlinked": already_unlinked}


@router.get("/me", response_model=WebAccountResponse)
def me(
    response: Response,
    account: WebAccount = Depends(get_current_web_account),
) -> WebAccountResponse:
    response.headers["Cache-Control"] = "no-store"
    return _account_response(account)


@router.get("/mcp-tokens", response_model=MCPTokenListResponse)
def list_mcp_tokens(
    response: Response,
    account: WebAccount = Depends(get_current_web_account),
    db: Session = Depends(get_db),
) -> MCPTokenListResponse:
    response.headers["Cache-Control"] = "no-store"
    try:
        tokens = list_website_mcp_tokens(db, user_id=account.user_id)
        return MCPTokenListResponse(
            tokens=[MCPTokenMetadata.model_validate(token) for token in tokens]
        )
    except Exception as exc:
        db.rollback()
        logger.warning(
            "website_mcp_token_listing_failed error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="MCP tokens could not be loaded.",
        ) from None


@router.post(
    "/mcp-tokens",
    response_model=MCPTokenCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_mcp_token(
    payload: MCPTokenCreateRequest,
    request: Request,
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
    db: Session = Depends(get_db),
) -> MCPTokenCreateResponse:
    response.headers["Cache-Control"] = "no-store"
    _web_session, account = identity
    _rate_limit(
        db,
        request,
        action="mcp-token-create-ip",
        maximum=settings.AUTH_RATE_LIMIT_TOKEN_CREATE,
    )
    _rate_limit(
        db,
        request,
        action="mcp-token-create-account",
        maximum=settings.AUTH_RATE_LIMIT_TOKEN_CREATE,
        identity=str(account.id),
    )
    try:
        created = create_website_mcp_token(
            db,
            web_account_id=str(account.id),
            profile=payload.profile,
        )
    except MCPTokenProfileRequired:
        raise HTTPException(
            status_code=422,
            detail="A shopping profile is required to create your MCP identity.",
        ) from None
    except MCPTokenProfileNotAllowed:
        raise HTTPException(
            status_code=422,
            detail="A profile can only be provided when creating your MCP identity.",
        ) from None
    except MCPTokenAccountNotFound:
        raise HTTPException(status_code=404, detail="Account not found.") from None
    except Exception as exc:
        db.rollback()
        logger.warning(
            "website_mcp_token_creation_failed error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="MCP token could not be created.",
        ) from None

    return MCPTokenCreateResponse(
        id=str(created.token.id),
        created_at=created.token.created_at,
        expires_at=created.token.expires_at,
        revoked_at=created.token.revoked_at,
        token=created.plaintext,
    )


@router.delete(
    "/mcp-tokens/{token_id}",
    response_model=MCPTokenMetadata,
)
def revoke_mcp_token(
    token_id: str,
    request: Request,
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
    db: Session = Depends(get_db),
) -> MCPTokenMetadata:
    response.headers["Cache-Control"] = "no-store"
    _web_session, account = identity
    _rate_limit(
        db,
        request,
        action="mcp-token-revoke",
        maximum=settings.AUTH_RATE_LIMIT_TOKEN_CREATE,
        identity=str(account.id),
    )
    if account.user_id is None:
        raise HTTPException(status_code=404, detail="MCP token not found.")
    try:
        token = revoke_website_mcp_token(
            db,
            user_id=str(account.user_id),
            token_id=token_id,
        )
    except MCPTokenNotFound:
        raise HTTPException(status_code=404, detail="MCP token not found.") from None
    except Exception as exc:
        db.rollback()
        logger.warning(
            "website_mcp_token_revocation_failed error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="MCP token could not be revoked.",
        ) from None
    return MCPTokenMetadata.model_validate(token)


async def get_verified_mcp_identity(
    request: Request,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> tuple[str, str]:
    _rate_limit(
        db,
        request,
        action="pair-create-ip",
        maximum=settings.AUTH_RATE_LIMIT_PAIR_CREATE,
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="MCP authentication required.")
    verifier = MCPTokenVerifier()
    access_token = await verifier.verify_token(credentials.credentials)
    if access_token is None or not access_token.subject:
        raise HTTPException(status_code=401, detail="MCP authentication required.")
    return credentials.credentials, access_token.subject


@router.post("/pairing-code", response_model=PairingCodeResponse)
def create_pairing_code(
    request: Request,
    response: Response,
    identity: tuple[str, str] = Depends(get_verified_mcp_identity),
    db: Session = Depends(get_db),
) -> PairingCodeResponse:
    raw_token, user_id = identity
    _rate_limit(
        db,
        request,
        action="pair-create",
        maximum=settings.AUTH_RATE_LIMIT_PAIR_CREATE,
        identity=user_id,
    )
    try:
        code = create_pairing_code_service(
            db,
            raw_mcp_token=raw_token,
            authenticated_user_id=user_id,
        )
    except InactiveMCPToken:
        raise HTTPException(status_code=401, detail="MCP authentication required.")
    except Exception:
        raise HTTPException(status_code=500, detail="Pairing code could not be created.")
    response.headers["Cache-Control"] = "no-store"
    return PairingCodeResponse(code=code, expires_in_seconds=300)


@router.post("/pairing-redemption")
def redeem_pairing_code_route(
    request: Request,
    payload: PairingCodeRequest,
    response: Response,
    identity: tuple[WebSession, WebAccount] = Depends(require_browser_csrf),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    web_session, account = identity
    _rate_limit(
        db,
        request,
        action="pair-redeem",
        maximum=settings.AUTH_RATE_LIMIT_PAIR_REDEEM,
        identity=str(account.id),
    )
    try:
        already_linked = redeem_pairing_code(
            db,
            code=payload.code,
            web_account_id=str(account.id),
        )
    except (InvalidPairingCode, PairingCodeUsed):
        raise HTTPException(status_code=400, detail="Pairing code is invalid or expired.")
    except AccountAlreadyLinked:
        raise HTTPException(status_code=409, detail="This website account cannot be linked.")
    except InactiveMCPToken:
        raise HTTPException(status_code=400, detail="Pairing code is invalid or expired.")
    except Exception:
        raise HTTPException(status_code=500, detail="Account linking could not be completed.")
    response.headers["Cache-Control"] = "no-store"
    return {"linked": True, "already_linked": already_linked}

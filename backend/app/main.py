from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.encoders import jsonable_encoder
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.eval import router as eval_router
from app.api.auth import router as auth_router
from app.api.orders import router as orders_router
from app.api.agent import router as agent_router
from app.core.config import settings
from app.mcp.server import create_mcp_app, create_mcp_server


class _MCPAppProxy:
    """Delegates ASGI requests to the active lifespan-scoped MCP sub-app.

    ``mcp.server.streamable_http_manager.StreamableHTTPSessionManager.run()``
    may only be called once per instance. The FastAPI lifespan is the sole
    owner of the active MCP server and sub-app; requests arriving before
    initialization (or after shutdown) receive HTTP 503.
    """

    def __init__(self) -> None:
        self._app: ASGIApp | None = None

    def set_app(self, app: ASGIApp | None) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        active_app = self._app
        if active_app is None:
            if scope["type"] == "http":
                response = JSONResponse(
                    status_code=503,
                    content={"detail": "MCP server is not initialized."},
                )
                await response(scope, receive, send)
            return
        await active_app(scope, receive, send)


_mcp_proxy = _MCPAppProxy()


class RouteAwareCORSMiddleware:
    """Apply website CORS only to website routes and MCP CORS to /mcp."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        website_origin: str,
        mcp_origins: list[str],
    ) -> None:
        self.website_cors = CORSMiddleware(
            app=app,
            allow_origins=[website_origin],
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Accept", "Content-Type", "X-CSRF-Token"],
        )
        self.mcp_cors = CORSMiddleware(
            app=app,
            allow_origins=mcp_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=[
                "Accept",
                "Authorization",
                "Content-Type",
                "Last-Event-ID",
                "Mcp-Protocol-Version",
                "Mcp-Session-Id",
            ],
            expose_headers=[
                "Mcp-Protocol-Version",
                "Mcp-Session-Id",
                "WWW-Authenticate",
            ],
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") in {"/mcp", "/mcp/"}:
            await self.mcp_cors(scope, receive, send)
            return
        await self.website_cors(scope, receive, send)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Own and manage the MCP Streamable HTTP server lifecycle."""
    server = create_mcp_server()
    sub_app = create_mcp_app(server)
    _mcp_proxy.set_app(sub_app)
    try:
        async with server.session_manager.run():
            yield
    finally:
        _mcp_proxy.set_app(None)


app = FastAPI(
    title="Twiggy Genie",
    description="AI-powered food ordering platform.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    RouteAwareCORSMiddleware,
    website_origin=settings.ALLOWED_FRONTEND_ORIGIN,
    mcp_origins=settings.MCP_ALLOWED_ORIGINS,
)

app.include_router(eval_router)
app.include_router(auth_router)
app.include_router(orders_router)
app.include_router(agent_router)


@app.exception_handler(RequestValidationError)
async def sanitized_auth_validation_errors(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    if request.url.path.startswith("/api/auth/"):
        errors = [
            {
                key: value
                for key, value in error.items()
                if key not in {"input", "ctx"}
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=jsonable_encoder({"detail": errors}),
        )
    return await request_validation_exception_handler(request, exc)


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "healthy", "service": "twiggy-genie"}


# Mount at "/" so FastMCP's streamable_http_path="/mcp" handles POST /mcp
# directly (avoiding Starlette's 307 trailing-slash redirect on Mount("/mcp"))
# while /health and /api/eval/token continue to match FastAPI routes first.
# Authentication is enforced inside mcp_app via BearerAuthBackend +
# AuthContextMiddleware + RequireAuthMiddleware (not FastAPI dependencies).
app.mount("/", _mcp_proxy)

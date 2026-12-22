from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.eval import router as eval_router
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

app.include_router(eval_router)


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "healthy", "service": "twiggy-genie"}


# Mount at "/" so FastMCP's streamable_http_path="/mcp" handles POST /mcp
# directly (avoiding Starlette's 307 trailing-slash redirect on Mount("/mcp"))
# while /health and /api/eval/token continue to match FastAPI routes first.
# Authentication is enforced inside mcp_app via BearerAuthBackend +
# AuthContextMiddleware + RequireAuthMiddleware (not FastAPI dependencies).
app.mount("/", _mcp_proxy)

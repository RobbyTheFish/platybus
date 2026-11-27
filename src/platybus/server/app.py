"""FastAPI application factory."""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from mcp.server import ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp, StreamableHTTPSessionManager
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from platybus import __version__
from platybus.config.loader import Project
from platybus.config.project import ServerConfig
from platybus.config.runtime import Mode
from platybus.config.secrets import mask
from platybus.engine import Engine
from platybus.errors import InvalidRequestError, PlatybusError
from platybus.hub import Hub
from platybus.log import get_logger
from platybus.server.context import AppContext, HubContext
from platybus.server.routers import mount_routers

if TYPE_CHECKING:
    from platybus.assistant.tools import ToolContext

log = get_logger(__name__)


class Service(Protocol):
    """A background service owned by the server (e.g. the scheduler)."""

    def stop(self) -> None: ...


#: Factories started with every opened project: ``(ctx) -> Service | None``; results
#: are stored in ``ctx.services[name]``. Modules register themselves here (see scheduler).
ServiceFactory = Callable[[AppContext], Service | None]
SERVICE_FACTORIES: dict[str, ServiceFactory] = {}


def _pipeline_service(ctx: AppContext) -> Service | None:
    from platybus.scheduler import create_pipeline_service

    return create_pipeline_service(ctx.engine, ctx.project)


SERVICE_FACTORIES["scheduler"] = _pipeline_service

_PUBLIC_PATHS = ("/api/health", "/api/openapi.json", "/api/docs")
#: Paths behind the token / Host check: the API and the MCP endpoints.
_PROTECTED_PREFIXES = ("/api/", "/mcp/")
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def allowed_hosts(server: ServerConfig, environ: Mapping[str, str]) -> frozenset[str]:
    """Host names the token-less API answers to (loopback + configured ones)."""
    hosts = set(LOOPBACK_HOSTS) | {h.strip().lower() for h in server.allowed_hosts if h.strip()}
    if server.host not in ("0.0.0.0", "::", ""):  # noqa: S104 - compared, not bound
        hosts.add(server.host.strip("[]").lower())
    extra = environ.get("PLATYBUS_ALLOWED_HOSTS", "")
    hosts.update(h.strip().lower() for h in extra.split(",") if h.strip())
    return frozenset(hosts)


def _scheduled_projects(hub: Hub) -> list[str]:
    """Projects with at least one scheduled pipeline: opened at start-up so cron fires."""
    from platybus.etl.specs import scan_pipelines

    ids: list[str] = []
    for ref in hub.refs():
        try:
            project = hub.load_project(ref.id)
            if not project.config.scheduler.enabled:
                continue
            if any(
                item.spec is not None and item.spec.schedule for item in scan_pipelines(project)
            ):
                ids.append(ref.id)
        except PlatybusError as exc:
            log.warning("project skipped at start-up", project=ref.id, error=exc.message)
    return ids


def _static_dir() -> Path | None:
    """Built web UI bundled in the wheel (``platybus/server/static``)."""
    static = resources.files("platybus.server") / "static"
    index = static / "index.html"
    if index.is_file():
        return Path(str(static))
    return None


def create_app(
    target: Hub | Project,
    mode: Mode | None = None,
    *,
    engine: Engine | None = None,
    services: Sequence[str] | None = None,
) -> FastAPI:
    """Build the API app for a hub, or for one project served directly.

    A :class:`Project` is wrapped in an ephemeral single-project hub and opened at
    start-up; ``engine`` may be injected for it (tests). Projects of a real hub are opened
    on first use, except those with scheduled pipelines. ``services`` selects which
    :data:`SERVICE_FACTORIES` each opened project starts (default: all).
    """
    hub = Hub.for_project(target) if isinstance(target, Project) else target
    token = hub.config.server.token

    def start_services(ctx: AppContext) -> None:
        wanted = SERVICE_FACTORIES if services is None else services
        for name in wanted:
            factory = SERVICE_FACTORIES.get(name)
            if factory is None:
                continue
            service = factory(ctx)
            if service is not None:
                ctx.services[name] = service

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engines = {hub.single.name: engine} if (hub.single is not None and engine) else None
        hub_ctx = HubContext(hub, mode, start_services=start_services, engines=engines)
        app.state.hub = hub_ctx
        if hub.single is not None:
            # A project served directly must open (or fail loudly) before serving.
            app.state.ctx = hub_ctx.get(hub.single.name)
        else:
            hub_ctx.warm(_scheduled_projects(hub))
        log.info("server started", hub=hub.name, projects=len(hub.refs()), single=hub.is_single)
        try:
            # A session manager runs once: every lifespan (tests re-enter it) gets a new one.
            manager = _mcp_manager()
            app.state.mcp_manager = manager
            async with manager.run():
                yield
        finally:
            hub_ctx.close_all()

    app = FastAPI(
        title="Platybus API",
        version=__version__,
        description="A hub of data projects: stores, ingestion, transforms, SQL and "
        "dashboards. Project resources live under /api/projects/{project_id}/.",
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )

    @app.exception_handler(PlatybusError)
    async def _platybus_error(_: Request, exc: PlatybusError) -> JSONResponse:
        return _error(exc.status_code, exc.code, mask(exc.message))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        parts = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err.get("loc", ()) if p != "body")
            parts.append(f"{loc}: {err.get('msg')}" if loc else str(err.get("msg")))
        return _error(422, "validation_error", "; ".join(parts) or "invalid request")

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return _error(500, "internal_error", "internal server error (see server logs)")

    if token:
        expected = token.encode("utf-8")

        @app.middleware("http")
        async def _auth(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            path = request.url.path
            if path.startswith(_PROTECTED_PREFIXES) and not path.startswith(_PUBLIC_PATHS):
                scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
                given = supplied.strip().encode("utf-8", "replace")
                if scheme.lower() != "bearer" or not hmac.compare_digest(given, expected):
                    return _error(401, "unauthorized", "missing or invalid bearer token")
            return await call_next(request)

    else:
        # Without a token the API is only safe on localhost. Checking the Host header
        # stops a web page from reaching it through DNS rebinding.
        allowed = allowed_hosts(hub.config.server, hub.environ)

        @app.middleware("http")
        async def _trusted_host(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            path = request.url.path
            if "*" not in allowed and path.startswith(_PROTECTED_PREFIXES):
                host = request.headers.get("host", "")
                name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
                if name.strip("[]").lower() not in allowed:
                    return _error(
                        421,
                        "untrusted_host",
                        f"host '{name}' is not allowed: set server.token, or add the host to "
                        "server.allowed_hosts",
                    )
            return await call_next(request)

    mount_routers(app)
    # MCP over Streamable HTTP, one endpoint per project (stateless: each request
    # resolves its project from the path).
    app.router.routes.append(
        Route(
            "/mcp/{project_id}",
            endpoint=_McpEndpoint(),
            methods=_MCP_METHODS,
        )
    )

    static = _static_dir()
    if static is not None:
        assets = static / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/{path:path}", include_in_schema=False, response_model=None)
        async def _spa(path: str) -> Response:
            if path.startswith("api/"):
                return _error(404, "not_found", f"no API route /{path}")
            candidate = (static / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(static.resolve()):
                return FileResponse(candidate)
            return FileResponse(static / "index.html")

    else:

        @app.get("/", include_in_schema=False)
        async def _no_ui() -> HTMLResponse:
            return HTMLResponse(_NO_UI_HTML)

    return app


_MCP_METHODS = ["GET", "POST", "DELETE"]


class _McpEndpoint:
    """ASGI endpoint forwarding to the MCP session manager of the running app."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        manager: StreamableHTTPSessionManager = scope["app"].state.mcp_manager
        await StreamableHTTPASGIApp(manager)(scope, receive, send)


def _mcp_manager() -> StreamableHTTPSessionManager:
    """Streamable HTTP manager of the MCP server; tools act on the project in the URL."""
    from platybus.assistant.mcp import build_server
    from platybus.assistant.service import tool_context

    def resolve(ctx: ServerRequestContext[Any, Any]) -> ToolContext:
        request = ctx.request
        if not isinstance(request, Request):
            raise InvalidRequestError("MCP over HTTP needs a request")
        hub_ctx: HubContext = request.app.state.hub
        project_id = str(request.path_params.get("project_id") or "")
        app_ctx = hub_ctx.get(project_id)
        return tool_context(app_ctx.project, app_ctx.engine, hub_root=hub_ctx.hub.root)

    return StreamableHTTPSessionManager(
        app=build_server(resolve), stateless=True, json_response=True
    )


_NO_UI_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Platybus</title></head>
<body style="font-family:system-ui,sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem">
<h1>Platybus API is running</h1>
<p>The web UI is not built into this installation. Build it with
<code>cd web &amp;&amp; npm ci &amp;&amp; npm run build</code>, or use the API directly:
<a href="/api/docs">/api/docs</a>.</p></body></html>"""

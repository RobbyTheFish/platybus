"""FastAPI application factory."""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path
from typing import Protocol

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from platybus import __version__
from platybus.config.loader import Project
from platybus.config.runtime import Mode, resolve_runtime
from platybus.config.secrets import mask
from platybus.engine import Engine
from platybus.errors import PlatybusError
from platybus.log import get_logger
from platybus.server.context import AppContext
from platybus.server.routers import all_routers

log = get_logger(__name__)


class Service(Protocol):
    """A background service owned by the server (e.g. the scheduler)."""

    def stop(self) -> None: ...


#: Factories started with the app: ``(ctx) -> Service | None``; results stored in
#: ``ctx.services[name]``. Modules register themselves here (see scheduler).
ServiceFactory = Callable[[AppContext], Service | None]
SERVICE_FACTORIES: dict[str, ServiceFactory] = {}


def _pipeline_service(ctx: AppContext) -> Service | None:
    from platybus.scheduler import create_pipeline_service

    return create_pipeline_service(ctx.engine, ctx.project)


SERVICE_FACTORIES["scheduler"] = _pipeline_service

_PUBLIC_PATHS = ("/api/health", "/api/openapi.json", "/api/docs")
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def allowed_hosts(project: Project) -> frozenset[str]:
    """Host names the token-less API answers to (loopback + configured ones)."""
    cfg = project.config.server
    hosts = set(LOOPBACK_HOSTS) | {h.strip().lower() for h in cfg.allowed_hosts if h.strip()}
    if cfg.host not in ("0.0.0.0", "::", ""):  # noqa: S104 - compared, not bound
        hosts.add(cfg.host.strip("[]").lower())
    extra = project.environ.get("PLATYBUS_ALLOWED_HOSTS", "")
    hosts.update(h.strip().lower() for h in extra.split(",") if h.strip())
    return frozenset(hosts)


def _static_dir() -> Path | None:
    """Built web UI bundled in the wheel (``platybus/server/static``)."""
    static = resources.files("platybus.server") / "static"
    index = static / "index.html"
    if index.is_file():
        return Path(str(static))
    return None


def create_app(
    project: Project,
    mode: Mode | None = None,
    *,
    engine: Engine | None = None,
    services: Sequence[str] | None = None,
) -> FastAPI:
    """Build the API app for ``project``.

    ``engine`` may be injected (tests); otherwise it is opened on startup and closed on
    shutdown. ``services`` selects which :data:`SERVICE_FACTORIES` to start (default: all).
    """
    runtime = resolve_runtime(project, mode)
    token = project.config.server.token

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        own_engine = engine is None
        eng = engine or Engine.open(project, runtime.mode)
        ctx = AppContext(project=project, runtime=runtime, engine=eng)
        app.state.ctx = ctx
        wanted = SERVICE_FACTORIES if services is None else services
        for name in wanted:
            factory = SERVICE_FACTORIES.get(name)
            if factory is None:
                continue
            service = factory(ctx)
            if service is not None:
                ctx.services[name] = service
        log.info("server started", project=project.name, mode=runtime.mode)
        try:
            yield
        finally:
            for name, service in reversed(list(ctx.services.items())):
                try:
                    service.stop()
                except Exception:  # pragma: no cover - best effort shutdown
                    log.exception("service stop failed", service=name)
            if own_engine:
                eng.close()

    app = FastAPI(
        title="Platybus API",
        version=__version__,
        description="Lakehouse SQL, catalog, pipelines and dashboards.",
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
            if path.startswith("/api/") and not path.startswith(_PUBLIC_PATHS):
                scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
                given = supplied.strip().encode("utf-8", "replace")
                if scheme.lower() != "bearer" or not hmac.compare_digest(given, expected):
                    return _error(401, "unauthorized", "missing or invalid bearer token")
            return await call_next(request)

    else:
        # Without a token the API is only safe on localhost. Checking the Host header
        # stops a web page from reaching it through DNS rebinding.
        allowed = allowed_hosts(project)

        @app.middleware("http")
        async def _trusted_host(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            path = request.url.path
            if "*" not in allowed and path.startswith("/api/"):
                host = request.headers.get("host", "")
                name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
                if name.strip("[]").lower() not in allowed:
                    return _error(
                        421,
                        "untrusted_host",
                        f"host '{name}' is not allowed: set server.token, or add the host to "
                        "server.allowed_hosts in platybus.yml",
                    )
            return await call_next(request)

    for router in all_routers():
        app.include_router(router)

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


_NO_UI_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>Platybus</title></head>
<body style="font-family:system-ui,sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem">
<h1>Platybus API is running</h1>
<p>The web UI is not built into this installation. Build it with
<code>cd web &amp;&amp; npm ci &amp;&amp; npm run build</code>, or use the API directly:
<a href="/api/docs">/api/docs</a>.</p></body></html>"""

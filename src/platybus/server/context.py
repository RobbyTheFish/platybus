"""Server contexts: one per hub, one per open project."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import Request

from platybus.config.loader import Project
from platybus.config.runtime import Mode, Runtime, resolve_runtime
from platybus.engine import Engine
from platybus.errors import InvalidRequestError, PlatybusError
from platybus.hub import Hub
from platybus.log import get_logger
from platybus.plugins.registry import release_plugins

log = get_logger(__name__)

ProjectStatus = Literal["ready", "closed", "error"]


@dataclass
class AppContext:
    """Long-lived services of one open project."""

    project: Project
    runtime: Runtime
    engine: Engine
    #: Optional services started with the project (scheduler, caches); keyed by name.
    services: dict[str, Any] = field(default_factory=dict)
    hub: HubContext | None = None


ServiceStarter = Callable[[AppContext], None]


class HubContext:
    """Open projects of a hub. A project is opened (engine, scheduler) on first use."""

    def __init__(
        self,
        hub: Hub,
        mode: Mode | None = None,
        *,
        start_services: ServiceStarter | None = None,
        engines: Mapping[str, Engine] | None = None,
    ) -> None:
        self.hub = hub
        self.mode = mode
        self._start_services = start_services
        #: Engines injected by tests: never closed by the hub.
        self._injected = dict(engines or {})
        self._contexts: dict[str, AppContext] = {}
        self._errors: dict[str, str] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ lookup
    def default_id(self) -> str | None:
        return self.hub.default_project_id()

    def peek(self, project_id: str | None) -> AppContext | None:
        """The context of a project if it is already open."""
        if project_id is None:
            return None
        with self._lock:
            return self._contexts.get(project_id)

    def status(self, project_id: str) -> tuple[ProjectStatus, str | None]:
        with self._lock:
            if project_id in self._contexts:
                return "ready", None
            error = self._errors.get(project_id)
            return ("error", error) if error else ("closed", None)

    def get(self, project_id: str) -> AppContext:
        """Open the project if needed and return its context."""
        with self._lock:
            ctx = self._contexts.get(project_id)
            if ctx is not None:
                return ctx
            try:
                project = self.hub.load_project(project_id)
                runtime = resolve_runtime(project, self.mode)
                engine = self._injected.get(project_id) or Engine.open(project, runtime.mode)
            except PlatybusError as exc:
                self._errors[project_id] = exc.message
                raise
            ctx = AppContext(project=project, runtime=runtime, engine=engine, hub=self)
            self._contexts[project_id] = ctx
            self._errors.pop(project_id, None)
            if self._start_services is not None:
                self._start_services(ctx)
            log.info("project opened", project=project_id, store=engine.primary.type)
            return ctx

    # ------------------------------------------------------------------ lifecycle
    def close(self, project_id: str) -> None:
        """Stop a project's services and close its engine (no-op if it is not open)."""
        with self._lock:
            ctx = self._contexts.pop(project_id, None)
            self._errors.pop(project_id, None)
        if ctx is None:
            return
        for name, service in reversed(list(ctx.services.items())):
            try:
                service.stop()
            except Exception:  # pragma: no cover - best effort shutdown
                log.exception("service stop failed", service=name, project=project_id)
        if project_id not in self._injected:
            ctx.engine.close()
        release_plugins(ctx.project.root)

    def reopen(self, project_id: str) -> AppContext:
        """Close and open again: picks up changed stores and settings."""
        self.close(project_id)
        return self.get(project_id)

    def close_all(self) -> None:
        with self._lock:
            ids = list(self._contexts)
        for project_id in ids:
            self.close(project_id)

    def warm(self, project_ids: Sequence[str]) -> None:
        """Open projects eagerly (those with schedules); failures are recorded, not raised."""
        for project_id in project_ids:
            try:
                self.get(project_id)
            except PlatybusError as exc:
                log.warning("project not opened", project=project_id, error=exc.message)


def get_hub(request: Request) -> HubContext:
    hub: HubContext = request.app.state.hub
    return hub


def get_context(request: Request) -> AppContext:
    """Context of the project a request addresses.

    ``/api/projects/{project_id}/...`` names it; the un-scoped ``/api/...`` shortcuts
    use the hub's default project (the only one, or ``default_project`` in ``hub.yml``).
    """
    hub = get_hub(request)
    project_id = request.path_params.get("project_id") or hub.default_id()
    if project_id is None:
        raise InvalidRequestError(
            "this hub hosts several projects: use /api/projects/{project_id}/..."
        )
    return hub.get(str(project_id))

"""Per-process application context shared by all routers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import Request

from platybus.config.loader import Project
from platybus.config.runtime import Runtime
from platybus.engine import Engine


@dataclass
class AppContext:
    """Long-lived services owned by the server process."""

    project: Project
    runtime: Runtime
    engine: Engine
    #: Optional services started with the server (scheduler, caches); keyed by name.
    services: dict[str, Any] = field(default_factory=dict)


def get_context(request: Request) -> AppContext:
    ctx: AppContext = request.app.state.ctx
    return ctx

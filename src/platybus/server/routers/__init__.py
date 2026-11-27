"""API routers and how they are mounted.

- *Hub routers* have absolute paths (``/api/health``, ``/api/projects``, ...).
- *Project routers* have relative paths and are mounted twice: under
  ``/api/projects/{project_id}`` (the documented API) and under ``/api`` as shortcuts
  for the hub's default project (kept out of the OpenAPI document).

Plugins contribute project routers through ``Plugin.routers``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Path

from platybus.log import get_logger
from platybus.server.routers import (
    assistant,
    catalog,
    connections,
    datasets,
    files,
    health,
    hub,
    models,
    pipelines,
    plugins,
    runs,
    sandbox,
    sql,
    stores,
)

log = get_logger(__name__)

PROJECT_PREFIX = "/api/projects/{project_id}"

HUB_ROUTERS: list[APIRouter] = [health.router, hub.router, sandbox.router, assistant.hub_router]

ROUTERS: list[APIRouter] = [
    sql.router,
    catalog.router,
    stores.router,
    connections.router,
    pipelines.router,
    runs.router,
    models.router,
    files.router,
    datasets.router,
    plugins.router,
    assistant.router,
]


def project_scope(
    project_id: Annotated[str, Path(description="Project id (see GET /api/projects).")],
) -> str:
    """Declares the ``project_id`` path parameter of every project-scoped route."""
    return project_id


def all_routers() -> list[APIRouter]:
    """Core project routers followed by the routers of every installed plugin."""
    from platybus.plugins.registry import load_plugins

    routers = list(ROUTERS)
    for loaded in sorted(load_plugins().values(), key=lambda p: p.name):
        plugin = loaded.plugin
        if plugin is None or plugin.routers is None:
            continue
        try:
            routers.extend(plugin.routers())
        except Exception as exc:  # a broken plugin must not take the API down
            log.warning("plugin routers failed to load", plugin=loaded.name, error=str(exc))
    return routers


def mount_routers(app: FastAPI, *, shortcuts: bool = True) -> None:
    """Mount hub routers, then project routers (scoped, plus default-project shortcuts)."""
    for router in HUB_ROUTERS:
        app.include_router(router)
    for router in all_routers():
        app.include_router(router, prefix=PROJECT_PREFIX, dependencies=[Depends(project_scope)])
        if shortcuts:
            app.include_router(router, prefix="/api", include_in_schema=False)

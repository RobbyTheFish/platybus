"""Core API routers. Plugins contribute more through ``Plugin.routers``."""

from __future__ import annotations

from fastapi import APIRouter

from platybus.log import get_logger
from platybus.server.routers import (
    catalog,
    connections,
    health,
    models,
    pipelines,
    plugins,
    runs,
    sql,
)

log = get_logger(__name__)

ROUTERS: list[APIRouter] = [
    health.router,
    sql.router,
    catalog.router,
    pipelines.router,
    runs.router,
    models.router,
    connections.router,
    plugins.router,
]


def all_routers() -> list[APIRouter]:
    """Core routers followed by the routers of every installed plugin."""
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

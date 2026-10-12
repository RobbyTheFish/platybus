"""Platybus plugin: dashboards as code (YAML + SQL), rendered by the Platybus UI.

Spec loading, parameter binding, query shaping and the result cache live here; the
plugin also contributes the ``/api/dashboards`` router. See docs/dashboards.md.
"""

from collections.abc import Sequence
from typing import TYPE_CHECKING

from platybus.plugins import DashboardEntry, Plugin, ProviderContext
from platybus.plugins.dashboards import ProviderMode
from platybus_dashboards.cache import TTLCache
from platybus_dashboards.params import bind_params, resolve_daterange, resolve_filters
from platybus_dashboards.service import (
    Dashboard,
    DashboardService,
    DashboardSummary,
    WidgetResult,
    service_for,
)
from platybus_dashboards.spec import DashboardSpec

if TYPE_CHECKING:
    from fastapi import APIRouter


class NativeProvider:
    """Dashboards from ``dashboards/*.yml`` of the project."""

    name = "native"
    title = "Platybus"
    mode: ProviderMode = "native"

    def __init__(self, context: ProviderContext) -> None:
        self.service = service_for(context.project, context.engine)

    def list_dashboards(self) -> list[DashboardEntry]:
        return [
            DashboardEntry(
                id=s.id,
                title=s.title,
                description=s.description,
                widget_count=s.widget_count,
                error=s.error,
            )
            for s in self.service.summaries()
        ]

    def home_url(self) -> str | None:
        return None

    def stop(self) -> None:
        self.service.stop()


def _routers() -> "Sequence[APIRouter]":
    from platybus_dashboards.router import router

    return [router]


plugin = Plugin(
    name="native",
    kind="dashboards",
    title="Platybus dashboards",
    description="Dashboards as code: YAML + SQL files in dashboards/, rendered with ECharts.",
    dashboards=NativeProvider,
    routers=_routers,
    schemas={"dashboard": DashboardSpec},
)

__all__ = [
    "Dashboard",
    "DashboardService",
    "DashboardSpec",
    "DashboardSummary",
    "NativeProvider",
    "TTLCache",
    "WidgetResult",
    "bind_params",
    "plugin",
    "resolve_daterange",
    "resolve_filters",
    "service_for",
]

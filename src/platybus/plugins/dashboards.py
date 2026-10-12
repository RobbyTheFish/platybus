"""Dashboard provider contract: where dashboards come from.

``native`` providers render dashboards in the Platybus UI (they also contribute their
own API router); ``webview`` providers point at an external BI tool (Superset, Redash)
that the UI embeds in a frame.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from platybus.config.loader import Project
from platybus.engine import Engine

ProviderMode = Literal["native", "webview"]


@dataclass(frozen=True)
class ProviderContext:
    """What a provider gets when the server starts it."""

    project: Project
    engine: Engine
    #: ``plugins.settings.<name>`` from ``platybus.yml`` (already ``${ENV}``-interpolated).
    settings: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DashboardEntry:
    """One dashboard in a provider's list."""

    id: str
    title: str
    description: str | None = None
    #: webview: the URL to embed. native: ``None`` (rendered by the Platybus UI).
    url: str | None = None
    widget_count: int | None = None
    error: str | None = None


class DashboardProvider(Protocol):
    name: str
    title: str
    mode: ProviderMode

    def list_dashboards(self) -> list[DashboardEntry]:
        """Dashboards to offer. Must not raise for an unreachable tool: return an entry
        with ``error`` (or the tool's home page) instead."""
        ...

    def home_url(self) -> str | None:
        """webview: the tool's base URL (``None`` for native providers)."""
        ...

    def stop(self) -> None: ...

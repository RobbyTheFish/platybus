"""Dashboard providers of a running server and project reload after UI changes."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Literal

from platybus.config.loader import load_project
from platybus.errors import PlatybusError
from platybus.log import get_logger
from platybus.plugins.dashboards import DashboardProvider, ProviderContext
from platybus.plugins.registry import dashboard_plugins
from platybus.server.context import AppContext

log = get_logger(__name__)

_KEY = "dashboard_providers"
_lock = threading.Lock()


@dataclass
class ProviderState:
    name: str
    title: str
    mode: Literal["native", "webview"]
    home_url: str | None = None
    error: str | None = None
    instance: DashboardProvider | None = None


class _Providers:
    """Service wrapper so providers are stopped with the server."""

    def __init__(self, states: list[ProviderState]) -> None:
        self.states = states

    def stop(self) -> None:
        for state in self.states:
            if state.instance is not None:
                try:
                    state.instance.stop()
                except Exception:  # pragma: no cover - best effort shutdown
                    log.exception("dashboard provider stop failed", provider=state.name)


def _start(ctx: AppContext) -> _Providers:
    states: list[ProviderState] = []
    try:
        plugins = dashboard_plugins(ctx.project)
    except PlatybusError as exc:
        log.warning("dashboard providers misconfigured", error=exc.message)
        return _Providers([ProviderState("native", "Dashboards", "native", error=exc.message)])
    for plugin in plugins:
        if plugin.dashboards is None:
            continue
        settings = ctx.project.config.plugins.settings.get(plugin.name, {})
        try:
            instance = plugin.dashboards(ProviderContext(ctx.project, ctx.engine, settings))
        except PlatybusError as exc:
            # e.g. a web view that has no URL yet: listed so the UI can offer to set it up
            mode: Literal["native", "webview"] = (
                "webview" if plugin.settings_model is not None else "native"
            )
            states.append(ProviderState(plugin.name, plugin.title, mode, error=exc.message))
            continue
        states.append(
            ProviderState(
                name=plugin.name,
                title=instance.title,
                mode=instance.mode,
                home_url=instance.home_url(),
                instance=instance,
            )
        )
    return _Providers(states)


def dashboard_providers(ctx: AppContext) -> list[ProviderState]:
    """Enabled providers, started on first use."""
    with _lock:
        service = ctx.services.get(_KEY)
        if not isinstance(service, _Providers):
            service = _start(ctx)
            ctx.services[_KEY] = service
        return service.states


def reload_project(ctx: AppContext) -> None:
    """Re-read the project files after the UI changed them and restart what depends on them."""
    project = load_project(ctx.project.root)
    with _lock:
        ctx.project = project
        old = ctx.services.pop(_KEY, None)
    if isinstance(old, _Providers):
        old.stop()
    for service in ctx.services.values():
        if hasattr(service, "project"):
            service.project = project

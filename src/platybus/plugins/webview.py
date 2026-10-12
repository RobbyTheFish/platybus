"""Shared base for ``webview`` dashboard providers (external BI tools shown in a frame)."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field, field_validator

from platybus.config.base import StrictModel
from platybus.config.secrets import mask
from platybus.log import get_logger
from platybus.plugins.dashboards import DashboardEntry, ProviderMode

log = get_logger(__name__)


class StaticDashboard(StrictModel):
    """A dashboard listed by hand in ``platybus.yml``."""

    title: str
    path: str = Field(..., description="Path or full URL of the page to embed.")
    description: str | None = None


class WebviewSettings(StrictModel):
    """Common settings of webview providers (``plugins.settings.<name>``)."""

    url: str = Field(..., description="Base URL of the tool, e.g. http://localhost:8088.")
    title: str | None = Field(None, description="Name shown in the UI (default: the tool name).")
    dashboards: list[StaticDashboard] = Field(
        default_factory=list,
        description="Dashboards to list explicitly (used instead of asking the tool's API).",
    )
    timeout: float = Field(5.0, gt=0, le=60, description="API timeout in seconds.")

    @field_validator("url")
    @classmethod
    def _http(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("expected an http(s) URL")
        return value.rstrip("/")


def http_json(
    url: str,
    *,
    method: str = "GET",
    body: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 5.0,
) -> Any:
    """Small JSON-over-HTTP helper for tool APIs (raises ``OSError``/``ValueError``)."""
    if not url.startswith(("http://", "https://")):
        raise ValueError("only http(s) URLs are allowed")
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - checked
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - checked
        return json.loads(response.read().decode("utf-8"))


class WebviewProvider:
    """Lists dashboards of an external tool; subclasses implement :meth:`fetch`."""

    name = "webview"
    default_title = "Web view"
    mode: ProviderMode = "webview"
    cache_seconds = 60.0

    def __init__(self, settings: WebviewSettings) -> None:
        self.settings = settings
        self.title = settings.title or self.default_title
        self._lock = threading.Lock()
        self._cached: tuple[float, list[DashboardEntry]] | None = None

    def home_url(self) -> str | None:
        return self.settings.url

    def absolute(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            return path
        return f"{self.settings.url}/{path.lstrip('/')}"

    def fetch(self) -> list[DashboardEntry]:
        """Ask the tool's API for its dashboards (may raise)."""
        return []

    def _home_entry(self, error: str | None = None) -> DashboardEntry:
        return DashboardEntry(
            id="home",
            title=f"{self.title} home",
            description="Open the tool itself.",
            url=self.settings.url,
            error=error,
        )

    def list_dashboards(self) -> list[DashboardEntry]:
        if self.settings.dashboards:
            return [
                DashboardEntry(
                    id=f"static-{i}",
                    title=d.title,
                    description=d.description,
                    url=self.absolute(d.path),
                )
                for i, d in enumerate(self.settings.dashboards, start=1)
            ]
        with self._lock:
            now = time.monotonic()
            if self._cached is not None and now - self._cached[0] < self.cache_seconds:
                return self._cached[1]
            try:
                entries = self.fetch() or [self._home_entry()]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                reason = mask(str(getattr(exc, "reason", exc)))
                log.warning("dashboard provider unreachable", provider=self.name, error=reason)
                entries = [self._home_entry(f"cannot list dashboards: {reason}")]
            self._cached = (now, entries)
            return entries

    def stop(self) -> None:
        with self._lock:
            self._cached = None


def settings_of(model: type[BaseModel], raw: Mapping[str, Any], name: str) -> Any:
    """Validate ``plugins.settings.<name>`` with a readable error."""
    from platybus.config.loader import validate_model

    return validate_model(model, dict(raw), source=f"platybus.yml: plugins.settings.{name}")

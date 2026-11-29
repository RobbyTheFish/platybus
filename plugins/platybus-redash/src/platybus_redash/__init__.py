"""Platybus plugin: Redash dashboards embedded as a web view.

Settings (``platybus.yml``)::

    plugins:
      dashboards: [native, redash]
      settings:
        redash:
          url: http://localhost:5000
          api_key: ${REDASH_API_KEY}        # optional: list dashboards via the API

Redash only allows framing of *shared* dashboards (their public URL); for other
dashboards the UI offers "open in a new tab". See docs/plugins/redash.md.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from platybus.plugins import DashboardEntry, Plugin, ProviderContext
from platybus.plugins.webview import WebviewProvider, WebviewSettings, http_json, settings_of
from platybus.stores import SandboxPreset
from platybus_redash.sandbox import REDASH_API_KEY, REDASH_SERVICES, REDASH_URL

#: Dashboards whose detail (public URL) is fetched per listing.
DETAIL_LIMIT = 50


class RedashSettings(WebviewSettings):
    api_key: str | None = Field(None, description="Redash user API key; use ${ENV}.")


class RedashProvider(WebviewProvider):
    name = "redash"
    default_title = "Redash"

    def __init__(self, settings: RedashSettings) -> None:
        super().__init__(settings)
        self.redash = settings

    def _get(self, path: str) -> Any:
        return http_json(
            f"{self.settings.url}{path}",
            headers={"Authorization": f"Key {self.redash.api_key}"},
            timeout=self.settings.timeout,
        )

    def _entry(self, item: dict[str, Any]) -> DashboardEntry:
        ident = item.get("id") or item.get("slug")
        public: str | None = None
        try:
            detail = self._get(f"/api/dashboards/{ident}")
            public = detail.get("public_url")
        except (OSError, ValueError):
            public = None
        page = f"{self.settings.url}/dashboards/{ident}"
        if item.get("slug") and item.get("id"):
            page += f"-{item['slug']}"
        return DashboardEntry(
            id=str(ident),
            title=str(item.get("name") or f"Dashboard {ident}"),
            description="shared (embeddable)" if public else "not shared: opens in a new tab",
            url=public or page,
        )

    def fetch(self) -> list[DashboardEntry]:
        if not self.redash.api_key:
            return []
        data = self._get("/api/dashboards?page_size=100&order=name")
        items = data.get("results", data) if isinstance(data, dict) else data
        return [self._entry(i) for i in list(items)[:DETAIL_LIMIT] if not i.get("is_archived")]


def _provider(context: ProviderContext) -> RedashProvider:
    return RedashProvider(settings_of(RedashSettings, context.settings, "redash"))


plugin = Plugin(
    name="redash",
    kind="dashboards",
    title="Redash",
    description="Show dashboards of an existing Redash instance inside Platybus (web view).",
    dashboards=_provider,
    settings_model=RedashSettings,
    # on demand: `platybus sandbox up redash`
    sandbox=REDASH_SERVICES,
    settings_sandbox=SandboxPreset(
        services=("redash",), settings={"url": REDASH_URL, "api_key": REDASH_API_KEY}
    ),
)

__all__ = ["RedashProvider", "RedashSettings", "plugin"]

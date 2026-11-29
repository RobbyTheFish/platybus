"""Platybus plugin: Apache Superset dashboards embedded as a web view.

Settings (``platybus.yml``)::

    plugins:
      dashboards: [native, superset]
      settings:
        superset:
          url: http://localhost:8088
          username: admin                    # optional: list dashboards via the API
          password: ${SUPERSET_PASSWORD}

Without credentials (or with ``dashboards:`` listed by hand) no API call is made.
Superset must allow being framed by the Platybus origin; see docs/plugins/superset.md.
"""

from __future__ import annotations

from pydantic import Field

from platybus.plugins import DashboardEntry, Plugin, ProviderContext
from platybus.plugins.webview import WebviewProvider, WebviewSettings, http_json, settings_of
from platybus.sandbox import SANDBOX_PASSWORD, SANDBOX_USER
from platybus.stores import SandboxPreset
from platybus_superset.sandbox import SUPERSET_SERVICE, SUPERSET_URL


class SupersetSettings(WebviewSettings):
    username: str | None = Field(None, description="Superset user for listing dashboards.")
    password: str | None = Field(None, description="Its password; use ${ENV}.")
    provider: str = Field("db", description="Superset auth provider (db or ldap).")
    standalone: int = Field(
        1, ge=0, le=3, description="Embed mode: 1 hides navigation, 3 also hides the title."
    )


class SupersetProvider(WebviewProvider):
    name = "superset"
    default_title = "Superset"

    def __init__(self, settings: SupersetSettings) -> None:
        super().__init__(settings)
        self.superset = settings

    def embed_url(self, dashboard_id: int | str) -> str:
        suffix = f"?standalone={self.superset.standalone}" if self.superset.standalone else ""
        return f"{self.settings.url}/superset/dashboard/{dashboard_id}/{suffix}"

    def fetch(self) -> list[DashboardEntry]:
        s = self.superset
        if not (s.username and s.password):
            return []
        login = http_json(
            f"{s.url}/api/v1/security/login",
            method="POST",
            body={"username": s.username, "password": s.password, "provider": s.provider},
            timeout=s.timeout,
        )
        token = login["access_token"]
        data = http_json(
            f"{s.url}/api/v1/dashboard/?q=(page_size:100,order_column:dashboard_title,"
            "order_direction:asc)",
            headers={"Authorization": f"Bearer {token}"},
            timeout=s.timeout,
        )
        return [
            DashboardEntry(
                id=str(item["id"]),
                title=str(item.get("dashboard_title") or f"Dashboard {item['id']}"),
                description="published" if item.get("published") else "draft",
                url=self.embed_url(item.get("slug") or item["id"]),
            )
            for item in data.get("result", [])
        ]


def _provider(context: ProviderContext) -> SupersetProvider:
    return SupersetProvider(settings_of(SupersetSettings, context.settings, "superset"))


plugin = Plugin(
    name="superset",
    kind="dashboards",
    title="Apache Superset",
    description="Show dashboards of an existing Superset instance inside Platybus (web view).",
    dashboards=_provider,
    settings_model=SupersetSettings,
    # on demand: `platybus sandbox up superset`
    sandbox=(SUPERSET_SERVICE,),
    settings_sandbox=SandboxPreset(
        services=(SUPERSET_SERVICE.name,),
        settings={"url": SUPERSET_URL, "username": SANDBOX_USER, "password": SANDBOX_PASSWORD},
    ),
)

__all__ = ["SupersetProvider", "SupersetSettings", "plugin"]

"""``/api/plugins``, ``/api/connectors`` and ``/api/dashboard-providers``."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from platybus.errors import NotFoundError
from platybus.plugins import manage
from platybus.plugins.registry import active_transform_name, load_plugins
from platybus.server.context import AppContext, get_context
from platybus.server.providers import dashboard_providers, reload_project
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.plugins import (
    ConnectorModel,
    DashboardEntryModel,
    DashboardProviderModel,
    FormFieldModel,
    PluginModel,
    PluginSelection,
    PluginSettingsRequest,
)
from platybus.server.schemas.stores import SandboxPresetModel

router = APIRouter(tags=["plugins"])
Ctx = Annotated[AppContext, Depends(get_context)]
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}


def _plugins(ctx: AppContext) -> list[PluginModel]:
    return [
        PluginModel(
            name=p.name,
            kind=p.kind,  # type: ignore[arg-type]
            title=p.title,
            description=p.description,
            package=p.package,
            version=p.version,
            error=p.error,
            active=p.active,
            configured=p.configured,
            settings=p.settings,
            settings_schema=p.settings_schema,
            settings_error=p.settings_error,
            settings_sandbox=(
                SandboxPresetModel(
                    services=list(p.settings_sandbox.services),
                    settings=dict(p.settings_sandbox.settings),
                )
                if p.settings_sandbox is not None
                else None
            ),
        )
        for p in manage.plugin_infos(ctx.project)
    ]


@router.get("/plugins", response_model=list[PluginModel])
def list_plugins(ctx: Ctx) -> list[PluginModel]:
    """Installed plugins and how this project uses them."""
    return _plugins(ctx)


@router.put("/plugins/{name}/settings", response_model=PluginModel, responses=_ERRORS)
def put_settings(name: str, body: PluginSettingsRequest, ctx: Ctx) -> PluginModel:
    """Save a plugin's settings to plugins.yml (secrets to .env) and apply them."""
    manage.set_settings(ctx.project, name, body.settings)
    reload_project(ctx)
    for plugin in _plugins(ctx):
        if plugin.name == name:
            return plugin
    raise NotFoundError(f"plugin '{name}' is not installed")


@router.get("/plugin-selection", response_model=PluginSelection)
def get_selection(ctx: Ctx) -> PluginSelection:
    """Which transform engine and dashboard providers the project uses."""
    return PluginSelection(
        transform=active_transform_name(ctx.project),
        dashboards=[p.name for p in dashboard_providers(ctx)],
    )


@router.put("/plugin-selection", response_model=PluginSelection, responses=_ERRORS)
def put_selection(body: PluginSelection, ctx: Ctx) -> PluginSelection:
    """Choose the transform engine and/or the dashboard providers (saved to plugins.yml)."""
    manage.set_selection(ctx.project, transform=body.transform, dashboards=body.dashboards)
    reload_project(ctx)
    return get_selection(ctx)


@router.get("/connectors", response_model=list[ConnectorModel])
def list_connectors() -> list[ConnectorModel]:
    """Installed connectors with the form fields needed to add a connection."""
    owners = {
        spec.key: loaded.name
        for loaded in load_plugins().values()
        if loaded.plugin is not None
        for spec in loaded.plugin.connectors
    }
    return [
        ConnectorModel(
            key=spec.key,
            plugin=owners.get(spec.key, ""),
            title=spec.title,
            description=spec.description,
            schemes=list(spec.schemes),
            strategy=spec.cls.strategy,
            fields=[
                FormFieldModel(
                    name=f.name,
                    label=f.label,
                    kind=f.kind,
                    required=f.required,
                    default=f.default,
                    placeholder=f.placeholder,
                    help=f.help,
                    options=list(f.options),
                    secret=f.secret,
                )
                for f in spec.fields
            ],
            sandbox=(
                SandboxPresetModel(
                    services=list(spec.sandbox.services), settings=dict(spec.sandbox.settings)
                )
                if spec.sandbox is not None
                else None
            ),
        )
        for spec in manage.connector_catalog()
    ]


@router.get("/dashboard-providers", response_model=list[DashboardProviderModel])
def list_providers(ctx: Ctx) -> list[DashboardProviderModel]:
    """Dashboard providers enabled for this project (native and web views)."""
    return [
        DashboardProviderModel(
            name=p.name, title=p.title, mode=p.mode, home_url=p.home_url, error=p.error
        )
        for p in dashboard_providers(ctx)
    ]


@router.get(
    "/dashboard-providers/{name}/dashboards",
    response_model=list[DashboardEntryModel],
    responses=_ERRORS,
)
def provider_dashboards(name: str, ctx: Ctx) -> list[DashboardEntryModel]:
    """Dashboards offered by one provider."""
    for provider in dashboard_providers(ctx):
        if provider.name != name:
            continue
        if provider.instance is None:
            raise NotFoundError(f"dashboard provider '{name}' is not available: {provider.error}")
        return [
            DashboardEntryModel(
                id=e.id,
                title=e.title,
                description=e.description,
                url=e.url,
                widget_count=e.widget_count,
                error=e.error,
            )
            for e in provider.instance.list_dashboards()
        ]
    raise NotFoundError(f"dashboard provider '{name}' is not enabled")

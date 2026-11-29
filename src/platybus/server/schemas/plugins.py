"""Models for ``/api/plugins``, ``/api/connectors`` and ``/api/dashboard-providers``."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from platybus.plugins.base import PluginKind
from platybus.server.schemas.stores import SandboxPresetModel


class PluginModel(BaseModel):
    name: str
    kind: PluginKind | None = Field(None, description="Null when the plugin failed to load.")
    title: str
    description: str
    package: str | None = Field(None, description="Python distribution providing the plugin.")
    version: str | None
    error: str | None = Field(None, description="Why the plugin failed to load.")
    active: bool = Field(..., description="Used by this project right now.")
    configured: bool = Field(..., description="False when required settings are missing.")
    settings: dict[str, Any] = Field(
        default_factory=dict, description="Current settings (secrets masked, ${ENV} kept)."
    )
    settings_schema: dict[str, Any] | None = Field(
        None, description="JSON Schema of the settings (null = nothing to configure)."
    )
    settings_error: str | None = None
    settings_sandbox: SandboxPresetModel | None = Field(
        None, description="Settings that connect the plugin to its sandbox service, if any."
    )


class PluginSettingsRequest(BaseModel):
    settings: dict[str, Any] = Field(
        ..., description="New settings. Secret values are stored in .env; empty = keep."
    )


class PluginSelection(BaseModel):
    transform: str | None = Field(None, description="Active transform (ELT) plugin.")
    dashboards: list[str] | None = Field(
        None, description="Enabled dashboard providers in order (null = all installed)."
    )


class FormFieldModel(BaseModel):
    name: str
    label: str
    kind: Literal["text", "number", "password", "select", "checkbox"]
    required: bool
    default: str | None
    placeholder: str | None
    help: str | None
    options: list[str]
    secret: bool


class ConnectorModel(BaseModel):
    key: str = Field(..., description="Id to pass as `connector` to POST /api/connections.")
    plugin: str
    title: str
    description: str
    schemes: list[str]
    strategy: str
    fields: list[FormFieldModel]
    sandbox: SandboxPresetModel | None = Field(
        None, description="Form values that connect to the local sandbox, if it has a preset."
    )


class DashboardProviderModel(BaseModel):
    name: str
    title: str
    mode: Literal["native", "webview"]
    home_url: str | None = Field(None, description="webview: base URL of the tool.")
    error: str | None = Field(None, description="Why the provider could not start.")


class DashboardEntryModel(BaseModel):
    id: str
    title: str
    description: str | None
    url: str | None = Field(None, description="webview: page to embed; null for native.")
    widget_count: int | None
    error: str | None

"""Plugin contract: what a separately installed package contributes to Platybus.

A plugin is a Python distribution exposing a :class:`Plugin` object through the
``platybus.plugins`` entry-point group::

    [project.entry-points."platybus.plugins"]
    postgres = "platybus_postgres:plugin"

The core ships no connectors, transform engines or dashboard providers of its own — it
only defines the contracts below and discovers whatever is installed (see ADR 0004).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from platybus.connectors.base import Connector

if TYPE_CHECKING:
    from fastapi import APIRouter

    from platybus.assistant.base import AssistantProviderSpec
    from platybus.datasets import DatasetSpec
    from platybus.plugins.dashboards import DashboardProvider, ProviderContext
    from platybus.plugins.transform import TransformEngine
    from platybus.sandbox.base import SandboxService
    from platybus.stores.base import SandboxPreset, StoreSpec

PluginKind = Literal["connector", "transform", "dashboards", "store", "datasets", "assistant"]
FieldKind = Literal["text", "number", "password", "select", "checkbox"]

#: Where a form value goes in the connection URL (see :func:`platybus.plugins.forms.build_url`).
#: ``query:<param>`` adds a query-string option; ``url`` is the whole URL typed as is.
UrlPart = str


@dataclass(frozen=True)
class FormField:
    """One input of the "add connection" form rendered by the UI."""

    name: str
    label: str
    part: UrlPart
    kind: FieldKind = "text"
    required: bool = False
    default: str | None = None
    placeholder: str | None = None
    help: str | None = None
    options: tuple[str, ...] = ()
    #: Secret values never reach ``connections.yml``: they are stored in the project's
    #: ``.env`` and referenced from the URL as ``${VAR}``.
    secret: bool = False


@dataclass(frozen=True)
class ConnectorSpec:
    """A connector class plus the metadata the UI needs to offer it."""

    cls: type[Connector]
    #: Stable id shown in the UI and used by ``POST /api/connections`` (usually the
    #: primary URL scheme, e.g. ``postgres``).
    key: str
    title: str
    description: str = ""
    fields: tuple[FormField, ...] = ()
    #: Custom URL builder for forms the generic one cannot express.
    build_url: Callable[[Mapping[str, str]], str] | None = None
    #: Form values that connect to the local sandbox (see :mod:`platybus.sandbox`).
    sandbox: SandboxPreset | None = None

    @property
    def schemes(self) -> tuple[str, ...]:
        return tuple(self.cls.scheme)

    @property
    def scheme(self) -> str:
        return self.cls.scheme[0]


@dataclass(frozen=True)
class Plugin:
    """Everything one plugin contributes.

    ``kind`` is the plugin's main role (how it is grouped in listings). A plugin may
    still fill fields of other roles, e.g. a connector plugin that also offers a
    store type and a sandbox service for the same system.
    """

    name: str
    kind: PluginKind
    title: str
    description: str = ""
    #: kind ``connector``: the connectors this plugin provides.
    connectors: tuple[ConnectorSpec, ...] = ()
    #: kind ``transform``: factory of the model/ELT engine.
    transform: Callable[[], TransformEngine] | None = None
    #: kind ``dashboards``: factory of the dashboard provider for a running server.
    dashboards: Callable[[ProviderContext], DashboardProvider] | None = None
    #: Store types (lakehouse formats, warehouses) this plugin provides.
    stores: tuple[StoreSpec, ...] = ()
    #: Sample datasets this plugin provides.
    datasets: tuple[DatasetSpec, ...] = ()
    #: Sandbox containers this plugin provides (emulators of its systems).
    sandbox: tuple[SandboxService, ...] = ()
    #: LLM providers of the project assistant (kind ``assistant``).
    assistants: tuple[AssistantProviderSpec, ...] = ()
    #: Skills offered in the skills marketplace: a package-relative resource directory
    #: holding one folder per skill with a ``SKILL.md``, e.g. ``("platybus_skills", "skills")``.
    skills: tuple[str, str] | None = None
    #: Pydantic model of ``plugins.settings.<name>`` in ``platybus.yml`` (optional).
    settings_model: type[BaseModel] | None = None
    #: Settings that point the plugin at its sandbox service (e.g. a local Superset); the
    #: Plugins page offers them as "Use sandbox".
    settings_sandbox: SandboxPreset | None = None
    #: Extra API routers (imported lazily, only when the server starts).
    routers: Callable[[], Sequence[APIRouter]] | None = None
    #: Spec models exported by ``platybus dev schema`` (file stem → model).
    schemas: Mapping[str, type[BaseModel]] = field(default_factory=dict)
    #: Files copied into new projects by ``platybus init`` when this plugin is the
    #: active one of its kind: a package-relative resource directory, e.g.
    #: ``("platybus_dbt", "template")``.
    template: tuple[str, str] | None = None
    #: Free what the plugin holds for one project directory (child processes, open
    #: files) — called when the project is closed, e.g. before it is deleted.
    release: Callable[[Path], None] | None = None


@dataclass(frozen=True)
class LoadedPlugin:
    """A discovered plugin with its distribution metadata (or the reason it failed)."""

    name: str
    plugin: Plugin | None
    package: str | None = None
    version: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.plugin is not None


def validate_settings(plugin: Plugin, raw: Mapping[str, Any] | None) -> BaseModel | None:
    """Validate ``plugins.settings.<name>`` with the plugin's model (``None`` if it has none)."""
    if plugin.settings_model is None:
        return None
    from platybus.config.loader import validate_model

    return validate_model(
        plugin.settings_model,
        dict(raw or {}),
        source=f"platybus.yml: plugins.settings.{plugin.name}",
    )

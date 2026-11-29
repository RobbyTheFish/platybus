"""Hub services: project summaries and provisioning ("Create project").

Provisioning is what the UI wizard and ``platybus projects create`` run: create the
project from a template, configure its store, transform engine and sources, open it,
and optionally load a sample dataset. A store that cannot be opened rolls the whole
project back; unreachable sources and failed sample loads are only reported.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from platybus.config.loader import Project
from platybus.connectors import manage as connections
from platybus.connectors.base import ConnectionCheck
from platybus.datasets import DatasetResult, dataset_spec, load_dataset
from platybus.engine import Engine
from platybus.errors import InvalidRequestError, NotFoundError, PlatybusError
from platybus.hub.core import Hub, ProjectRef, validate_project_id
from platybus.log import get_logger
from platybus.plugins import manage as plugin_manage
from platybus.plugins.registry import (
    DEFAULT_TRANSFORM_ORDER,
    active_transform_name,
    connector_spec,
    get_plugin,
    plugins_of,
)
from platybus.stores import manage as stores_manage
from platybus.stores.base import SandboxPreset
from platybus.stores.registry import store_spec

log = get_logger(__name__)

#: Template names of the API -> scaffold templates.
TEMPLATES = {"empty": "empty", "demo": "default"}


class OpenProject(Protocol):
    """An open project (the server's per-project context satisfies this)."""

    project: Project
    engine: Engine


class ProjectRuntime(Protocol):
    """Opens and closes projects of a hub (the server's ``HubContext``)."""

    hub: Hub

    def get(self, project_id: str) -> Any: ...

    def close(self, project_id: str) -> None: ...


@dataclass(frozen=True)
class ProjectSummary:
    id: str
    title: str
    path: str
    external: bool
    description: str | None = None
    labels: dict[str, str] = field(default_factory=dict)
    #: ``ready`` (open), ``closed`` (not opened yet) or ``error``.
    status: str = "closed"
    error: str | None = None
    store_name: str | None = None
    store_type: str | None = None
    transform: str | None = None


@dataclass(frozen=True)
class StoreRequest:
    type: str
    name: str = "lake"
    settings: Mapping[str, Any] = field(default_factory=dict)
    #: Use the store type's sandbox preset instead of ``settings``.
    sandbox: bool = False


@dataclass(frozen=True)
class SourceRequest:
    name: str
    connector: str
    values: Mapping[str, Any] = field(default_factory=dict)
    description: str | None = None
    sandbox: bool = False


@dataclass(frozen=True)
class DatasetRequest:
    name: str
    schema: str | None = None
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProjectRequest:
    id: str
    title: str | None = None
    description: str | None = None
    labels: Mapping[str, str] = field(default_factory=dict)
    #: ``empty`` (skeleton only) or ``demo`` (a small runnable pipeline).
    template: str = "empty"
    #: A bundled example (e.g. ``jaffle-shop``) instead of a template.
    example: str | None = None
    store: StoreRequest | None = None
    transform: str | None = None
    sources: tuple[SourceRequest, ...] = ()
    dataset: DatasetRequest | None = None


@dataclass
class ProvisionResult:
    project_id: str
    warnings: list[str] = field(default_factory=list)
    store_check: stores_manage.StoreCheck | None = None
    source_checks: dict[str, ConnectionCheck] = field(default_factory=dict)
    dataset: DatasetResult | None = None
    dataset_error: str | None = None


def summarize(ref: ProjectRef, status: str = "closed", error: str | None = None) -> ProjectSummary:
    """Summary of a project from its files (never opens stores)."""
    from platybus.config.loader import load_project

    base = ProjectSummary(
        id=ref.id, title=ref.id, path=str(ref.path), external=ref.external, status=status
    )
    if ref.error:
        return ProjectSummary(**{**base.__dict__, "status": "error", "error": ref.error})
    try:
        project = load_project(ref.path)
    except PlatybusError as exc:
        return ProjectSummary(**{**base.__dict__, "status": "error", "error": exc.message})
    store = project.stores.get(project.default_store)
    try:
        transform = active_transform_name(project)
    except PlatybusError:
        transform = project.config.plugins.transform
    return ProjectSummary(
        id=ref.id,
        title=project.title,
        path=str(ref.path),
        external=ref.external,
        description=project.config.description,
        labels=dict(project.config.labels),
        status=status,
        error=error,
        store_name=project.default_store,
        store_type=store.type if store else None,
        transform=transform,
    )


def _pick_transform(requested: str | None, allowed: tuple[str, ...] | None) -> str | None:
    """The transform engine to record for a new project (``None`` = keep the default)."""
    installed = [p.name for p in plugins_of("transform")]
    if requested is not None:
        if requested not in installed:
            # also covers a plugin of another kind with that name (e.g. the spark connector)
            raise NotFoundError(
                f"unknown transform engine '{requested}' "
                f"(installed: {', '.join(sorted(installed)) or 'none'})"
            )
        get_plugin(requested, "transform")
        if allowed is not None and requested not in allowed:
            raise InvalidRequestError(
                f"transform engine '{requested}' does not support this store type "
                f"(supported: {', '.join(allowed)})"
            )
        return requested
    if allowed is None:
        return None
    ordered = [n for n in DEFAULT_TRANSFORM_ORDER if n in installed] + sorted(installed)
    for name in ordered:
        if name in allowed:
            return name
    raise InvalidRequestError(
        f"no installed transform engine supports this store type (needs one of: "
        f"{', '.join(allowed)})"
    )


def _sandbox_settings(preset: SandboxPreset | None, what: str, project: str) -> dict[str, Any]:
    if preset is None:
        raise InvalidRequestError(f"{what} has no sandbox preset")
    return preset.settings_for(project)


def provision_project(runtime: ProjectRuntime, request: ProjectRequest) -> ProvisionResult:
    """Create and configure a project; see the module docstring for the failure rules."""
    hub = runtime.hub
    validate_project_id(request.id)
    if request.template not in TEMPLATES:
        raise InvalidRequestError(
            f"unknown template '{request.template}' (available: {', '.join(TEMPLATES)})"
        )
    # Validate everything that can be validated before touching the disk.
    store_request = request.store
    spec = store_spec(store_request.type) if store_request else None
    if store_request is not None:
        stores_manage.validate_store_name(store_request.name)
    transform = _pick_transform(request.transform, spec.transforms if spec else None)
    for source in request.sources:
        connector_spec(source.connector)
        connections.validate_name(source.name)
    if request.dataset is not None:
        dataset_spec(request.dataset.name)

    project = hub.create_project(
        request.id,
        title=request.title,
        description=request.description,
        labels=request.labels,
        template=TEMPLATES[request.template],
        example=request.example,
        transform=transform,
    )
    result = ProvisionResult(project_id=request.id)
    try:
        if store_request is not None and spec is not None:
            settings = (
                _sandbox_settings(spec.sandbox, f"store type '{spec.key}'", request.id)
                if store_request.sandbox
                else dict(store_request.settings)
            )
            # A new project gets exactly the requested store (not the implicit default too).
            empty = Project(
                root=project.root,
                config=project.config,
                connections=project.connections,
                environ=project.environ,
                stores={},
                default_store=store_request.name,
            )
            stores_manage.add_store(
                empty, store_request.name, store_request.type, settings, make_default=True
            )
        if transform is not None:
            plugin_manage.set_selection(project, transform=transform)
        for source in request.sources:
            cspec = connector_spec(source.connector)
            values = (
                _sandbox_settings(cspec.sandbox, f"connector '{cspec.key}'", request.id)
                if source.sandbox
                else dict(source.values)
            )
            added = plugin_manage.add_connection_from_form(
                project, source.connector, source.name, values, description=source.description
            )
            result.warnings.extend(f"{source.name}: {w}" for w in added.warnings)
        ctx: OpenProject = runtime.get(request.id)
    except PlatybusError:
        runtime.close(request.id)
        try:
            hub.remove_project(request.id, purge=True)
        except (PlatybusError, OSError):  # pragma: no cover - best effort rollback
            log.exception("could not roll back project", project=request.id)
        raise

    result.store_check = stores_manage.check_store(ctx.engine, ctx.engine.primary.name)
    for source in request.sources:
        result.source_checks[source.name] = connections.test_connection(
            ctx.project, ctx.engine, source.name
        )
    if request.dataset is not None:
        try:
            result.dataset = load_dataset(
                ctx.engine,
                ctx.project,
                request.dataset.name,
                schema=request.dataset.schema,
                options=request.dataset.options,
            )
        except PlatybusError as exc:
            result.dataset_error = exc.message
    return result

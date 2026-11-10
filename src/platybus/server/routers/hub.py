"""Hub-level API: projects, the service catalog and sample datasets.

Paths here are not project-scoped: ``/api/hub``, ``/api/projects``, ``/api/services``,
``/api/datasets``. Everything inside a project lives under
``/api/projects/{project_id}/...``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from platybus import __version__
from platybus.datasets import DatasetResult, DatasetSpec, dataset_specs
from platybus.errors import PlatybusError
from platybus.hub import service as hub_service
from platybus.hub import set_project_metadata
from platybus.plugins.registry import plugins_of
from platybus.scaffold import available_examples
from platybus.server.context import HubContext, get_hub
from platybus.server.routers.plugins import list_connectors
from platybus.server.routers.stores import store_models, store_type_model
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.connections import ConnectionCheckModel
from platybus.server.schemas.hub import (
    DashboardTypeModel,
    DatasetModel,
    DatasetResultModel,
    DatasetTableModel,
    HubInfo,
    ProjectCounts,
    ProjectCreate,
    ProjectCreated,
    ProjectDetail,
    ProjectSummary,
    ProjectUpdate,
    ServiceCatalog,
    StoreRefModel,
    TemplateModel,
    TransformTypeModel,
)
from platybus.server.schemas.stores import StoreCheckModel
from platybus.stores import store_specs

router = APIRouter(tags=["hub"])
Hub = Annotated[HubContext, Depends(get_hub)]
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
}

TEMPLATES = (
    TemplateModel(
        key="empty",
        title="Empty project",
        description="Only the skeleton: add sources, ingestion jobs and models yourself.",
    ),
    TemplateModel(
        key="demo",
        title="Demo pipeline",
        description="A small runnable pipeline: a CSV seed, two models, checks and a dashboard.",
    ),
)


def dataset_model(spec: DatasetSpec) -> DatasetModel:
    return DatasetModel(
        key=spec.key,
        title=spec.title,
        description=spec.description,
        size=spec.size,
        default_schema=spec.default_schema,
        tables=[DatasetTableModel(name=t.name, description=t.description) for t in spec.tables],
        options_schema=(
            spec.options_model.model_json_schema() if spec.options_model is not None else None
        ),
    )


def dataset_result_model(result: DatasetResult) -> DatasetResultModel:
    return DatasetResultModel(
        dataset=result.dataset,
        store=result.store,
        schema=result.schema,
        tables=result.tables,
        elapsed_ms=result.elapsed_ms,
    )


def _summary(hub: HubContext, project_id: str) -> hub_service.ProjectSummary:
    status, error = hub.status(project_id)
    return hub_service.summarize(hub.hub.ref(project_id), status, error)


def _summary_model(summary: hub_service.ProjectSummary) -> ProjectSummary:
    return ProjectSummary(
        id=summary.id,
        title=summary.title,
        description=summary.description,
        labels=summary.labels,
        path=summary.path,
        external=summary.external,
        status=summary.status,  # type: ignore[arg-type]
        error=summary.error,
        store=(
            StoreRefModel(name=summary.store_name, type=summary.store_type)
            if summary.store_name and summary.store_type
            else None
        ),
        transform=summary.transform,
    )


def _detail(hub: HubContext, project_id: str) -> ProjectDetail:
    """Open the project and describe it (stores with live status, object counts)."""
    from platybus.connectors.manage import current_connections
    from platybus.etl.specs import scan_pipelines
    from platybus.plugins.registry import load_transform

    ctx = hub.get(project_id)
    summary = _summary_model(_summary(hub, project_id))
    stores = store_models(ctx)
    try:
        models = len(load_transform(ctx.project).models())
    except PlatybusError:
        models = 0
    counts = ProjectCounts(
        sources=len(current_connections(ctx.project)),
        pipelines=len(scan_pipelines(ctx.project)),
        models=models,
        stores=len(stores),
    )
    return ProjectDetail(**summary.model_dump(), stores=stores, counts=counts)


@router.get("/api/hub", response_model=HubInfo)
def hub_info(hub: Hub) -> HubInfo:
    """The hub this server runs."""
    return HubInfo(
        name=hub.hub.name,
        title=hub.hub.title,
        version=__version__,
        single=hub.hub.is_single,
        default_project=hub.default_id(),
        projects=len(hub.hub.refs()),
        auth=bool(hub.hub.config.server.token),
    )


@router.get("/api/projects", response_model=list[ProjectSummary])
def list_projects(hub: Hub) -> list[ProjectSummary]:
    """Projects of the hub (read from their files; stores are not opened)."""
    return [
        _summary_model(hub_service.summarize(ref, *hub.status(ref.id))) for ref in hub.hub.refs()
    ]


@router.post("/api/projects", response_model=ProjectCreated, status_code=201, responses=_ERRORS)
def create_project(body: ProjectCreate, hub: Hub) -> ProjectCreated:
    """Create a project and its first services: store, transform engine, sources, sample data.

    Nothing is left behind if the store cannot be opened. Unreachable sources and a failed
    sample load are reported in the response instead.
    """
    request = hub_service.ProjectRequest(
        id=body.id,
        title=body.title,
        description=body.description,
        labels=body.labels,
        template=body.template,
        example=body.example,
        store=(
            hub_service.StoreRequest(
                type=body.store.type,
                name=body.store.name,
                settings=body.store.settings,
                sandbox=body.store.sandbox,
            )
            if body.store is not None
            else None
        ),
        transform=body.transform,
        sources=tuple(
            hub_service.SourceRequest(
                name=s.name,
                connector=s.connector,
                values=s.values,
                description=s.description,
                sandbox=s.sandbox,
            )
            for s in body.sources
        ),
        dataset=(
            hub_service.DatasetRequest(
                name=body.dataset.name or "",
                schema=body.dataset.schema_name,
                options=body.dataset.options,
            )
            if body.dataset is not None
            else None
        ),
    )
    result = hub_service.provision_project(hub, request)
    check = result.store_check
    return ProjectCreated(
        project=_detail(hub, result.project_id),
        warnings=result.warnings,
        store_check=(
            StoreCheckModel(
                name=check.name, ok=check.ok, message=check.message, latency_ms=check.latency_ms
            )
            if check is not None
            else None
        ),
        source_checks=[
            ConnectionCheckModel(
                name=name,
                ok=c.ok,
                message=c.message,
                latency_ms=c.latency_ms,
                details=dict(c.details),
            )
            for name, c in result.source_checks.items()
        ],
        dataset=dataset_result_model(result.dataset) if result.dataset is not None else None,
        dataset_error=result.dataset_error,
    )


@router.get("/api/projects/{project_id}", response_model=ProjectDetail, responses=_ERRORS)
def get_project(project_id: str, hub: Hub) -> ProjectDetail:
    """One project with its stores and object counts (opens the project)."""
    return _detail(hub, project_id)


@router.patch("/api/projects/{project_id}", response_model=ProjectSummary, responses=_ERRORS)
def update_project(project_id: str, body: ProjectUpdate, hub: Hub) -> ProjectSummary:
    """Change the display name, description or labels (the id is immutable)."""
    ref = hub.hub.ref(project_id)
    set_project_metadata(
        ref.path, title=body.title, description=body.description, labels=body.labels
    )
    ctx = hub.peek(project_id)
    if ctx is not None:
        from platybus.server.providers import reload_project

        reload_project(ctx)
    return _summary_model(_summary(hub, project_id))


@router.delete("/api/projects/{project_id}", status_code=204, responses=_ERRORS)
def delete_project(
    project_id: str,
    hub: Hub,
    purge: Annotated[
        bool,
        Query(description="Required: confirms deleting the project directory and local data."),
    ] = False,
) -> Response:
    """Delete a project: its directory with pipelines, models and local data.

    Data in external stores (a Postgres warehouse, an Iceberg catalog, S3) is not touched.
    """
    hub.hub.ref(project_id)
    hub.close(project_id)
    hub.hub.remove_project(project_id, purge=purge)
    return Response(status_code=204)


@router.get("/api/services", response_model=ServiceCatalog)
def service_catalog() -> ServiceCatalog:
    """Everything that can be enabled in a project: store types, transform engines,
    connectors, dashboard providers, sample datasets and project templates."""
    return ServiceCatalog(
        stores=[store_type_model(s) for s in store_specs()],
        transforms=[
            TransformTypeModel(name=p.name, title=p.title, description=p.description)
            for p in sorted(plugins_of("transform"), key=lambda p: p.name)
        ],
        connectors=list_connectors(),
        dashboards=[
            DashboardTypeModel(
                name=p.name,
                title=p.title,
                description=p.description,
                configurable=p.settings_model is not None,
            )
            for p in sorted(plugins_of("dashboards"), key=lambda p: (p.name != "native", p.name))
        ],
        datasets=[dataset_model(s) for s in dataset_specs()],
        templates=list(TEMPLATES),
        examples=available_examples(),
    )


@router.get("/api/datasets", response_model=list[DatasetModel])
def list_datasets() -> list[DatasetModel]:
    """Sample datasets that can be loaded into a project."""
    return [dataset_model(s) for s in dataset_specs()]

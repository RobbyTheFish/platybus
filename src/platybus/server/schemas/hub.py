"""Models for the hub: projects, the service catalog, sample datasets, project files."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from platybus.hub import PROJECT_ID_PATTERN
from platybus.server.schemas.connections import ConnectionCheckModel
from platybus.server.schemas.plugins import ConnectorModel
from platybus.server.schemas.stores import StoreCheckModel, StoreModel, StoreTypeModel


class HubInfo(BaseModel):
    name: str
    title: str
    version: str
    single: bool = Field(
        ..., description="True when the server runs one project directly (no hub.yml)."
    )
    default_project: str | None = Field(
        None, description="Project behind the un-scoped /api/* shortcuts."
    )
    projects: int
    auth: bool


class StoreRefModel(BaseModel):
    name: str
    type: str


class ProjectSummary(BaseModel):
    id: str
    title: str
    description: str | None
    labels: dict[str, str]
    path: str = Field(..., description="Project directory on the server.")
    external: bool = Field(..., description="Registered from outside the hub directory.")
    status: Literal["ready", "closed", "error"] = Field(
        ..., description="ready = open; closed = not opened yet; error = cannot be opened."
    )
    error: str | None
    store: StoreRefModel | None = Field(None, description="Primary store.")
    transform: str | None = Field(None, description="Active transform engine.")


class ProjectCounts(BaseModel):
    sources: int
    pipelines: int
    models: int
    stores: int


class ProjectDetail(ProjectSummary):
    stores: list[StoreModel]
    counts: ProjectCounts


class ProjectStoreCreate(BaseModel):
    name: str = Field("lake", pattern=r"^[a-z_][a-z0-9_]*$", max_length=63)
    type: str
    settings: dict[str, Any] = Field(default_factory=dict)
    sandbox: bool = Field(False, description="Use the store type's sandbox preset.")


class ProjectSourceCreate(BaseModel):
    name: str = Field(..., pattern=r"^[a-z_][a-z0-9_]*$", max_length=63)
    connector: str
    values: dict[str, Any] = Field(default_factory=dict)
    description: str | None = None
    sandbox: bool = Field(False, description="Use the connector's sandbox preset.")


class DatasetLoadRequest(BaseModel):
    name: str | None = Field(None, description="Dataset key (taken from the path if omitted).")
    schema_name: str | None = Field(
        None, alias="schema", description="Target schema (default: the dataset's own)."
    )
    options: dict[str, Any] = Field(default_factory=dict)

    model_config = {"populate_by_name": True}


class ProjectCreate(BaseModel):
    """Create a project and, optionally, its first services in one request."""

    id: str = Field(..., pattern=PROJECT_ID_PATTERN, description="Immutable project id.")
    title: str | None = Field(None, max_length=120)
    description: str | None = Field(None, max_length=2000)
    labels: dict[str, str] = Field(default_factory=dict)
    template: Literal["empty", "demo"] = Field(
        "empty", description="demo adds a small runnable pipeline with models."
    )
    example: str | None = Field(None, description="A bundled example, e.g. jaffle-shop.")
    store: ProjectStoreCreate | None = Field(
        None, description="Primary store (default: a local DuckLake)."
    )
    transform: str | None = Field(None, description="Transform engine (default: dbt).")
    sources: list[ProjectSourceCreate] = Field(default_factory=list)
    dataset: DatasetLoadRequest | None = Field(None, description="Sample dataset to load.")


class ProjectUpdate(BaseModel):
    title: str | None = Field(None, max_length=120)
    description: str | None = Field(None, max_length=2000)
    labels: dict[str, str] | None = None


class DatasetResultModel(BaseModel):
    dataset: str
    store: str
    schema_name: str = Field(..., alias="schema", serialization_alias="schema")
    tables: dict[str, int] = Field(..., description="Loaded tables and their row counts.")
    elapsed_ms: float

    model_config = {"populate_by_name": True}


class ProjectCreated(BaseModel):
    project: ProjectDetail
    warnings: list[str]
    store_check: StoreCheckModel | None
    source_checks: list[ConnectionCheckModel]
    dataset: DatasetResultModel | None
    dataset_error: str | None = Field(None, description="Why the sample data did not load.")


# ---------------------------------------------------------------------- service catalog
class TransformTypeModel(BaseModel):
    name: str
    title: str
    description: str


class DashboardTypeModel(BaseModel):
    name: str
    title: str
    description: str
    configurable: bool = Field(..., description="Needs settings (an external tool's URL).")


class DatasetTableModel(BaseModel):
    name: str
    description: str


class DatasetModel(BaseModel):
    key: str
    title: str
    description: str
    size: str
    default_schema: str
    tables: list[DatasetTableModel]
    options_schema: dict[str, Any] | None = Field(
        None, description="JSON Schema of the load options (null = none)."
    )


class TemplateModel(BaseModel):
    key: str
    title: str
    description: str


class ServiceCatalog(BaseModel):
    """Everything that can be enabled in a project, by plane."""

    stores: list[StoreTypeModel]
    transforms: list[TransformTypeModel]
    connectors: list[ConnectorModel]
    dashboards: list[DashboardTypeModel]
    datasets: list[DatasetModel]
    templates: list[TemplateModel]
    examples: list[str]


# ---------------------------------------------------------------------- project files
class FileEntryModel(BaseModel):
    path: str = Field(..., description="POSIX path relative to the project root.")
    kind: Literal["file", "dir"]
    size: int | None
    modified_at: datetime | None


class FileContentModel(BaseModel):
    path: str
    content: str
    size: int
    modified_at: datetime
    problems: list[str] = Field(..., description="Validation problems of the content.")


class FileWrite(BaseModel):
    path: str
    content: str
    create: bool = Field(True, description="Create the file if it does not exist.")

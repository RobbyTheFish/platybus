"""Models for stores: ``/api/projects/{project}/stores`` and the store type catalog."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class StoreCapabilitiesModel(BaseModel):
    replace_table: bool = Field(..., description="CREATE OR REPLACE TABLE is atomic.")
    views: bool = Field(..., description="Views exist; otherwise view models become tables.")
    merge: bool = Field(..., description="MERGE INTO is available.")
    snapshots: bool = Field(..., description="Snapshot listing and time travel.")


class SandboxPresetModel(BaseModel):
    services: list[str] = Field(..., description="Sandbox services that must be running.")
    settings: dict[str, Any] = Field(..., description="Settings that connect to them.")


class StoreTypeModel(BaseModel):
    """A store type that can be added to a project."""

    key: str
    title: str
    category: Literal["lakehouse", "warehouse"]
    description: str
    capabilities: StoreCapabilitiesModel
    settings_schema: dict[str, Any] | None = Field(
        None, description="JSON Schema of the settings (null = nothing to configure)."
    )
    transforms: list[str] | None = Field(
        None, description="Transform engines that work on this store (null = all)."
    )
    zero_config: bool = Field(..., description="Works with empty settings (local data).")
    sandbox: SandboxPresetModel | None = Field(
        None, description="Preset for the local sandbox, if the type has one."
    )


class StoreModel(BaseModel):
    """A store of a project."""

    name: str = Field(..., description="Catalog name in SQL: store.schema.table.")
    type: str
    title: str
    category: Literal["lakehouse", "warehouse"]
    primary: bool = Field(..., description="Target of pipelines and models.")
    status: Literal["ready", "error"]
    error: str | None
    capabilities: StoreCapabilitiesModel
    info: dict[str, str] = Field(..., description="Catalog, location, ... (secrets masked).")
    settings: dict[str, Any] = Field(..., description="As in stores.yml (secrets masked).")


class StoreCreate(BaseModel):
    name: str = Field("lake", pattern=r"^[a-z_][a-z0-9_]*$", max_length=63)
    type: str = Field(..., description="Store type key from the service catalog.")
    settings: dict[str, Any] = Field(
        default_factory=dict, description="Type-specific settings; secrets go to .env."
    )
    sandbox: bool = Field(False, description="Use the type's sandbox preset as settings.")
    make_default: bool = Field(False, description="Make it the primary store.")


class StoreCheckModel(BaseModel):
    name: str
    ok: bool
    message: str
    latency_ms: float

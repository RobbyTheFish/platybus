"""``/stores`` — the stores of a project (lakehouse formats and warehouses)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response

from platybus.config.loader import load_project
from platybus.errors import InvalidRequestError, PlatybusError
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.stores import (
    SandboxPresetModel,
    StoreCapabilitiesModel,
    StoreCheckModel,
    StoreCreate,
    StoreModel,
    StoreTypeModel,
)
from platybus.stores import StoreCapabilities, StoreSpec, create_store, manage, store_spec

router = APIRouter(prefix="/stores", tags=["stores"])
Ctx = Annotated[AppContext, Depends(get_context)]
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}


def capabilities_model(caps: StoreCapabilities) -> StoreCapabilitiesModel:
    return StoreCapabilitiesModel(
        replace_table=caps.replace_table,
        views=caps.views,
        merge=caps.merge,
        snapshots=caps.snapshots,
    )


def store_type_model(spec: StoreSpec) -> StoreTypeModel:
    return StoreTypeModel(
        key=spec.key,
        title=spec.title,
        category=spec.category,
        description=spec.description,
        capabilities=capabilities_model(spec.capabilities),
        settings_schema=(
            spec.settings_model.model_json_schema() if spec.settings_model is not None else None
        ),
        transforms=list(spec.transforms) if spec.transforms is not None else None,
        zero_config=spec.zero_config,
        sandbox=(
            SandboxPresetModel(
                services=list(spec.sandbox.services), settings=dict(spec.sandbox.settings)
            )
            if spec.sandbox is not None
            else None
        ),
    )


def store_model(info: manage.StoreInfo) -> StoreModel:
    return StoreModel(
        name=info.name,
        type=info.type,
        title=info.title,
        category=info.category,  # type: ignore[arg-type]
        primary=info.primary,
        status=info.status,  # type: ignore[arg-type]
        error=info.error,
        capabilities=capabilities_model(info.capabilities),
        info=info.info,
        settings=info.settings,
    )


def store_models(ctx: AppContext) -> list[StoreModel]:
    return [store_model(i) for i in manage.store_infos(ctx.project, ctx.engine)]


def _refresh(ctx: AppContext) -> None:
    """Re-read the project after ``stores.yml`` changed."""
    ctx.project = load_project(ctx.project.root)
    ctx.engine.project = ctx.project


@router.get("", response_model=list[StoreModel])
def list_stores(ctx: Ctx) -> list[StoreModel]:
    """Stores of the project, primary first, with their live status."""
    return store_models(ctx)


@router.post("", response_model=StoreModel, status_code=201, responses=_ERRORS)
def add_store(body: StoreCreate, ctx: Ctx) -> StoreModel:
    """Add a store and attach it. Nothing is saved if the store cannot be attached."""
    spec = store_spec(body.type)
    if body.sandbox and spec.sandbox is None:
        raise InvalidRequestError(f"store type '{spec.key}' has no sandbox preset")
    settings = (
        spec.sandbox.settings_for(ctx.project.name)
        if body.sandbox and spec.sandbox
        else dict(body.settings)
    )
    previous = ctx.project.stores_file.read_bytes() if ctx.project.stores_file.is_file() else None
    manage.add_store(ctx.project, body.name, body.type, settings, make_default=body.make_default)
    try:
        _refresh(ctx)
        ctx.engine.attach_store(create_store(ctx.project, body.name))
    except PlatybusError:
        # roll the file back so a broken store never lingers in the project
        if previous is None:
            ctx.project.stores_file.unlink(missing_ok=True)
        else:
            ctx.project.stores_file.write_bytes(previous)
        _refresh(ctx)
        raise
    if body.make_default and ctx.hub is not None:
        ctx = ctx.hub.reopen(ctx.project.name)
    for model in store_models(ctx):
        if model.name == body.name:
            return model
    raise InvalidRequestError(f"store '{body.name}' was not saved")  # pragma: no cover


@router.post("/{name}:test", response_model=StoreCheckModel, responses=_ERRORS)
def test_store(name: str, ctx: Ctx) -> StoreCheckModel:
    """Cheap health check; failures are reported with ``ok: false`` (not an error)."""
    check = manage.check_store(ctx.engine, name)
    return StoreCheckModel(
        name=check.name, ok=check.ok, message=check.message, latency_ms=check.latency_ms
    )


@router.post("/{name}:set-default", response_model=list[StoreModel], responses=_ERRORS)
def set_default(name: str, ctx: Ctx) -> list[StoreModel]:
    """Make a store the primary one: pipelines and models write to it from now on.

    Existing tables are not moved, and run history starts fresh in the new store's
    state. The project is reopened to apply the change.
    """
    ctx.engine.store(name)  # must exist and be attached
    manage.set_default_store(ctx.project, name)
    if ctx.hub is not None:
        ctx = ctx.hub.reopen(ctx.project.name)
    return store_models(ctx)


@router.delete("/{name}", status_code=204, responses=_ERRORS)
def remove_store(name: str, ctx: Ctx) -> Response:
    """Detach a secondary store and remove it from stores.yml (its data is kept)."""
    manage.remove_store(ctx.project, name)
    ctx.engine.detach_store(name)
    _refresh(ctx)
    return Response(status_code=204)

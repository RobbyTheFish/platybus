"""``/api/connections`` — external systems from ``connections.yml`` (URLs masked)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from platybus.config.secrets import mask
from platybus.connectors import manage
from platybus.plugins import manage as plugin_manage
from platybus.server.context import AppContext, get_context
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.connections import (
    ConnectionCheckModel,
    ConnectionCreate,
    ConnectionCreated,
    ConnectionModel,
    ConnectionObjectsModel,
)

router = APIRouter(prefix="/api/connections", tags=["connections"])
Ctx = Annotated[AppContext, Depends(get_context)]
_404: dict[int | str, dict[str, object]] = {404: {"model": ErrorResponse}}


def _model(info: manage.ConnectionInfo) -> ConnectionModel:
    return ConnectionModel(
        name=info.name,
        scheme=info.scheme,
        url=info.url,
        description=info.description,
        strategy=info.strategy,
    )


def _check(ctx: AppContext, name: str) -> ConnectionCheckModel:
    check = manage.test_connection(ctx.project, ctx.engine, name)
    return ConnectionCheckModel(
        name=name,
        ok=check.ok,
        message=mask(check.message),
        latency_ms=check.latency_ms,
        details={k: mask(v) for k, v in check.details.items()},
    )


@router.post(
    "",
    response_model=ConnectionCreated,
    status_code=201,
    responses={400: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def create_connection(body: ConnectionCreate, ctx: Ctx) -> ConnectionCreated:
    """Add a connection to connections.yml (from a connector form or a raw URL).

    Secrets typed into a form are written to the project's ``.env`` and only referenced
    from the URL. An unreachable source is still saved: see ``check``.
    """
    if body.url is not None:
        result = manage.add_connection(
            ctx.project, body.name, body.url, description=body.description, force=body.replace
        )
    else:
        result = plugin_manage.add_connection_from_form(
            ctx.project,
            body.connector or "",
            body.name,
            body.values or {},
            description=body.description,
            force=body.replace,
        )
    return ConnectionCreated(
        connection=_model(result.info),
        replaced=result.replaced,
        warnings=result.warnings,
        check=_check(ctx, body.name) if body.test else None,
    )


@router.delete("/{name}", status_code=204, responses=_404)
def delete_connection(name: str, ctx: Ctx) -> Response:
    """Remove a connection from connections.yml (its secrets stay in .env)."""
    manage.get_connection(ctx.project, name)
    manage.remove_connection(ctx.project, name)
    return Response(status_code=204)


@router.get("", response_model=list[ConnectionModel])
def list_connections(ctx: Ctx) -> list[ConnectionModel]:
    """Connections defined in ``connections.yml``."""
    return [_model(i) for i in manage.list_connections(ctx.project)]


@router.post("/{name}:test", response_model=ConnectionCheckModel, responses=_404)
def test_connection(name: str, ctx: Ctx) -> ConnectionCheckModel:
    """Cheap reachability check; failures are reported with ``ok: false`` (not an error)."""
    return _check(ctx, name)


@router.get(
    "/{name}/objects",
    response_model=ConnectionObjectsModel,
    responses={**_404, 502: {"model": ErrorResponse}},
)
def list_objects(
    name: str,
    ctx: Ctx,
    prefix: Annotated[str, Query(description="Only names starting with this prefix.")] = "",
) -> ConnectionObjectsModel:
    """Tables of a database connection or object keys of a store connection."""
    objects = manage.list_objects(ctx.project, ctx.engine, name, prefix)
    return ConnectionObjectsModel(name=name, prefix=prefix, objects=objects)


@router.get("/{name}", response_model=ConnectionModel, responses=_404)
def get_connection(name: str, ctx: Ctx) -> ConnectionModel:
    """One connection."""
    return _model(manage.get_connection(ctx.project, name))

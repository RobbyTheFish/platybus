"""``/datasets/{name}:load`` — load a sample dataset into a project."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from platybus.datasets import load_dataset
from platybus.server.context import AppContext, get_context
from platybus.server.routers.hub import dataset_result_model
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.hub import DatasetLoadRequest, DatasetResultModel

router = APIRouter(prefix="/datasets", tags=["datasets"])
Ctx = Annotated[AppContext, Depends(get_context)]


@router.post(
    "/{name}:load",
    response_model=DatasetResultModel,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def load(name: str, ctx: Ctx, body: DatasetLoadRequest | None = None) -> DatasetResultModel:
    """Load a sample dataset into a schema of the project's primary store.

    Existing tables of the dataset in that schema are replaced.
    """
    req = body or DatasetLoadRequest()  # type: ignore[call-arg]
    result = load_dataset(
        ctx.engine, ctx.project, name, schema=req.schema_name, options=req.options
    )
    return dataset_result_model(result)

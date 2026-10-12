"""OpenAPI document generation without starting the server."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from platybus import __version__
from platybus.server.routers import all_routers


def openapi_document() -> dict[str, Any]:
    """OpenAPI schema of all API routers (no project or engine needed)."""
    app = FastAPI(title="Platybus API", version=__version__)
    for router in all_routers():
        app.include_router(router)
    doc: dict[str, Any] = get_openapi(
        title="Platybus API",
        version=__version__,
        description="Lakehouse SQL, catalog, pipelines and dashboards.",
        routes=app.routes,
    )
    return doc

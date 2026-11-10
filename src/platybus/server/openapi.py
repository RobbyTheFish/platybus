"""OpenAPI document generation without starting the server."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from platybus import __version__
from platybus.server.routers import mount_routers


def openapi_document() -> dict[str, Any]:
    """OpenAPI schema of the hub and project-scoped API (no hub or engine needed).

    The default-project shortcuts under ``/api/*`` are not part of the document.
    """
    app = FastAPI(title="Platybus API", version=__version__)
    mount_routers(app, shortcuts=False)
    doc: dict[str, Any] = get_openapi(
        title="Platybus API",
        version=__version__,
        description="A hub of data projects: stores, ingestion, transforms, SQL and "
        "dashboards. Project resources live under /api/projects/{project_id}/.",
        routes=app.routes,
    )
    return doc

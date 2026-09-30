"""API routers. New routers are added to :data:`ROUTERS` (order = OpenAPI order)."""

from __future__ import annotations

from fastapi import APIRouter

from platybus.server.routers import catalog, dashboards, health, sql

ROUTERS: list[APIRouter] = [
    health.router,
    sql.router,
    catalog.router,
    dashboards.router,
]

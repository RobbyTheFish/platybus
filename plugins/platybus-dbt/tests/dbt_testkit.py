"""Helpers shared by the dbt plugin tests (a uniquely named module, not a conftest)."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from platybus.config import Project, load_project


def as_dbt(project: Project) -> Project:
    """``project`` with the dbt engine selected regardless of the caller's environment."""
    return dataclasses.replace(project, environ={**project.environ, "PLATYBUS_TRANSFORM": "dbt"})


def load_dbt_project(root: Path) -> Project:
    return as_dbt(load_project(root))


def write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def model_node(
    name: str,
    schema: str,
    *,
    parents: tuple[str, ...] = (),
    materialized: str = "view",
    tags: tuple[str, ...] = (),
    alias: str | None = None,
    unique_key: Any = None,
    project: str = "shop",
) -> dict[str, Any]:
    """A model entry of ``manifest.json`` with the fields the plugin reads."""
    return {
        "unique_id": f"model.{project}.{name}",
        "resource_type": "model",
        "name": name,
        "alias": alias or name,
        "schema": schema,
        "database": "lake",
        "package_name": project,
        "fqn": [project, schema, name],
        "original_file_path": f"models\\{schema}\\{name}.sql",
        "raw_code": f"select 1 as id -- {name}",
        "tags": list(tags),
        "config": {"materialized": materialized, "unique_key": unique_key, "tags": list(tags)},
        "depends_on": {"nodes": list(parents)},
    }


def data_test_node(
    name: str,
    *,
    parents: tuple[str, ...],
    attached: str | None = None,
    severity: str = "ERROR",
    project: str = "shop",
) -> dict[str, Any]:
    return {
        "unique_id": f"test.{project}.{name}",
        "resource_type": "test",
        "name": name,
        "fqn": [project, name],
        "config": {"severity": severity},
        "attached_node": attached,
        "depends_on": {"nodes": list(parents)},
    }


def sample_manifest() -> dict[str, Any]:
    """customers/orders marts on three staging views, one of them reading two sources."""
    nodes = [
        model_node("stg_orders", "staging", parents=("source.shop.raw.orders",)),
        model_node("stg_customers", "staging", parents=("source.shop.raw.customers",)),
        model_node(
            "orders",
            "marts",
            parents=("model.shop.stg_orders",),
            materialized="incremental",
            tags=("finance",),
            unique_key="order_id",
        ),
        model_node(
            "customers",
            "marts",
            parents=("model.shop.orders", "model.shop.stg_customers"),
            materialized="table",
        ),
        data_test_node(
            "not_null_orders_order_id", parents=("model.shop.orders",), attached="model.shop.orders"
        ),
        data_test_node(
            "relationships_orders_customers",
            parents=("model.shop.orders", "model.shop.customers"),
            attached="model.shop.orders",
            severity="warn",
        ),
        data_test_node(
            "assert_totals_match", parents=("model.shop.orders", "model.shop.customers")
        ),
        data_test_node(
            "source_not_null_raw_orders_id",
            parents=("source.shop.raw.orders",),
            attached="source.shop.raw.orders",
        ),
    ]
    return {
        "metadata": {"project_name": "shop"},
        "nodes": {n["unique_id"]: n for n in nodes},
        "sources": {
            "source.shop.raw.orders": {
                "source_name": "raw",
                "name": "orders",
                "schema": "raw",
                "identifier": "orders",
            },
            "source.shop.raw.customers": {
                "source_name": "raw",
                "name": "customers",
                "schema": "landing",
                "identifier": "crm_customers",
            },
        },
    }

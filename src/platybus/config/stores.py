"""``stores.yml`` — the stores of a project.

::

    default: lake
    stores:
      lake: { type: ducklake }
      wh:
        type: postgres
        url: postgres://dwh:${WH_PASSWORD}@db.local:5432/dwh

Settings keep their ``${ENV}`` references; they are resolved when a store is opened, so
a missing secret for one store never breaks the others. Without the file a project has
one implicit DuckLake store configured by ``storage:`` / ``catalog:`` in ``platybus.yml``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from platybus.config.base import StrictModel
from platybus.config.project import IDENT_PATTERN

STORES_FILE = "stores.yml"
#: Catalog names DuckDB or Platybus reserve.
RESERVED_STORE_NAMES = frozenset({"main", "memory", "system", "temp", "platybus_system"})

_HEADER = (
    "# Stores of this project (where tables live). Managed by `platybus stores` and the UI.\n"
    "# Secrets belong in .env and are referenced as ${VAR}.\n"
)

StoreName = Annotated[str, Field(pattern=IDENT_PATTERN, max_length=63)]


class StoreConfig(BaseModel):
    """One store: its type plus type-specific settings."""

    model_config = ConfigDict(extra="allow", frozen=True)

    type: str = Field(..., min_length=1, description="Store type, e.g. ducklake or iceberg.")

    @property
    def settings(self) -> dict[str, Any]:
        return dict(self.model_extra or {})


class StoresFile(StrictModel):
    """Root model of ``stores.yml``."""

    default: StoreName | None = Field(
        None, description="Primary store: target of pipelines and models (default: the first)."
    )
    stores: dict[StoreName, StoreConfig] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> StoresFile:
        reserved = RESERVED_STORE_NAMES & set(self.stores)
        if reserved:
            raise ValueError(f"reserved store name(s): {', '.join(sorted(reserved))}")
        if self.default is not None and self.default not in self.stores:
            raise ValueError(f"default store '{self.default}' is not defined")
        return self

    @property
    def primary(self) -> str | None:
        if self.default:
            return self.default
        return next(iter(self.stores), None)


def dump_stores(path: Path, stores: StoresFile) -> None:
    """Write ``stores.yml`` (machine-managed file with a fixed header)."""
    data: dict[str, Any] = {}
    if stores.primary:
        data["default"] = stores.primary
    data["stores"] = {
        name: {"type": cfg.type, **cfg.settings} for name, cfg in stores.stores.items()
    }
    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(_HEADER + body, encoding="utf-8")
    tmp.replace(path)

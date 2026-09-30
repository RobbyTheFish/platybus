"""Resolve where storage and the catalog live for the current process.

Precedence: environment (``PLATYBUS_STORAGE_URL``, ``PLATYBUS_CATALOG_URL``, set by the
full-mode compose file) → ``platybus.yml`` → built-in lite defaults under ``.platybus/``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from platybus.config.loader import Project
from platybus.errors import ConfigError

Mode = Literal["lite", "full"]
MODES: tuple[Mode, ...] = ("lite", "full")

#: Sub-directories of the store root (see docs/ARCHITECTURE.md, "Data layout").
LAKE_PREFIX = "lake/"
STAGING_PREFIX = "staging/"
EXPORTS_PREFIX = "exports/"


@dataclass(frozen=True)
class Runtime:
    mode: Mode
    storage_url: str
    catalog_url: str
    catalog_name: str


def _mode(value: str | None) -> Mode:
    if value is None or value == "":
        return "lite"
    if value not in MODES:
        raise ConfigError(f"invalid mode {value!r} (expected lite or full)")
    return value


def resolve_runtime(project: Project, mode: Mode | None = None) -> Runtime:
    env = project.environ
    resolved = mode or _mode(env.get("PLATYBUS_MODE"))
    storage = env.get("PLATYBUS_STORAGE_URL") or project.config.storage.url
    catalog = env.get("PLATYBUS_CATALOG_URL") or project.config.catalog.url
    if resolved == "full" and not (storage and catalog):
        raise ConfigError(
            "full mode needs PLATYBUS_STORAGE_URL and PLATYBUS_CATALOG_URL "
            "(they are set by the generated compose file; use `platybus up`)"
        )
    if not storage:
        storage = (project.state_dir / "data").resolve().as_uri() + "/"
    if not catalog:
        catalog = "sqlite:///" + (project.state_dir / "catalog.sqlite").resolve().as_posix()
    return Runtime(
        mode=resolved,
        storage_url=storage,
        catalog_url=catalog,
        catalog_name=project.config.catalog.name,
    )

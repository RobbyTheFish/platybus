"""Locate and load a Platybus project from disk."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from platybus.config.connections import ConnectionConfig, ConnectionsFile
from platybus.config.env import build_environ, interpolate_tree
from platybus.config.project import PlatybusConfig
from platybus.config.stores import STORES_FILE, StoreConfig, StoresFile
from platybus.errors import ConfigError, NotFoundError, ProjectNotFoundError

PROJECT_FILE = "platybus.yml"
CONNECTIONS_FILE = "connections.yml"
#: Plugin selection and settings written by the UI; overrides ``plugins:`` in platybus.yml.
PLUGINS_FILE = "plugins.yml"
STATE_DIR = ".platybus"

M = TypeVar("M", bound=BaseModel)


def read_yaml(path: Path) -> Any:
    """Parse a YAML file, turning syntax errors into :class:`ConfigError`."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"{path.name}: file not found") from exc
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f":{mark.line + 1}:{mark.column + 1}" if mark is not None else ""
        problem = getattr(exc, "problem", None) or str(exc)
        raise ConfigError(f"{path.name}{where}: invalid YAML: {problem}") from exc


def format_validation_error(source: str, exc: ValidationError) -> str:
    lines = [f"{source}: invalid configuration"]
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "<root>"
        lines.append(f"  - {loc}: {err['msg']}")
    return "\n".join(lines)


def validate_model[M: BaseModel](model: type[M], data: Any, *, source: str) -> M:
    """Validate ``data`` against ``model`` with a readable :class:`ConfigError`."""
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(format_validation_error(source, exc)) from exc


def find_project_root(start: Path | None = None) -> Path:
    """Walk up from ``start`` (default: cwd) to the directory holding ``platybus.yml``."""
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / PROJECT_FILE).is_file():
            return candidate
    raise ProjectNotFoundError(
        f"no {PROJECT_FILE} found in {here} or its parents "
        "(run `platybus init <dir>` to create a project)"
    )


@dataclass(frozen=True)
class Project:
    """A loaded project: its root directory, settings and connections."""

    root: Path
    config: PlatybusConfig
    connections: dict[str, ConnectionConfig] = field(default_factory=dict)
    environ: dict[str, str] = field(default_factory=dict, repr=False)
    #: Stores by name, in file order (settings keep their ``${ENV}`` references).
    stores: dict[str, StoreConfig] = field(default_factory=dict)
    #: Name of the primary store: the target of pipelines and models.
    default_store: str = "lake"

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def title(self) -> str:
        return self.config.title or self.config.name

    @property
    def stores_file(self) -> Path:
        return self.root / STORES_FILE

    @property
    def state_dir(self) -> Path:
        return self.root / STATE_DIR

    @property
    def pipelines_dir(self) -> Path:
        return self.root / "pipelines"

    @property
    def models_dir(self) -> Path:
        return self.root / "models"

    @property
    def dashboards_dir(self) -> Path:
        return self.root / "dashboards"

    @property
    def seeds_dir(self) -> Path:
        return self.root / "seeds"

    @property
    def connections_file(self) -> Path:
        return self.root / CONNECTIONS_FILE

    def connection(self, name: str) -> ConnectionConfig:
        try:
            return self.connections[name]
        except KeyError:
            raise NotFoundError(f"connection '{name}' is not defined in connections.yml") from None

    def secret_values(self) -> list[str]:
        """Values of env vars referenced anywhere in connections (for redaction)."""
        from platybus.config.env import referenced_vars

        names = {v for c in self.connections.values() for v in referenced_vars(c.url)}
        return [self.environ[n] for n in names if self.environ.get(n)]


def load_connections(path: Path) -> dict[str, ConnectionConfig]:
    if not path.is_file():
        return {}
    parsed = validate_model(ConnectionsFile, read_yaml(path), source=path.name)
    return dict(parsed.root)


def load_stores(root: Path, config: PlatybusConfig) -> tuple[dict[str, StoreConfig], str]:
    """Stores of a project and the primary one.

    Without ``stores.yml`` (or with an empty one) the project has a single implicit
    DuckLake store named after ``catalog.name`` and configured by ``storage:`` /
    ``catalog:`` in ``platybus.yml`` (the pre-stores layout).
    """
    path = root / STORES_FILE
    if path.is_file():
        parsed = validate_model(StoresFile, read_yaml(path) or {}, source=STORES_FILE)
        if parsed.stores and parsed.primary:
            return dict(parsed.stores), parsed.primary
    name = config.catalog.name
    return {name: StoreConfig(type="ducklake")}, name


def load_project(start: Path | None = None) -> Project:
    """Load the project containing ``start`` (default: cwd)."""
    root = find_project_root(start)
    environ = build_environ(root)
    raw = read_yaml(root / PROJECT_FILE)
    if not isinstance(raw, dict):
        raise ConfigError(f"{PROJECT_FILE}: expected a mapping at the top level")
    overrides = root / PLUGINS_FILE
    if overrides.is_file():
        extra = read_yaml(overrides) or {}
        if not isinstance(extra, dict):
            raise ConfigError(f"{PLUGINS_FILE}: expected a mapping at the top level")
        base = raw.get("plugins") or {}
        merged = {**base, **extra}
        merged["settings"] = {**(base.get("settings") or {}), **(extra.get("settings") or {})}
        raw = {**raw, "plugins": merged}
    config = validate_model(
        PlatybusConfig, interpolate_tree(raw, environ, where=PROJECT_FILE), source=PROJECT_FILE
    )
    connections = load_connections(root / CONNECTIONS_FILE)
    stores, default_store = load_stores(root, config)
    return Project(
        root=root,
        config=config,
        connections=connections,
        environ=environ,
        stores=stores,
        default_store=default_store,
    )

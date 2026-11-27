"""Discover installed plugins and pick the active ones for a project."""

from __future__ import annotations

import threading
from importlib import metadata
from pathlib import Path

from platybus.config.loader import Project
from platybus.connectors import registry as connector_registry
from platybus.errors import ConfigError, NotFoundError
from platybus.log import get_logger
from platybus.plugins.base import ConnectorSpec, LoadedPlugin, Plugin, PluginKind
from platybus.plugins.transform import NoTransform, TransformEngine, TransformProject

log = get_logger(__name__)

ENTRY_POINT_GROUP = "platybus.plugins"
#: Preference order when ``plugins.transform`` is not set in ``platybus.yml``.
DEFAULT_TRANSFORM_ORDER = ("dbt", "sql")
#: Environment variable naming the transform plugin when the YAML files do not.
TRANSFORM_ENV = "PLATYBUS_TRANSFORM"

_lock = threading.Lock()
_plugins: dict[str, LoadedPlugin] | None = None
_extra: dict[str, LoadedPlugin] = {}


def _discover() -> dict[str, LoadedPlugin]:
    found: dict[str, LoadedPlugin] = {}
    for ep in metadata.entry_points(group=ENTRY_POINT_GROUP):
        dist = ep.dist
        package = dist.name if dist is not None else None
        version = dist.version if dist is not None else None
        try:
            obj = ep.load()
            if not isinstance(obj, Plugin):
                raise TypeError(f"{ep.value} is not a platybus.plugins.Plugin")
            if obj.name != ep.name:
                raise ValueError(f"entry point '{ep.name}' exposes plugin named '{obj.name}'")
            found[ep.name] = LoadedPlugin(ep.name, obj, package, version)
        except Exception as exc:  # a broken plugin must not take the platform down
            log.warning("plugin failed to load", plugin=ep.name, error=str(exc))
            found[ep.name] = LoadedPlugin(
                ep.name, None, package, version, f"{type(exc).__name__}: {exc}"
            )
    return found


def _register_connectors(loaded: LoadedPlugin) -> None:
    if loaded.plugin is None:
        return
    for spec in loaded.plugin.connectors:
        connector_registry.register(spec.cls)
    if loaded.plugin.stores:
        from platybus.stores.registry import register_store

        for store in loaded.plugin.stores:
            register_store(store)


def load_plugins(*, refresh: bool = False) -> dict[str, LoadedPlugin]:
    """All discovered plugins by name (cached per process)."""
    global _plugins
    with _lock:
        if _plugins is None or refresh:
            _plugins = _discover()
            for loaded in _plugins.values():
                _register_connectors(loaded)
        return {**_plugins, **_extra}


def release_plugins(root: Path) -> None:
    """Let every loaded plugin free what it holds for the project at ``root``."""
    for loaded in load_plugins().values():
        release = loaded.plugin.release if loaded.plugin is not None else None
        if release is None:
            continue
        try:
            release(root)
        except Exception:  # pragma: no cover - best effort
            log.exception("plugin release failed", plugin=loaded.name)


def register_plugin(plugin: Plugin, *, package: str | None = None) -> None:
    """Register a plugin object directly (tests, embedding)."""
    loaded = LoadedPlugin(plugin.name, plugin, package or "local", None)
    with _lock:
        _extra[plugin.name] = loaded
    _register_connectors(loaded)


def unregister_plugin(name: str) -> None:
    with _lock:
        _extra.pop(name, None)


def plugins_of(kind: PluginKind) -> list[Plugin]:
    return [
        p.plugin for p in load_plugins().values() if p.plugin is not None and p.plugin.kind == kind
    ]


def get_plugin(name: str, kind: PluginKind | None = None) -> Plugin:
    loaded = load_plugins().get(name)
    if loaded is None:
        raise NotFoundError(f"plugin '{name}' is not installed (try: pip install platybus-{name})")
    if loaded.plugin is None:
        raise ConfigError(f"plugin '{name}' failed to load: {loaded.error}")
    if kind is not None and loaded.plugin.kind != kind:
        raise ConfigError(f"plugin '{name}' is a {loaded.plugin.kind} plugin, not {kind}")
    return loaded.plugin


# ---------------------------------------------------------------------- connectors
def connector_specs() -> list[ConnectorSpec]:
    """Every installed connector, sorted by title."""
    specs = [s for p in plugins_of("connector") for s in p.connectors]
    return sorted(specs, key=lambda s: s.title.lower())


def connector_spec(key: str) -> ConnectorSpec:
    for spec in connector_specs():
        if spec.key == key or key in spec.schemes:
            return spec
    known = ", ".join(s.key for s in connector_specs()) or "none installed"
    raise NotFoundError(f"unknown connector '{key}' (available: {known})")


# ---------------------------------------------------------------------- transform
def active_transform_name(project: Project) -> str | None:
    """The transform plugin of ``project``.

    Precedence: ``plugins.transform`` in ``plugins.yml`` / ``platybus.yml``, then the
    ``PLATYBUS_TRANSFORM`` environment variable (process environment or the project's
    ``.env``), then the first installed plugin in :data:`DEFAULT_TRANSFORM_ORDER`.
    """
    configured = project.config.plugins.transform
    if configured:
        return configured
    from_env = (project.environ.get(TRANSFORM_ENV) or "").strip()
    if from_env:
        return from_env
    installed = {p.name for p in plugins_of("transform")}
    for name in DEFAULT_TRANSFORM_ORDER:
        if name in installed:
            return name
    return min(installed) if installed else None


def transform_engine(project: Project) -> TransformEngine | None:
    name = active_transform_name(project)
    if name is None:
        return None
    plugin = get_plugin(name, "transform")
    if plugin.transform is None:
        raise ConfigError(f"plugin '{name}' does not provide a transform engine")
    return plugin.transform()


def load_transform(
    project: Project, variables: dict[str, object] | None = None
) -> TransformProject:
    """Parsed models of ``project`` from the active engine (or :class:`NoTransform`)."""
    engine = transform_engine(project)
    if engine is None:
        return NoTransform(
            "no transform plugin is installed (pip install platybus-dbt or platybus-sqlmodels)"
        )
    return engine.load(project, variables)


# ---------------------------------------------------------------------- dashboards
def dashboard_plugins(project: Project) -> list[Plugin]:
    """Enabled dashboard plugins in configured order (default: all installed, native first)."""
    installed = {p.name: p for p in plugins_of("dashboards")}
    wanted = project.config.plugins.dashboards
    if wanted is None:
        return sorted(installed.values(), key=lambda p: (p.name != "native", p.name))
    return [get_plugin(name, "dashboards") for name in wanted]

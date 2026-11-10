"""Store type registry and construction of a project's store backends."""

from __future__ import annotations

from pydantic import ValidationError

from platybus.config.env import interpolate_tree
from platybus.config.loader import Project, format_validation_error
from platybus.config.secrets import mask
from platybus.errors import ConfigError, NotFoundError
from platybus.stores.base import StoreBackend, StoreContext, StoreSpec
from platybus.stores.builtin import BUILTIN_STORES

_REGISTRY: dict[str, StoreSpec] = {spec.key: spec for spec in BUILTIN_STORES}


def register_store(spec: StoreSpec) -> StoreSpec:
    """Register a store type (called for every ``Plugin.stores`` entry)."""
    _REGISTRY[spec.key] = spec
    return spec


def _load_plugins() -> None:
    from platybus.plugins.registry import load_plugins

    load_plugins()


def store_specs() -> list[StoreSpec]:
    """Every available store type: built-ins first, then plugins by title."""
    _load_plugins()
    builtin = [s.key for s in BUILTIN_STORES]
    rest = sorted((s for k, s in _REGISTRY.items() if k not in builtin), key=lambda s: s.title)
    return [_REGISTRY[k] for k in builtin] + rest


def store_spec(key: str) -> StoreSpec:
    _load_plugins()
    try:
        return _REGISTRY[key]
    except KeyError:
        known = ", ".join(sorted(_REGISTRY))
        raise NotFoundError(
            f"unknown store type '{key}' (available: {known}; "
            f"more come from plugins, e.g. pip install platybus-{key})"
        ) from None


def create_store(project: Project, name: str) -> StoreBackend:
    """Backend of store ``name`` of ``project`` (settings resolved and validated)."""
    config = project.stores.get(name)
    if config is None:
        raise NotFoundError(f"store '{name}' is not defined in stores.yml")
    spec = store_spec(config.type)
    where = f"stores.yml: {name}"
    settings = interpolate_tree(config.settings, project.environ, where=where)
    if spec.settings_model is not None:
        try:
            spec.settings_model.model_validate(settings)
        except ValidationError as exc:
            raise ConfigError(mask(format_validation_error(where, exc))) from exc
    backend = spec.factory(StoreContext(project=project, name=name, settings=settings))
    if backend.name != name:
        raise ConfigError(f"{where}: store type '{spec.key}' ignored the configured name")
    return backend

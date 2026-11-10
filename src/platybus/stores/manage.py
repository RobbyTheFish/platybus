"""Store management service: listing, adding and removing the stores of a project.

Everything is written as code into ``stores.yml``; secrets typed into a form go to the
project's ``.env`` and are referenced as ``${VAR}``.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import duckdb
from pydantic import ValidationError

from platybus.config.env import interpolate_tree, set_dotenv_value
from platybus.config.loader import Project, format_validation_error
from platybus.config.project import IDENT_PATTERN
from platybus.config.secrets import MASK, SENSITIVE_KEYS, mask, redact
from platybus.config.stores import (
    RESERVED_STORE_NAMES,
    StoreConfig,
    StoresFile,
    dump_stores,
)
from platybus.errors import AlreadyExistsError, ConfigError, InvalidRequestError, NotFoundError
from platybus.stores.base import StoreCapabilities, StoreSpec
from platybus.stores.registry import store_spec

if TYPE_CHECKING:
    from platybus.engine import Engine

_IDENT = re.compile(IDENT_PATTERN)
_PLACEHOLDER_PREFIX = "${"


@dataclass(frozen=True)
class StoreInfo:
    name: str
    type: str
    title: str
    category: str
    primary: bool
    #: ``ready`` (attached) or ``error`` (misconfigured or unreachable).
    status: str
    error: str | None
    capabilities: StoreCapabilities
    #: Facts from the backend (catalog, location), secrets masked.
    info: dict[str, str] = field(default_factory=dict)
    #: Settings as written in ``stores.yml`` (secrets masked, ``${ENV}`` kept).
    settings: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StoreCheck:
    name: str
    ok: bool
    message: str
    latency_ms: float = 0.0


#: Setting names ending like this hold secrets too (``s3_secret_access_key``).
_SECRET_SUFFIXES = ("password", "secret", "token", "secret_key", "secret_access_key", "api_key")


def is_secret_key(key: str) -> bool:
    """Whether a store setting holds a secret (kept in ``.env``, masked on display)."""
    lowered = key.lower()
    return lowered in SENSITIVE_KEYS or lowered.endswith(_SECRET_SUFFIXES)


def masked_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Settings safe to show: secret keys hidden, credentials inside URLs masked."""
    result: dict[str, Any] = {}
    for key, value in settings.items():
        if is_secret_key(key) and value:
            result[key] = MASK
        elif isinstance(value, str):
            result[key] = mask(value)
        else:
            result[key] = value
    return result


def validate_store_name(name: str) -> None:
    if not _IDENT.fullmatch(name) or len(name) > 63:
        raise InvalidRequestError(
            f"invalid store name '{name}': use lowercase letters, digits and underscores "
            "(it is the catalog name in SQL)"
        )
    if name in RESERVED_STORE_NAMES:
        raise InvalidRequestError(f"'{name}' is reserved; pick another store name")


def current_stores(project: Project) -> StoresFile:
    """The project's stores as a file model (the implicit default included)."""
    default = project.default_store if project.default_store in project.stores else None
    return StoresFile(default=default, stores=dict(project.stores))


def _validate_settings(spec: StoreSpec, name: str, settings: Mapping[str, Any]) -> None:
    if spec.settings_model is None:
        if settings:
            raise InvalidRequestError(f"store type '{spec.key}' takes no settings")
        return
    try:
        spec.settings_model.model_validate(dict(settings))
    except ValidationError as exc:
        raise ConfigError(mask(format_validation_error(f"store {name}", exc))) from exc


def _externalize_secrets(
    project: Project, name: str, settings: Mapping[str, Any], previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Move literal secrets to ``.env``; an empty or masked secret keeps the stored one."""
    stored: dict[str, Any] = {}
    for key, value in settings.items():
        if not is_secret_key(key):
            if value not in (None, ""):
                stored[key] = value
            continue
        if value in (None, "", MASK):
            if previous.get(key):
                stored[key] = previous[key]
            continue
        text = str(value)
        if text.startswith(_PLACEHOLDER_PREFIX):
            stored[key] = text
            continue
        var = f"{name}_{key}".upper()
        set_dotenv_value(project.root / ".env", var, text)
        project.environ[var] = text
        stored[key] = f"${{{var}}}"
    return stored


def add_store(
    project: Project,
    name: str,
    store_type: str,
    settings: Mapping[str, Any] | None = None,
    *,
    make_default: bool = False,
    replace: bool = False,
) -> StoreConfig:
    """Validate a store and write it to ``stores.yml`` (the caller attaches it)."""
    validate_store_name(name)
    spec = store_spec(store_type)
    stores = current_stores(project)
    existing = stores.stores.get(name)
    if existing is not None and not replace:
        raise AlreadyExistsError(f"store '{name}' already exists")
    if name in project.connections:
        raise InvalidRequestError(
            f"'{name}' is already the name of a connection; names share one SQL namespace"
        )
    previous = existing.settings if existing is not None and existing.type == store_type else {}
    stored = _externalize_secrets(project, name, settings or {}, previous)
    _validate_settings(spec, name, interpolate_tree(stored, project.environ, where=f"store {name}"))
    config = StoreConfig(type=store_type, **stored)
    updated = dict(stores.stores)
    updated[name] = config
    default = name if make_default or not stores.stores else stores.primary
    dump_stores(project.stores_file, StoresFile(default=default, stores=updated))
    return config


def remove_store(project: Project, name: str) -> None:
    """Remove a secondary store from ``stores.yml`` (its data is left where it is)."""
    stores = current_stores(project)
    if name not in stores.stores:
        raise NotFoundError(f"store '{name}' does not exist")
    if name == stores.primary:
        raise InvalidRequestError(
            f"'{name}' is the primary store; make another store the default first"
        )
    updated = {k: v for k, v in stores.stores.items() if k != name}
    dump_stores(project.stores_file, StoresFile(default=stores.primary, stores=updated))


def set_default_store(project: Project, name: str) -> None:
    stores = current_stores(project)
    if name not in stores.stores:
        raise NotFoundError(f"store '{name}' does not exist")
    dump_stores(project.stores_file, StoresFile(default=name, stores=dict(stores.stores)))


# ---------------------------------------------------------------------- engine-backed
def store_infos(project: Project, engine: Engine) -> list[StoreInfo]:
    """Every configured store with its live status (primary first)."""
    infos: list[StoreInfo] = []
    names = sorted(project.stores, key=lambda n: (n != engine.primary.name, n))
    for name in names:
        config = project.stores[name]
        try:
            spec: StoreSpec | None = store_spec(config.type)
        except NotFoundError:
            spec = None
        backend = engine.stores.get(name)
        error = None if backend is not None else engine.store_errors.get(name)
        if backend is None and error is None:
            error = (
                f"store type '{config.type}' is not installed"
                if spec is None
                else "not attached yet (restart the project to attach it)"
            )
        infos.append(
            StoreInfo(
                name=name,
                type=config.type,
                title=spec.title if spec else config.type,
                category=spec.category if spec else "lakehouse",
                primary=name == engine.primary.name,
                status="ready" if backend is not None else "error",
                error=error,
                capabilities=backend.capabilities if backend else StoreCapabilities(),
                info=backend.describe() if backend else {},
                settings=masked_settings(config.settings),
            )
        )
    return infos


def check_store(engine: Engine, name: str) -> StoreCheck:
    """Cheap health check of an attached store; problems are reported, not raised."""
    backend = engine.stores.get(name)
    if backend is None:
        reason = engine.store_errors.get(name)
        if reason is None:
            raise NotFoundError(f"store '{name}' does not exist")
        return StoreCheck(name=name, ok=False, message=reason)
    started = time.perf_counter()
    try:
        with engine.connection() as con:
            row = con.execute(
                "SELECT count(*) FROM duckdb_schemas() WHERE database_name = ?", [name]
            ).fetchone()
    except duckdb.Error as exc:
        return StoreCheck(name=name, ok=False, message=redact(str(exc), backend.secrets()))
    count = int(row[0]) if row else 0
    visible = max(count - len(backend.hidden_schemas), 0)
    return StoreCheck(
        name=name,
        ok=True,
        message=f"{backend.type} store reachable ({visible} schema(s))",
        latency_ms=round((time.perf_counter() - started) * 1000, 1),
    )

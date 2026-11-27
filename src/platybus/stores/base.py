"""Store contract: where a project's tables live.

A *store* is a catalog attached to the project's DuckDB engine under its own name:
a lakehouse format (DuckLake, Iceberg) or a warehouse (a DuckDB file, PostgreSQL).
DuckDB stays the query and ETL engine; the store decides where tables are persisted
and which SQL features are available (:class:`StoreCapabilities`).

Store types are contributed by plugins (``Plugin.stores``); DuckLake and the DuckDB
file store are built into the core. See ADR 0005.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

import duckdb
from pydantic import BaseModel

from platybus.catalog.base import Snapshot

if TYPE_CHECKING:
    from platybus.config.loader import Project

StoreCategory = Literal["lakehouse", "warehouse"]


@dataclass(frozen=True)
class StoreCapabilities:
    """SQL features a store supports through DuckDB; ETL adapts to them."""

    #: ``CREATE OR REPLACE TABLE ... AS`` (otherwise DROP + CREATE, not atomic).
    replace_table: bool = True
    #: ``CREATE VIEW`` (otherwise view models are materialized as tables).
    views: bool = True
    #: ``MERGE INTO`` (otherwise DELETE + INSERT in one transaction).
    merge: bool = True
    #: Snapshot listing and time travel (``AT (VERSION => n)``).
    snapshots: bool = False


@runtime_checkable
class StoreBackend(Protocol):
    """One configured store of a project."""

    #: Catalog alias in DuckDB (the store's name in ``stores.yml``).
    name: str
    #: Store type key, e.g. ``ducklake``, ``iceberg``, ``postgres``.
    type: str
    capabilities: StoreCapabilities
    #: Schemas that are not user data (system catalogs) and are hidden from browsing.
    hidden_schemas: frozenset[str]

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        """Load extensions, create secrets and ATTACH the store as ``name``. Idempotent."""
        ...

    def attach_sql(self) -> list[str]:
        """The statements :meth:`attach` runs, in order (INSTALL/LOAD, CREATE SECRET,
        ATTACH).

        They let another DuckDB process attach the same store (the dbt worker replays
        them). They contain credentials: never log or persist them.
        """
        ...

    def snapshots(self, con: duckdb.DuckDBPyConnection, table: str | None = None) -> list[Snapshot]:
        """Snapshots, newest first (empty when the store has none)."""
        ...

    def describe(self) -> dict[str, str]:
        """Facts for display (``catalog``, ``location``, ...), secrets masked."""
        ...

    def secrets(self) -> list[str]:
        """Secret values to redact from driver error messages."""
        ...


@runtime_checkable
class TableWriter(Protocol):
    """Optional part of a store backend: its own way to (re)create a table from a query.

    A store implements it when plain ``CREATE [OR REPLACE] TABLE ... AS`` is not enough,
    e.g. to cast column types the format cannot hold or to replace a table atomically by
    other means (Iceberg: one catalog commit). :func:`platybus.etl.sql.create_table_as`
    delegates to it.
    """

    def create_table_as(
        self, con: duckdb.DuckDBPyConnection, schema: str, name: str, select_sql: str
    ) -> None:
        """Create ``schema.name`` from ``select_sql``, replacing an existing table.

        Failures are raised as :class:`duckdb.Error` (with secrets redacted), whatever
        does the work, so ETL reports them like any failing statement.
        """
        ...


@runtime_checkable
class TypeMapper(Protocol):
    """Optional part of a store backend: column types it cannot hold as they are.

    Before rows are written (create, insert, merge), the ETL casts every column whose
    type :meth:`storable_type` changes (:func:`platybus.etl.sql.storable_select`).
    A :class:`TableWriter` store does its own casting on create.
    """

    def storable_type(self, duckdb_type: str) -> str:
        """The DuckDB type to cast a column of ``duckdb_type`` to (or the same string)."""
        ...


class BaseStore:
    """Convenience base class for store backends."""

    type: str = ""
    capabilities: StoreCapabilities = StoreCapabilities()
    hidden_schemas: frozenset[str] = frozenset()

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.name!r})"

    def prepare(self) -> None:
        """Local side effects needed before attaching (e.g. create a directory)."""

    def attach_sql(self) -> list[str]:
        raise NotImplementedError

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        self.prepare()
        for statement in self.attach_sql():
            con.execute(statement)

    def snapshots(self, con: duckdb.DuckDBPyConnection, table: str | None = None) -> list[Snapshot]:
        return []

    def describe(self) -> dict[str, str]:
        return {}

    def secrets(self) -> list[str]:
        return []


@dataclass(frozen=True)
class StoreContext:
    """What a store factory gets: the project and the store's resolved settings."""

    project: Project
    name: str
    #: Settings from ``stores.yml`` with ``${ENV}`` already substituted.
    settings: Mapping[str, Any] = field(default_factory=dict)

    @property
    def state_dir(self) -> Path:
        """Private directory of this store under the project's ``.platybus/``."""
        return self.project.state_dir / "stores" / self.name


#: Placeholder in sandbox preset settings, replaced by the project's :func:`sandbox_key`.
PROJECT_PLACEHOLDER = "{project}"
_KEY_UNSAFE = re.compile(r"[^a-z0-9]+")
_KEY_MAX = 40


def sandbox_key(project: str) -> str:
    """A project's name in the shared sandbox: a database, schema and S3 path segment.

    Lower-case letters, digits and ``_``, at most 40 characters (long names are shortened
    with a hash, so distinct projects keep distinct keys).

    >>> sandbox_key("jaffle-shop")
    'jaffle_shop'
    """
    lowered = project.lower()
    key = _KEY_UNSAFE.sub("_", lowered).strip("_") or "project"
    # Hub project ids (letters, digits, hyphens) map one to one; anything lossy or too
    # long gets a hash of the original name, so different names keep different keys.
    if key == lowered.replace("-", "_") and len(key) <= _KEY_MAX:
        return key
    digest = hashlib.sha256(project.encode()).hexdigest()[:8]
    return f"{key[: _KEY_MAX - 9].rstrip('_')}_{digest}"


@dataclass(frozen=True)
class SandboxPreset:
    """How to point a store (or connector) at the local sandbox containers.

    String settings may contain ``{project}``: :meth:`settings_for` replaces it with the
    project's :func:`sandbox_key`, so every project gets its own database, schema or
    S3 prefix in the shared sandbox.
    """

    #: Sandbox services that must be running (see :mod:`platybus.sandbox`).
    services: tuple[str, ...]
    #: Settings (stores) or form values (connectors) that connect to them.
    settings: Mapping[str, Any] = field(default_factory=dict)

    def settings_for(self, project: str) -> dict[str, Any]:
        """The settings for project ``project`` (placeholders replaced)."""
        key = sandbox_key(project)
        return {
            name: value.replace(PROJECT_PLACEHOLDER, key) if isinstance(value, str) else value
            for name, value in self.settings.items()
        }


@dataclass(frozen=True)
class StoreSpec:
    """A store type: factory plus the metadata the UI needs to offer it."""

    key: str
    title: str
    category: StoreCategory
    factory: Callable[[StoreContext], StoreBackend]
    description: str = ""
    #: Pydantic model of the store's settings; the UI renders a form from its JSON Schema.
    settings_model: type[BaseModel] | None = None
    capabilities: StoreCapabilities = StoreCapabilities()
    #: Transform engines known to work on this store (``None`` = any).
    transforms: tuple[str, ...] | None = None
    #: Works with empty settings (data kept under the project's ``.platybus/``).
    zero_config: bool = False
    sandbox: SandboxPreset | None = None

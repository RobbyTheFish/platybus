"""Built-in store types: DuckLake (lakehouse) and a DuckDB file (local warehouse)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlsplit

import duckdb
from pydantic import Field

from platybus.catalog.base import Snapshot
from platybus.catalog.ducklake import DuckLakeFormat
from platybus.config.base import StrictModel
from platybus.config.runtime import resolve_runtime
from platybus.config.secrets import mask
from platybus.sandbox.builtin import (
    DUCKLAKE_CATALOG_URL,
    DUCKLAKE_METADATA_SCHEMA,
    DUCKLAKE_STORAGE_URL,
    POSTGRES_SERVICE,
    S3_SERVICE,
)
from platybus.sqlutil import quote_ident, quote_literal
from platybus.storage import open_store
from platybus.stores.base import (
    BaseStore,
    SandboxPreset,
    StoreBackend,
    StoreCapabilities,
    StoreContext,
    StoreSpec,
)


# ---------------------------------------------------------------------- DuckLake
class DuckLakeSettings(StrictModel):
    """Settings of a ``ducklake`` store. Empty = everything under ``.platybus/``."""

    storage: str | None = Field(
        None,
        description="Where Parquet files go: s3://bucket/prefix?endpoint=... or file:///path. "
        "Empty = a local directory in the project.",
    )
    catalog: str | None = Field(
        None,
        description="Metadata catalog: postgres://user:${PASSWORD}@host:5432/db or "
        "sqlite:///path. Empty = a local SQLite file in the project.",
    )
    metadata_schema: str | None = Field(
        None,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$",
        description="Postgres schema for the metadata tables (created when missing), so "
        "several lakes can share one catalog database. Empty = the database's default "
        "schema. Postgres catalogs only.",
    )


class DuckLakeStore(BaseStore):
    """DuckLake: Parquet data in an object store, metadata in SQLite or Postgres."""

    type = "ducklake"
    capabilities = StoreCapabilities(snapshots=True)

    def __init__(self, name: str, table_format: DuckLakeFormat) -> None:
        super().__init__(name)
        self.format = table_format

    def prepare(self) -> None:
        self.format.store.ensure()

    def attach_sql(self) -> list[str]:
        return self.format.attach_sql()

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        self.prepare()
        self.format.attach(con)

    def snapshots(self, con: duckdb.DuckDBPyConnection, table: str | None = None) -> list[Snapshot]:
        return self.format.snapshots(con, table)

    def describe(self) -> dict[str, str]:
        facts = {
            "catalog": self.format.backend,
            "catalog_url": mask(self.format.catalog_url),
            "location": self.format.store.uri,
        }
        if self.format.metadata_schema:
            facts["metadata_schema"] = self.format.metadata_schema
        return facts

    def secrets(self) -> list[str]:
        values = []
        password = urlsplit(self.format.catalog_url).password
        if password:
            values.append(unquote(password))
        s3 = self.format.store.s3
        if s3 is not None and s3.secret:
            values.append(s3.secret)
        return values


def ducklake_store(context: StoreContext) -> StoreBackend:
    settings = DuckLakeSettings.model_validate(dict(context.settings))
    project = context.project
    storage, catalog = settings.storage, settings.catalog
    if not storage and not catalog and context.name == project.config.catalog.name:
        # The project's main lake: environment (full mode) → platybus.yml → lite defaults.
        runtime = resolve_runtime(project)
        storage, catalog = runtime.storage_url, runtime.catalog_url
    if not storage:
        storage = (context.state_dir / "data").resolve().as_uri() + "/"
    if not catalog:
        catalog = "sqlite:///" + (context.state_dir / "catalog.sqlite").resolve().as_posix()
    store = open_store(storage, project.environ)
    table_format = DuckLakeFormat(
        catalog,
        store,
        name=context.name,
        environ=project.environ,
        metadata_schema=settings.metadata_schema,
    )
    return DuckLakeStore(context.name, table_format)


def system_store(project_state_dir: Path, environ: dict[str, str], name: str) -> DuckLakeStore:
    """A private local DuckLake for Platybus service tables (run history, watermarks)."""
    root = project_state_dir / "system"
    store = open_store((root / "data").resolve().as_uri() + "/", environ)
    catalog = "sqlite:///" + (root / "catalog.sqlite").resolve().as_posix()
    return DuckLakeStore(name, DuckLakeFormat(catalog, store, name=name, environ=environ))


# ---------------------------------------------------------------------- DuckDB file
class DuckDBSettings(StrictModel):
    """Settings of a ``duckdb`` store."""

    path: str | None = Field(
        None,
        description="Database file, absolute or relative to the project. "
        "Empty = a file under the project's .platybus/ directory.",
    )
    read_only: bool = Field(False, description="Attach the database read-only.")


class DuckDBStore(BaseStore):
    """A single DuckDB database file: the simplest local warehouse.

    Only one process can write to the file, so use the running server (not ``--local``)
    while ``platybus up`` is active.
    """

    type = "duckdb"

    def __init__(self, name: str, path: Path, *, read_only: bool = False) -> None:
        super().__init__(name)
        self.path = path
        self.read_only = read_only

    def prepare(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def attach_sql(self) -> list[str]:
        options = " (READ_ONLY)" if self.read_only else ""
        return [
            f"ATTACH IF NOT EXISTS {quote_literal(self.path.as_posix())} "
            f"AS {quote_ident(self.name)}{options}"
        ]

    def describe(self) -> dict[str, str]:
        return {"catalog": "duckdb", "location": self.path.as_posix()}


def duckdb_store(context: StoreContext) -> StoreBackend:
    settings = DuckDBSettings.model_validate(dict(context.settings))
    if settings.path:
        path = Path(settings.path)
        if not path.is_absolute():
            path = context.project.root / path
    else:
        path = context.project.state_dir / "stores" / f"{context.name}.duckdb"
    return DuckDBStore(context.name, path.resolve(), read_only=settings.read_only)


BUILTIN_STORES: tuple[StoreSpec, ...] = (
    StoreSpec(
        key="ducklake",
        title="DuckLake",
        category="lakehouse",
        factory=ducklake_store,
        description="Lakehouse tables: Parquet files in a folder or S3 bucket, metadata in "
        "SQLite or Postgres. ACID, snapshots and time travel. Works with no configuration.",
        settings_model=DuckLakeSettings,
        capabilities=DuckLakeStore.capabilities,
        zero_config=True,
        # Parquet files in the sandbox bucket, metadata in the sandbox Postgres; each
        # project under its own S3 prefix and metadata schema.
        sandbox=SandboxPreset(
            services=(S3_SERVICE.name, POSTGRES_SERVICE.name),
            settings={
                "storage": DUCKLAKE_STORAGE_URL,
                "catalog": DUCKLAKE_CATALOG_URL,
                "metadata_schema": DUCKLAKE_METADATA_SCHEMA,
            },
        ),
    ),
    StoreSpec(
        key="duckdb",
        title="DuckDB",
        category="warehouse",
        factory=duckdb_store,
        description="A local warehouse in one DuckDB file: full SQL, views, fast, zero setup. "
        "One writer process at a time.",
        settings_model=DuckDBSettings,
        capabilities=DuckDBStore.capabilities,
        # dbt builds through its own connection, and a DuckDB file has one writer process.
        transforms=("sql",),
        zero_config=True,
    ),
)
